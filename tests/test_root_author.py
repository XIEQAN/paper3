import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opinion_morality.missing_authors import FILES, resolve
from opinion_morality.root_author import Step, place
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


def test_cli_from_pinned_prior_overlay(tmp_path):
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
    paths = initialize(tmp_path, "ts", "prior")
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
