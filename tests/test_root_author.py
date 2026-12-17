import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opinion_morality import c_nearest
from opinion_morality.missing_authors import FILES, resolve
from opinion_morality.root_author import (
    ReviewedCase,
    SameTimeCase,
    Step,
    b_report,
    b_root_report,
    export,
    place,
)
from opinion_morality.workspace import SOURCES, TEMPLATE, WORKFLOW, initialize, sha256


def fixture():
    # Two consecutive A1 turns. The nearest prior turn of the first A1 is a merged member.
    data = [
        ("r", "001", None, None, "root", 0),
        ("b", "002", None, "r", "direct_root", 1),
        ("s", "003", None, "r", "direct_root", 1),
        ("c", "002", None, "r", "direct_root", 1),
        ("d", "003", "001", None, "no_match", None),
        ("e", "004", "001", None, "no_match", None),
        ("f", "005", "004", "e", "single_reply", None),
        ("g", "006", "006", None, "no_match", None),
        ("h", "007", "absent", None, "no_match", None),
    ]
    turns = [
        dict(
            record_id=rid,
            root_record_id="r",
            contentId="0008",
            comment_id="0123",
            level="root" if rid == "r" else "reply",
            author_id=writer,
            reply_to_author_id=target,
            node_id="bc" if rid in ("b", "c") else rid,
            parent_node_id=parent,
            parent_member_ids=[parent] if parent else [],
            tree_method=state if parent else None,
            tree_depth=depth,
            state=state,
            tree_status="partial",
            created_time=datetime(2022, 1, 1, 0, i),
            raw_text="source " + rid,
            excel_row=i + 2,
        )
        for i, (rid, writer, target, parent, state, depth) in enumerate(data)
    ]
    rows, nodes = resolve(turns)
    entry = dict(
        root_record_id="r",
        contentId="0008",
        comment_id="0123",
        tree_status="partial_with_missing",
        replies=8,
        nodes=len(nodes),
        unplaced=4,
        inferred_nodes=1,
        base_unplaced=5,
        direct=1,
        downstream=0,
        max_known_depth=2,
    )
    return entry, rows, nodes


def test_merged_anchor_and_consecutive_a1_are_chronological():
    entry, rows, nodes = fixture()
    old = rows[-1]["parent_node_id"]
    assert place(entry, rows[::-1], nodes) == 2
    ns = {n["node_id"]: n for n in nodes}
    d, e = rows[4:6]
    assert d["a1_anchor_record_id"] == "c" and e["a1_anchor_record_id"] == "d"
    x, y = d["parent_node_id"], e["parent_node_id"]
    assert ns[x]["parent_node_id"] == "bc" and ns[y]["parent_node_id"] == "d"
    assert ns[x]["supporting_record_ids"] == ["d"] and ns[y]["supporting_record_ids"] == ["e"]
    assert ns[x]["author_id"] == "001" and ns[x]["member_ids"] == d["parent_member_ids"] == []
    assert not {"raw_text", "record_id", "created_time"} & ns[x].keys()
    assert ns["f"]["path_node_ids"] == ["r", "bc", x, "d", y, "e", "f"]
    assert rows[6]["depends_on_missing"] and rows[6]["parent_member_ids"] == ["e"]
    assert rows[7]["tree_depth"] is None and not rows[7]["parent_node_id"]
    assert rows[8]["parent_node_id"] == old
    assert entry["unplaced"] == 1 and entry["downstream"] == 1 and entry["direct"] == 3


@pytest.mark.parametrize("time_index", [2, 4, None])
def test_time_ties_or_missing_are_not_resolved_by_order(time_index):
    entry, rows, nodes = fixture()
    rows[3]["created_time"] = rows[time_index]["created_time"] if time_index else None
    place(entry, rows, nodes)
    assert rows[4]["parent_node_id"] is None and rows[4]["tree_depth"] is None


def test_other_turn_by_root_even_later_disqualifies_and_missing_id_is_not_a_match():
    entry, rows, nodes = fixture()
    rows[-1]["author_id"] = "001"
    next(n for n in nodes if n["node_id"] == "h")["author_id"] = "001"
    assert place(entry, rows, nodes) == 0
    entry, rows, nodes = fixture()
    rows[4]["author_id"] = None
    next(n for n in nodes if n["node_id"] == "d")["author_id"] = None
    rows[-1].update(
        parent_node_id=None,
        tree_depth=None,
        tree_method=None,
        depends_on_missing=False,
        missing_action="incomplete_authors",
    )
    nodes[:] = [n for n in nodes if not n["is_inferred_missing"]]
    next(n for n in nodes if n["node_id"] == "h").update(parent_node_id=None, tree_depth=None)
    entry.update(nodes=len(nodes), inferred_nodes=0, unplaced=5, direct=0)
    assert place(entry, rows, nodes) == 2
    assert rows[4]["tree_depth"] == 3
    assert rows[-1]["parent_node_id"] is None


@pytest.mark.parametrize("error", ["root", "member", "depth", "support", "cycle"])
def test_inconsistent_input_rejected(error):
    entry, rows, nodes = fixture()
    if error == "root":
        rows[-1]["root_record_id"] = "wrong"
    if error == "member":
        nodes[0]["member_ids"] = []
    if error == "depth":
        rows[2]["tree_depth"] = 9
    if error == "support":
        rows[4]["parent_member_ids"] = ["r"]
    if error == "cycle":
        rows[6]["created_time"] = datetime(2022, 1, 1, 0, 4, 30)
    with pytest.raises(ValueError):
        place(entry, rows, nodes)


def test_self_reply_uses_root_and_keeps_prior_links():
    entry, rows, nodes = fixture()
    place(entry, rows, nodes)
    earlier = [(r["parent_node_id"], r["a1_anchor_record_id"]) for r in rows]
    rows[7]["created_time"] = None
    assert place(entry, rows, nodes, step=Step.A2) == 1
    g = rows[7]
    ns = {n["node_id"]: n for n in nodes}
    gap = ns[g["parent_node_id"]]
    assert gap["parent_node_id"] == "r" and gap["author_id"] == "006"
    assert gap["is_inferred_missing"] and gap["member_ids"] == []
    assert gap["supporting_record_ids"] == ["g"]
    assert not {"record_id", "created_time", "raw_text"} & gap.keys()
    assert ns["g"]["path_node_ids"] == ["r", gap["node_id"], "g"]
    assert g["tree_depth"] == 2 and g["depends_on_missing"] and g["parent_member_ids"] == []
    assert g["missing_action"] == "self_reply" and g["a1_anchor_record_id"] is None
    assert entry["unplaced"] == 0 and entry["tree_status"] == "linked_with_missing"
    assert all(
        (r["parent_node_id"], r["a1_anchor_record_id"]) == old
        for r, old in zip(rows, earlier, strict=True)
        if r is not g
    )
    assert place(entry, rows, nodes, step=Step.A2) == 0


@pytest.mark.parametrize("mode", ["other_turn", "empty", "other_target", "later_only"])
def test_self_pass_preserves_non_a2_gaps(mode):
    entry, rows, nodes = fixture()
    place(entry, rows, nodes)
    g = rows[7]
    if mode in {"empty", "other_turn"}:
        author = None if mode == "empty" else rows[2]["author_id"]
        g.update(author_id=author, reply_to_author_id=author)
        next(n for n in nodes if n["node_id"] == "g")["author_id"] = author
    elif mode == "other_target":
        g.update(reply_to_author_id="absent", missing_action="incomplete_authors")
    else:
        g["state"] = "later_only"
    assert place(entry, rows, nodes, step=Step.A2) == 0
    assert g["tree_depth"] is None and g["parent_node_id"] is None


def test_self_pass_leaves_unrelated_break_in_same_tree():
    entry, rows, nodes = fixture()
    rows[4]["state"] = "later_only"
    place(entry, rows, nodes)
    assert place(entry, rows, nodes, step=Step.A2) == 1
    assert rows[7]["tree_depth"] == 2 and rows[4]["parent_node_id"] is None
    assert entry["tree_status"] == "partial_with_missing" and entry["unplaced"] > 0


def a3_fixture():
    # Real author unknown for the second reply and one unrelated, already connected turn.
    entry, rows, nodes = fixture()
    for r in rows:
        r["tree_status"] = "partial"
    rows[2]["author_id"] = None
    rows[4].update(author_id=None, reply_to_author_id="X")
    rows[5]["reply_to_author_id"] = "X"
    rows[7]["state"] = "later_only"
    rows[8].update(
        parent_node_id=None,
        tree_depth=None,
        tree_method=None,
        depends_on_missing=False,
        reply_to_author_id="Y",
    )
    rows, nodes = resolve(rows)
    entry.update(
        nodes=len(nodes),
        inferred_nodes=0,
        unplaced=5,
        direct=0,
        deferred=3,
        tree_status="partial",
        max_known_depth=1,
    )
    assert not place(entry, rows, nodes)
    assert not place(entry, rows, nodes, step=Step.A2)
    return entry, rows, nodes


def test_a3_groups_by_target_without_assigning_unknown_authors():
    entry, rows, nodes = a3_fixture()
    assert place(entry, rows, nodes, step=Step.A3) == 3
    assert entry["direct"] == 3 and entry["inferred_nodes"] == 2 and entry["downstream"] == 1
    assert entry["unplaced"] == 1 and entry["deferred"] == 0
    x, y = [n for n in nodes if n["is_inferred_missing"]]
    assert x["supporting_record_ids"] == ["d", "e"] and y["supporting_record_ids"] == ["h"]
    assert x["member_ids"] == y["member_ids"] == []
    assert x["parent_node_id"] == y["parent_node_id"] == "r"
    assert x["author_id"] == "X" and y["author_id"] == "Y"
    assert rows[2]["author_id"] is rows[4]["author_id"] is None
    assert rows[2]["parent_node_id"] == "r" and rows[4]["parent_node_id"] == x["node_id"]
    assert rows[6]["parent_node_id"] == "e" and rows[6]["tree_depth"] == 3
    assert rows[7]["tree_depth"] is None
    assert [r["record_id"] for r in rows if r["depends_on_a3"]] == ["d", "e", "f", "h"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("reply_to_author_id", "001"),
        ("reply_to_author_id", "005"),
        ("reply_to_author_id", ""),
        ("state", "multiple"),
        ("missing_action", "author_present"),
    ],
)
def test_a3_requires_absent_target_and_deferred_action(field, value):
    entry, rows, nodes = a3_fixture()
    rows[8][field] = value
    assert place(entry, rows, nodes, step=Step.A3) == 2
    assert rows[8]["parent_node_id"] is None


def test_a3_skips_when_all_author_ids_known():
    entry, rows, nodes = a3_fixture()
    for i in (2, 4):
        r = rows[i]
        r["author_id"] = "known"
        next(n for n in nodes if n["node_id"] == r["node_id"])["author_id"] = "known"
    assert place(entry, rows, nodes, step=Step.A3) == 0


def b_fixture(key):
    entry, turns, _ = fixture()
    rows = [turns[0], *turns[4:7]]
    for i, r in enumerate(rows):
        rid = key if i == 0 else f"{key}{i}"
        parent = rows[i - 1]["record_id"] if i >= 2 else None
        r.update(
            root_record_id=key,
            record_id=rid,
            node_id=rid,
            parent_node_id=parent,
            parent_member_ids=[parent] if parent else [],
            tree_method="single_reply" if parent else None,
            state=["root", "later_only", "single_reply", "single_reply"][i],
            author_id="B" if i == 2 else "A",
            reply_to_author_id=[None, "B", "A", "B"][i],
            tree_status="unlinked",
        )
    rows, nodes = resolve(rows)
    entry.update(
        root_record_id=key,
        nodes=4,
        replies=3,
        tree_status="unlinked",
        max_known_depth=0,
        unplaced=3,
        base_unplaced=3,
        inferred_nodes=0,
        direct=0,
    )
    for step in (Step.A1, Step.A2, Step.A3):
        assert place(entry, rows, nodes, step=step) == 0
    return entry, rows, nodes


@pytest.mark.parametrize("bad", ["unspecified", "reply", "state", "earlier", "tie", "unknown"])
def test_b_review_requires_specific_unplaced_later_only_reply(bad):
    entry, rows, nodes = b_fixture("r")
    case = None if bad == "unspecified" else ReviewedCase("r", "x" if bad == "reply" else "r1")
    if bad == "state":
        rows[1]["state"] = "multiple"
    if bad in ("earlier", "tie", "unknown"):
        rows[2]["created_time"] = {
            "earlier": rows[0]["created_time"],
            "tie": rows[1]["created_time"],
            "unknown": None,
        }[bad]
    with pytest.raises(ValueError):
        place(entry, rows, nodes, step=Step.B_CASE, case=case)
    assert len(nodes) == 4 and rows[1]["parent_node_id"] is None


def test_b_grouped_replies_keep_members_and_descendants():
    entry, rows, _ = b_fixture("r")
    rows[2].update(
        author_id="A",
        reply_to_author_id="B",
        parent_node_id=None,
        parent_member_ids=[],
        tree_method=None,
        state="later_only",
    )
    rows[3].update(author_id="B", reply_to_author_id="A")
    rows, nodes = resolve(rows)
    assert place(entry, rows, nodes, step=Step.B_ROOT) == 2
    gap = nodes[1]
    assert gap["parent_node_id"] == "r" and gap["author_id"] == "B"
    assert gap["supporting_record_ids"] == ["r1", "r2"] and gap["member_ids"] == []
    assert entry["merge_review"] == 2 and all(r["merge_review"] for r in rows[1:3])
    assert [r["parent_node_id"] for r in rows[1:3]] == [gap["node_id"]] * 2
    assert rows[3]["parent_node_id"] == "r2" and rows[3]["tree_depth"] == 3
    assert entry["direct"] == 2 and entry["downstream"] == 1 and entry["unplaced"] == 0
    assert len(nodes) == 5 and place(entry, rows, nodes, step=Step.B_ROOT) == 0


@pytest.mark.parametrize("root,writer", [("B", "A"), ("A", "B"), ("B", "B"), ("A", None)])
def test_b_later_candidate_excludes_root_and_focus(root, writer):
    entry, rows, _ = b_fixture("r")
    rows[0]["author_id"] = root
    rows[1]["author_id"] = writer
    rows[2]["reply_to_author_id"] = writer
    rows, nodes = resolve(rows)
    assert place(entry, rows, nodes, step=Step.B_ROOT) == 1
    assert nodes[1]["author_id"] == "B" and nodes[1]["parent_node_id"] == "r"
    assert rows[1]["author_id"] == writer and rows[1]["tree_depth"] == 2
    assert rows[1]["state"] == "later_only" and not rows[1]["merge_review"]


@pytest.mark.parametrize("bad", ["missing", "tie", "earlier", "absent", "empty"])
def test_b_batch_refuses_misclassified_candidates(bad):
    entry, rows, nodes = b_fixture("r")
    if bad in ("absent", "empty"):
        rows[1]["reply_to_author_id"] = "" if bad == "empty" else "absent"
    else:
        rows[2]["created_time"] = {
            "missing": None,
            "tie": rows[1]["created_time"],
            "earlier": rows[0]["created_time"],
        }[bad]
    with pytest.raises(ValueError, match="strictly later"):
        place(entry, rows, nodes, step=Step.B_ROOT)
    assert len(nodes) == 4 and rows[1]["parent_node_id"] is None


def cli_workspace(tmp_path):
    root = Path(__file__).resolve().parents[1]
    cli = Path("scripts/targets/place_root_author.py")
    for f in (cli, cli.with_name("profile_ts_texts.py"), TEMPLATE, WORKFLOW, Path("uv.lock")):
        (tmp_path / f).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(root / f, tmp_path / f)
    raw = Path("data/raw/ts/test.xlsx")
    (tmp_path / raw).parent.mkdir(parents=True)
    (tmp_path / raw).write_bytes(b"raw")
    (tmp_path / SOURCES).write_text(
        f"{sha256(tmp_path / raw)}  {raw.as_posix()}\n", encoding="utf8"
    )
    return cli, raw, initialize(tmp_path, "ts", "prior")


def c_fixture():
    # r is X's root, excluded. X's earlier "a" has the same text as "c",
    # but "b" is nearer. W's later turn must never enter g's parent evidence.
    sequence = [
        ("r", "X", None, None, "root", 0),
        ("u", "U", None, "r", "direct_root", 1),
        ("a", "X", "U", "u", "single_reply", 2),
        ("b", "X", "absent", None, "no_match", None),
        ("c", "W", "X", None, "multiple", None),
        ("e", "E", "W", "c", "single_reply", None),
        ("d", "W", "X", None, "multiple", None),
        ("g", "G", "W", None, "multiple", None),
        ("late", "W", "X", None, "multiple", None),
        ("z", "X", "E", "e", "single_reply", None),
        ("last", "L", "X", None, "multiple", None),
    ]
    turns = []
    for i, (rid, writer, target, parent, state, depth) in enumerate(sequence):
        turns.append(
            dict(
                record_id=rid,
                root_record_id="r",
                contentId="0001",
                comment_id="001",
                node_id=rid,
                level="root" if i == 0 else "reply",
                author_id=writer,
                reply_to_author_id=target,
                state=state,
                tree_depth=depth,
                tree_status="partial",
                parent_member_ids=[parent] if parent else [],
                parent_node_id=parent,
                parent_has_placeholder=False if parent else None,
                is_placeholder=False,
                tree_method=state if parent else None,
                created_time=datetime(2022, 1, 1, 0, i),
                excel_row=i + 1,
                raw_text="same" if rid in ("a", "c") else "other",
                earlier_ids=[
                    r["record_id"]
                    for r in turns
                    if r["author_id"] == target and r["level"] == "reply"
                ],
                a1_anchor_record_id=None,
                depends_on_a3=False,
                link_round=0 if parent else None,
                depth_round=0 if depth is not None else None,
            )
        )
    rows, nodes = resolve(turns)
    entry = dict(
        root_record_id="r",
        contentId="0001",
        comment_id="001",
        replies=len(rows) - 1,
        nodes=len(nodes),
        inferred_nodes=1,
        tree_status="partial_with_missing",
        unplaced=7,
        max_known_depth=2,
        direct=1,
        downstream=0,
    )
    return entry, rows, nodes


def test_c_nearest_reconnects_iteratively_and_freezes_parent_evidence():
    entry, turns, nodes = c_fixture()
    rows = {r["record_id"]: r for r in turns}
    assert place(entry, turns[::-1], nodes, step=Step.C) == 5
    assert rows["c"]["parent_member_ids"] == ["b"]
    assert rows["c"]["c_link_round"] == 1 and rows["c"]["link_round"] is None
    assert rows["e"]["parent_member_ids"] == ["c"] and rows["e"]["c_depth_round"] == 1
    assert rows["g"]["parent_member_ids"] == ["c", "d"]
    assert rows["g"]["tree_method"] == "inferred_same_parent"
    assert rows["g"]["c_link_round"] == 2 and rows["g"]["tree_depth"] == 4
    assert rows["g"]["parent_node_id"] == rows["late"]["node_id"] == rows["c"]["node_id"]
    assert rows["last"]["parent_member_ids"] == ["z"]
    assert rows["last"]["c_link_round"] == 2 and rows["last"]["tree_depth"] == 6
    assert rows["last"]["depends_on_missing"] and not rows["last"]["depends_on_a3"]
    assert entry["unplaced"] == 0 and entry["nodes"] == 10
    assert entry["tree_status"] == "linked_with_missing"
    assert [n["member_ids"] for n in nodes if n["is_inferred_missing"]] == [[]]


def test_c_ties_and_unplaced_candidates_do_not_use_record_order():
    entry, rows, nodes = c_fixture()
    rows[3]["created_time"] = rows[2]["created_time"]
    assert place(entry, rows, nodes, step=Step.C) == 5
    assert entry["unplaced"] == 7
    assert all(not r["c_link_round"] and not r["c_depth_round"] for r in rows)
    assert rows[4]["parent_node_id"] is None and rows[5]["parent_node_id"] == "c"


@pytest.mark.parametrize("bad", [["r", "a", "b"], ["a", "z"], ["b", "b"], ["a", "u"]])
def test_c_rejects_root_later_duplicate_and_wrong_author(bad):
    entry, rows, nodes = c_fixture()
    rows[4]["earlier_ids"] = bad
    with pytest.raises(ValueError, match="Invalid C candidate set"):
        place(entry, rows, nodes, step=Step.C)


def test_c_export_and_cli(tmp_path):
    cli, raw, paths = cli_workspace(tmp_path)
    entry, rows, nodes = c_fixture()
    hashes = {}
    for name, items in zip(FILES, ([entry], rows, nodes), strict=True):
        dest = paths["processed"] / name
        pq.write_table(pa.Table.from_pylist(items), tmp_path / dest)
        hashes[dest.as_posix()] = sha256(tmp_path / dest)
    meta = dict(
        status="verified",
        settings=dict(
            event="ts",
            run_id="prior",
            input=dict(selection=dict(scope="unplaced_parentless_later_only")),
        ),
        inputs={raw.as_posix(): sha256(tmp_path / raw)},
        outputs_sha256=hashes,
    )
    (tmp_path / paths["00_prepare"] / "b_under_root.json").write_text(
        json.dumps(meta), encoding="utf8"
    )
    stats = export(tmp_path / paths["processed"], tmp_path, step=Step.C)
    assert stats["by_round"] == {"1": 3, "2": 2}
    assert stats["direct_placed"] == 5 and stats["downstream"] == 2
    assert stats["node_reduction"] == 2 and stats["new_linked"] == 1
    body = c_nearest.report(tmp_path, stats)
    assert "same" not in body and "5、7" in body
    with pytest.raises(ValueError, match="prior overlay"):
        export(tmp_path, tmp_path, step=Step.C)
    cmd = [sys.executable, str(tmp_path / cli), "--run-id", "out", "--b-under-root-run-id", "prior"]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/out/00_prepare"
    result = json.loads((stage / "c_nearest.json").read_text(encoding="utf8"))
    assert result["status"] == "verified" and result["counts"] == stats
    assert (stage / "c_nearest.md").read_text(encoding="utf8") == body
    assert all(sha256(tmp_path / f) == h for f, h in result["outputs_sha256"].items())
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0


def d_fixture(*, resume=True):
    # The reviewed parent "z" sorts AFTER "a". Only the nominated edge sets their order.
    entry, templates, _ = c_fixture()
    sequence = [
        ("r", "X", None, None, "root", 0, 0),
        ("u", "U", None, "r", "direct_root", 1, 1),
        ("z", "X", "U", "u", "single_reply", 2, 2),
        ("a", "W", "X", None, "uncertain_time", None, 2),
        ("e", "X", "W", "a", "single_reply", None, 4),
    ]
    if resume:
        sequence.extend(
            [
                ("d", "W", "X", None, "multiple", None, 5),
                ("g", "G", "W", None, "multiple", None, 6),
            ]
        )
    turns = []
    for rid, writer, target, parent, state, depth, minute in sequence:
        when = datetime(2022, 1, 1, 0, minute)
        turns.append(
            dict(
                templates[0],
                record_id=rid,
                node_id=rid,
                level="root" if rid == "r" else "reply",
                author_id=writer,
                reply_to_author_id=target,
                state=state,
                same_time=int(rid == "a"),
                unknown_time=0,
                tree_depth=depth,
                tree_method=state if parent else None,
                parent_member_ids=[parent] if parent else [],
                parent_node_id=parent,
                parent_has_placeholder=False if parent else None,
                created_time=when,
                excel_row=len(turns) + 2,
                earlier_ids=[
                    r["record_id"]
                    for r in turns
                    if r["level"] == "reply"
                    and r["author_id"] == target
                    and r["created_time"] < when
                ],
                link_round=0 if parent else None,
                depth_round=0 if depth is not None else None,
                c_link_round=None,
                c_depth_round=None,
            )
        )
    turns, nodes = resolve(turns)
    entry.update(
        replies=len(turns) - 1,
        nodes=len(nodes),
        inferred_nodes=0,
        tree_status="partial",
        unplaced=len(turns) - 3,
        direct=0,
    )
    return entry, turns, nodes


@pytest.mark.parametrize("resume", [True, False])
def test_d_reviewed_link_precedes_strict_c_rounds_and_propagates_existing_depth(resume):
    entry, turns, nodes = d_fixture(resume=resume)
    rows = {r["record_id"]: r for r in turns}
    case = SameTimeCase("r", "a", "z")
    rows["z"]["c_depth_round"] = 7
    assert place(entry, turns[::-1], nodes, step=Step.D, case=case) == (3 if resume else 1)
    assert rows["z"]["c_depth_round"] == 7 and not rows["z"]["d_depth_round"]
    assert rows["a"]["tree_method"] == "inferred_unique_same_time"
    assert rows["a"]["parent_member_ids"] == ["z"] and rows["a"]["earlier_ids"] == []
    assert rows["a"]["state"] == "uncertain_time" and rows["a"]["d_link_round"] == 1
    assert rows["e"]["d_link_round"] is None and rows["e"]["d_depth_round"] == 1
    assert rows["e"]["tree_depth"] == 4
    assert entry["unplaced"] == 0 and entry["tree_status"] == "complete"
    assert entry["inferred_nodes"] == 0 and len(nodes) == len(turns)
    if resume:
        assert rows["d"]["d_link_round"] == 2 and rows["d"]["parent_member_ids"] == ["e"]
        assert rows["g"]["d_link_round"] == 3 and rows["g"]["parent_member_ids"] == ["d"]
        assert nodes[-1]["path_node_ids"] == ["r", "u", "z", "a", "e", "d", "g"]


@pytest.mark.parametrize(
    "bad", ["missing", "root", "target", "earlier", "tie", "unknown", "later", "state", "count"]
)
def test_d_refuses_wrong_or_ambiguous_pair(bad):
    entry, turns, nodes = d_fixture()
    case = SameTimeCase("r", "a", "r" if bad == "root" else "z")
    focus = turns[3]
    if bad == "missing":
        case = ReviewedCase("r", "a")
    elif bad == "target":
        focus["reply_to_author_id"] = "U"
    elif bad in ("earlier", "tie", "unknown"):
        turns[4]["created_time"] = {
            "earlier": turns[1]["created_time"],
            "tie": focus["created_time"],
            "unknown": None,
        }[bad]
    elif bad == "later":
        turns[2]["created_time"] = turns[4]["created_time"]
    elif bad == "state":
        focus["state"] = "multiple"
    elif bad == "count":
        focus["same_time"] = 2
    with pytest.raises(ValueError, match="same-time"):
        place(entry, turns, nodes, step=Step.D, case=case)
    assert focus["parent_node_id"] is None


def test_d_export_and_cli(tmp_path):
    cli, raw, paths = cli_workspace(tmp_path)
    entry, turns, nodes = d_fixture()
    hashes = {}
    for name, items in zip(FILES, ([entry], turns, nodes), strict=True):
        dest = paths["processed"] / name
        pq.write_table(pa.Table.from_pylist(items), tmp_path / dest)
        hashes[dest.as_posix()] = sha256(tmp_path / dest)
    meta = dict(
        status="verified",
        settings=dict(
            event="ts",
            run_id="prior",
            input=dict(selection=dict(scope="unplaced_parentless_multiple")),
        ),
        inputs={raw.as_posix(): sha256(tmp_path / raw)},
        outputs_sha256=hashes,
    )
    (tmp_path / paths["00_prepare"] / "c_nearest.json").write_text(
        json.dumps(meta), encoding="utf8"
    )
    cmd = [sys.executable, str(tmp_path / cli), "--run-id", "out", "--c-nearest-run-id", "prior"]
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    cmd += ["--same-time-case", "r", "a", "z"]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/out/00_prepare"
    result = json.loads((stage / "d_same_time.json").read_text(encoding="utf8"))
    stats = result["counts"]
    assert result["status"] == "verified" and stats["by_round"] == {"1": 1, "2": 1, "3": 1}
    assert stats["direct_placed"] == 3 and stats["downstream"] == 1 and stats["unplaced"] == 0
    assert stats["reviewed_parent"] == "z" and stats["new_linked"] == 1
    assert "同秒" in (stage / "d_same_time.md").read_text(encoding="utf8")
    assert all(sha256(tmp_path / f) == h for f, h in result["outputs_sha256"].items())
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    with pytest.raises(ValueError, match="prior overlay"):
        export(
            tmp_path / "data/processed/ts/out",
            tmp_path,
            step=Step.D,
            case=SameTimeCase("r", "a", "z"),
        )


def test_b_single_case_export_and_cli(tmp_path):
    cli, raw, paths = cli_workspace(tmp_path)
    source = tmp_path / paths["processed"]
    e1, r1, n1 = b_fixture("p")
    e2, r2, n2 = b_fixture("q")
    e3, r3, n3 = a3_fixture()
    r3[7]["reply_to_author_id"] = r3[8]["author_id"]
    place(e3, r3, n3, step=Step.A3)
    hashes = {}
    for name, items in zip(FILES, ([e1, e2, e3], r1 + r2 + r3, n1 + n2 + n3), strict=True):
        dest = source / name
        pq.write_table(pa.Table.from_pylist(items), dest)
        hashes[dest.relative_to(tmp_path).as_posix()] = sha256(dest)
    case = ReviewedCase("p", "p1")
    with pytest.raises(ValueError, match="prior overlay"):
        export(source, tmp_path, step=Step.B_CASE, case=ReviewedCase("x", "p1"))
    stats = export(source, tmp_path, step=Step.B_CASE, case=case)
    assert stats["new_linked"] == stats["direct_placed"] == stats["new_inferred"] == 1
    assert stats["downstream"] == 2 and stats["remaining_b"] == 2
    rows = pq.read_table(tmp_path / FILES[1]).to_pylist()
    nodes = pq.read_table(tmp_path / FILES[2]).to_pylist()
    assert rows[4:] == r2 + r3 and nodes[5:] == n2 + n3
    gap = nodes[1]
    assert gap["is_inferred_missing"] and not gap["member_ids"] and gap["author_id"] == "B"
    assert gap["parent_node_id"] == "p" and gap["supporting_record_ids"] == ["p1"]
    assert not {"raw_text", "created_time", "record_id"} & gap.keys()
    assert rows[1]["state"] == "later_only" and rows[1]["parent_member_ids"] == []
    assert rows[1]["parent_node_id"] == gap["node_id"] and rows[1]["missing_action"] == "b_reviewed"
    assert nodes[4]["path_node_ids"] == ["p", gap["node_id"], "p1", "p2", "p3"]
    assert [r["tree_depth"] for r in rows[:4]] == [0, 2, 3, 4]
    assert all(r["depends_on_missing"] and not r["depends_on_a3"] for r in rows[1:4])
    body = b_report(tmp_path, stats)
    assert "【缺失评论】" in body and "source " not in body
    with pytest.raises(ValueError, match="prior overlay"):
        export(tmp_path, tmp_path, step=Step.B_CASE, case=case)
    meta = dict(
        status="verified",
        settings=dict(
            event="ts",
            run_id="prior",
            input=dict(selection=dict(scope="unplaced_parentless_no_match_incomplete_authors")),
        ),
        inputs={raw.as_posix(): sha256(tmp_path / raw)},
        outputs_sha256=hashes,
    )
    (tmp_path / paths["00_prepare"] / "a3_under_root.json").write_text(
        json.dumps(meta), encoding="utf8"
    )
    cmd = [sys.executable, str(tmp_path / cli), "--run-id", "out", "--a3-run-id", "prior"]
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/out").exists()
    cmd.extend(["--reviewed-case", *case])
    subprocess.run(cmd, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/out/00_prepare"
    result = json.loads((stage / "b_reviewed.json").read_text(encoding="utf8"))
    assert result["status"] == "verified" and result["counts"] == stats
    assert (stage / "b_reviewed.md").read_text(encoding="utf8") == body
    assert all(sha256(tmp_path / f) == h for f, h in result["outputs_sha256"].items())
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0

    # Advance the verified single case to a grouped batch. The prior tree stays unchanged.
    batch = tmp_path / "batch"
    batch.mkdir()
    stats2 = export(tmp_path, batch, step=Step.B_ROOT)
    assert stats2["direct_placed"] == stats2["new_inferred"] == stats2["new_linked"] == 2
    assert stats2["remaining_b"] == stats2["remaining_posts"] == 0 and stats2["downstream"] == 2
    saved = pq.read_table(batch / FILES[1]).to_pylist()
    new_nodes = pq.read_table(batch / FILES[2]).to_pylist()
    assert saved[:4] == rows[:4] and new_nodes[:5] == nodes[:5]
    assert saved[5]["parent_node_id"] != gap["node_id"]
    assert saved[5]["reply_to_author_id"] == gap["author_id"]
    assert saved[5]["missing_action"] == "b_under_root"
    assert saved[-1]["depends_on_a3"] and saved[-2]["tree_depth"] == 2
    body2 = b_root_report(batch, stats2)
    assert "【缺失评论】" in body2 and "source " not in body2
    with pytest.raises(ValueError, match="prior overlay"):
        export(batch, tmp_path, step=Step.B_ROOT)
    cmd2 = [sys.executable, str(tmp_path / cli), "--run-id", "full", "--b-reviewed-run-id", "out"]
    subprocess.run(cmd2, cwd=tmp_path, check=True)
    stage2 = tmp_path / "outputs/runs/ts/full/00_prepare"
    result2 = json.loads((stage2 / "b_under_root.json").read_text(encoding="utf8"))
    assert result2["status"] == "verified" and result2["counts"] == stats2
    assert (stage2 / "b_under_root.md").read_text(encoding="utf8") == body2
    assert all(sha256(tmp_path / f) == h for f, h in result2["outputs_sha256"].items())
    assert subprocess.run(cmd2, cwd=tmp_path, check=False).returncode != 0


def test_cli_from_pinned_prior_overlay(tmp_path):
    cli, raw, paths = cli_workspace(tmp_path)
    entry, rows, nodes = fixture()
    hashes = {}
    for name, items in zip(FILES, ([entry], rows, nodes), strict=True):
        dest = paths["processed"] / name
        pq.write_table(pa.Table.from_pylist(items), tmp_path / dest)
        hashes[dest.as_posix()] = sha256(tmp_path / dest)
    meta = dict(
        status="verified",
        settings=dict(
            event="ts", run_id="prior", input=dict(selection=dict(scope="base_unplaced_positive"))
        ),
        inputs={raw.as_posix(): sha256(tmp_path / raw)},
        outputs_sha256=hashes,
    )
    (tmp_path / paths["00_prepare"] / "placeholders.json").write_text(
        json.dumps(meta), encoding="utf8"
    )
    cmd = [sys.executable, str(tmp_path / cli), "--run-id", "out", "--placeholder-run-id", "prior"]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/out/00_prepare"
    result = json.loads((stage / "root_author.json").read_text(encoding="utf8"))
    assert result["status"] == "verified" and result["counts"]["new_inferred"] == 2
    assert result["counts"]["downstream"] == 1 and result["counts"]["remaining_a"] == 1
    assert result["counts"]["consecutive"] == 1
    assert all(sha256(tmp_path / f) == h for f, h in result["outputs_sha256"].items())
    report = (stage / "root_author.md").read_text(encoding="utf8")
    assert "【缺失评论】" in report and "source d" not in report
    a2 = [sys.executable, str(tmp_path / cli), "--run-id", "self", "--root-author-run-id", "out"]
    subprocess.run(a2, cwd=tmp_path, check=True)
    stage2 = tmp_path / "outputs/runs/ts/self/00_prepare"
    meta2 = json.loads((stage2 / "self_reply.json").read_text(encoding="utf8"))
    assert meta2["status"] == "verified" and meta2["counts"]["new_inferred"] == 1
    assert meta2["counts"]["remaining_a"] == 0 and meta2["counts"]["new_linked"] == 1
    assert all(sha256(tmp_path / f) == h for f, h in meta2["outputs_sha256"].items())
    saved = pq.read_table(tmp_path / "data/processed/ts/self/comments.parquet").to_pylist()
    assert saved[4]["a1_anchor_record_id"] == "c" and saved[7]["tree_depth"] == 2
    assert "【缺失评论】" in (stage2 / "self_reply.md").read_text(encoding="utf8")
    # Exercise A3 with two groups and a real downstream reply.
    prior3 = initialize(tmp_path, "ts", "deferred")
    e3, r3, n3 = a3_fixture()
    hashes3 = {}
    for name, items in zip(FILES, ([e3], r3, n3), strict=True):
        path = prior3["processed"] / name
        # An all-empty support list otherwise infers list<null>, unlike the typed A2 export.
        schema = (
            None if name == FILES[0] else pq.read_schema(tmp_path / "data/processed/ts/self" / name)
        )
        pq.write_table(pa.Table.from_pylist(items, schema=schema), tmp_path / path)
        hashes3[path.as_posix()] = sha256(tmp_path / path)
    meta2["settings"]["run_id"] = "deferred"
    meta2["outputs_sha256"] = hashes3
    (tmp_path / prior3["00_prepare"] / "self_reply.json").write_text(
        json.dumps(meta2), encoding="utf8"
    )
    cmd3 = [
        sys.executable,
        str(tmp_path / cli),
        "--run-id",
        "result",
        "--self-reply-run-id",
        "deferred",
    ]
    subprocess.run(cmd3, cwd=tmp_path, check=True)
    stage3 = tmp_path / "outputs/runs/ts/result/00_prepare"
    meta3 = json.loads((stage3 / "a3_under_root.json").read_text(encoding="utf8"))
    assert meta3["status"] == "verified" and meta3["counts"]["new_inferred"] == 2
    assert meta3["counts"]["direct_placed"] == 3 and meta3["counts"]["downstream"] == 1
    assert meta3["counts"]["remaining_a"] == 0 and meta3["counts"]["unplaced"] == 1
    assert all(sha256(tmp_path / f) == h for f, h in meta3["outputs_sha256"].items())
    assert "【缺失评论】" in (stage3 / "a3_under_root.md").read_text(encoding="utf8")
    assert subprocess.run(cmd3, cwd=tmp_path, check=False).returncode != 0
    cmd3[3] = "bad"
    (tmp_path / prior3["processed"] / FILES[2]).write_bytes(b"tampered")
    assert subprocess.run(cmd3, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/bad").exists()
    assert subprocess.run(a2, cwd=tmp_path, check=False).returncode != 0
    a2[3] = "invalid"
    (tmp_path / "data/processed/ts/out/nodes.parquet").write_bytes(b"broken")
    assert subprocess.run(a2, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/invalid").exists()
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    (tmp_path / paths["processed"] / FILES[1]).write_bytes(b"broken")
    cmd[3] = "changed"
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/changed").exists()
