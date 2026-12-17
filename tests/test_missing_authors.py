import json
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opinion_morality.missing_authors import resolve
from opinion_morality.workspace import SOURCES, TEMPLATE, WORKFLOW, initialize, sha256


def sample():
    # Two replies to X from the same writer, one to Y and a separate unresolved branch.
    rows = [
        ("r", "a", None, None, "root", 0),
        ("b", "a", "000x", None, "no_match", None),
        ("c", "a", "000x", None, "no_match", None),
        ("d", "a", "000y", None, "no_match", None),
        ("e", "e", "a", "b", "single_reply", None),
        ("f", "f", "z", None, "later_only", None),
        ("g", "z", None, "r", "direct_root", 1),
        ("h", "i", "f", "f", "single_reply", None),
    ]
    return [
        dict(
            record_id=i,
            root_record_id="r",
            contentId="002",
            comment_id="03",
            level="root" if i == "r" else "reply",
            author_id=author,
            reply_to_author_id=target,
            node_id=i,
            parent_node_id=parent,
            parent_member_ids=[parent] if parent else [],
            state=state,
            tree_status="partial",
            tree_depth=depth,
            tree_method=state if parent else None,
            created_time=f"10:0{j}",
            raw_text="example " + i,
            excel_row=j + 2,
        )
        for j, (i, author, target, parent, state, depth) in enumerate(rows)
    ]


def test_multiple_absent_authors_preserve_real_members_and_unresolved_paths():
    original = sample()
    before = deepcopy(original)
    rows, nodes = resolve(original)
    assert original == before
    assert len(rows) == 8
    assert len(nodes) == 10
    assert [r["tree_depth"] for r in rows] == [0, 2, 2, 2, 3, None, 1, None]
    assert [r["depends_on_missing"] for r in rows] == [False] + [True] * 4 + [False] * 3
    assert all(r["tree_status"] == "partial_with_missing" for r in rows)
    assert [r["record_id"] for r in rows if r["merge_review"]] == ["b", "c"]
    fake = {n["author_id"]: n for n in nodes if n["is_inferred_missing"]}
    assert set(fake) == {"000x", "000y"}
    x = fake["000x"]
    assert x["member_ids"] == [] and x["supporting_record_ids"] == ["b", "c"]
    assert x["parent_node_id"] == "r" and x["display_label"] == "【缺失评论】"
    assert not {"record_id", "raw_text", "created_time", "clean_text"} & x.keys()
    assert rows[1]["parent_node_id"] == rows[2]["parent_node_id"] == x["node_id"]
    assert rows[1]["node_id"] != rows[2]["node_id"]
    assert rows[3]["parent_node_id"] == fake["000y"]["node_id"]
    assert rows[1]["parent_member_ids"] == []
    assert rows[4]["parent_member_ids"] == ["b"]
    assert rows[-1]["parent_node_id"] == "f"
    paths = {n["node_id"]: n["path_node_ids"] for n in nodes}
    assert paths["e"] == ["r", x["node_id"], "b", "e"]
    assert paths["h"] is None
    assert sorted(i for n in nodes for i in n["member_ids"]) == sorted(r["record_id"] for r in rows)


@pytest.mark.parametrize("target", ["a", "i", "z"])
def test_root_itself_or_later_author_is_not_absent(target):
    turns = sample()
    for row in turns[1:4]:
        row["reply_to_author_id"] = target
    rows, nodes = resolve(turns)
    assert not any(n["is_inferred_missing"] for n in nodes)
    assert all(r["tree_status"] == "partial" for r in rows)
    assert all(r["missing_action"] == "author_present" for r in rows[1:4])


def test_incomplete_ids_and_other_diagnostics_stay_unplaced():
    turns = sample()
    turns[-1]["author_id"] = None
    rows, nodes = resolve(turns)
    assert len(nodes) == len(turns)
    assert rows[1]["missing_action"] == "incomplete_authors"
    assert rows[5]["missing_action"] is None
    assert all(r["tree_depth"] == s["tree_depth"] for r, s in zip(rows, turns, strict=True))


@pytest.mark.parametrize(
    "field,value",
    [
        ("root_record_id", "bad"),
        ("comment_id", "bad"),
        ("node_id", "r"),
        ("parent_node_id", "e"),
        ("parent_member_ids", ["e"]),
        ("reply_to_author_id", ""),
        ("tree_depth", 1),
        ("record_id", "b"),
    ],
)
def test_inconsistent_source_rejected(field, value):
    turns = sample()
    turns[2][field] = value
    with pytest.raises(ValueError):
        resolve(turns)


def test_cycle_in_unrelated_component_is_rejected():
    turns = sample()
    turns[5].update(parent_node_id="h", parent_member_ids=["h"], tree_method="link")
    with pytest.raises(ValueError):
        resolve(turns)


def test_branch_can_be_reached_without_merging_real_nodes():
    turns = sample()[:5]
    for t in turns:
        t["tree_status"] = "unlinked"
    rows, nodes = resolve(turns)
    assert len(nodes) == 7 and all(t["tree_status"] == "linked_with_missing" for t in rows)
    assert rows[2]["base_tree_depth"] is None and rows[2]["base_tree_status"] == "unlinked"
    assert rows[2]["tree_method"] == "inferred_missing_parent"
    assert not rows[4]["merge_review"]


def test_placeholder_entry_with_pinned_review_and_two_roots(tmp_path):
    root = Path(__file__).resolve().parents[1]
    cli = Path("scripts/targets/place_missing_authors.py")
    single = cli.with_name("review_missing_parent.py")
    for name in (
        TEMPLATE,
        WORKFLOW,
        cli,
        single,
        cli.with_name("profile_ts_texts.py"),
        Path("uv.lock"),
    ):
        (tmp_path / name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(root / name, tmp_path / name)
    file = tmp_path / "data/raw/ts/source.xlsx"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"test")
    (tmp_path / SOURCES).write_text(f"{sha256(file)}  data/raw/ts/source.xlsx\n", encoding="utf8")
    base = initialize(tmp_path, "ts", "base")
    reviewed = sample()[:2]
    for r in reviewed:
        r.update(
            record_id="old" + r["record_id"],
            root_record_id="oldr",
            comment_id="01",
            node_id="old" + r["node_id"],
            tree_status="unlinked",
        )
    rows = reviewed + sample()
    source = base["processed"] / "comments.parquet"
    links = base["processed"] / "all_links.parquet"
    index = base["processed"] / "tree_index.parquet"
    textcols = ["author_id", "reply_to_author_id", "raw_text"]
    full = pa.Table.from_pylist(rows)
    pq.write_table(full.select(["record_id", "root_record_id", *textcols]), tmp_path / source)
    pq.write_table(full.drop(textcols), tmp_path / links)
    pq.write_table(
        pa.Table.from_pylist(
            [
                dict(
                    root_record_id="oldr",
                    contentId="002",
                    comment_id="01",
                    tree_status="unlinked",
                    replies=1,
                    nodes=2,
                    unplaced=1,
                ),
                dict(
                    root_record_id="r",
                    contentId="002",
                    comment_id="03",
                    tree_status="partial",
                    replies=7,
                    nodes=8,
                    unplaced=6,
                ),
            ]
        ),
        tmp_path / index,
    )
    data = dict(
        status="verified",
        settings=dict(run_id="base", event="ts"),
        inputs={source.as_posix(): sha256(tmp_path / source)},
        outputs_sha256={p.as_posix(): sha256(tmp_path / p) for p in (links, index)},
    )
    (tmp_path / base["00_prepare"] / "trees.json").write_text(json.dumps(data), encoding="utf8")
    subprocess.run(
        [
            sys.executable,
            str(tmp_path / single),
            "--run-id",
            "prior",
            "--tree-run-id",
            "base",
            "--root-id",
            "oldr",
            "--reply-ids",
            "oldb",
        ],
        cwd=tmp_path,
        check=True,
    )
    cmd = [
        sys.executable,
        str(tmp_path / cli),
        "--run-id",
        "overlay",
        "--tree-run-id",
        "base",
        "--review-run-id",
        "prior",
        "--example-root",
        "r",
    ]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    out = tmp_path / "data/processed/ts/overlay"
    result = pq.read_table(out / "comments.parquet")
    assert (
        result.select(full.column_names)
        .select(["record_id", "raw_text"])
        .equals(full.select(["record_id", "raw_text"]))
    )
    assert result["tree_depth"].to_pylist() == [0, 2, 0, 2, 2, 2, 3, None, 1, None]
    nodes = pq.read_table(out / "nodes.parquet").to_pylist()
    assert len(nodes) == 13 and sum(n["is_inferred_missing"] for n in nodes) == 3
    assert len({n["node_id"] for n in nodes}) == 13
    folder = tmp_path / "outputs/runs/ts/overlay/00_prepare"
    report = (folder / "placeholders.md").read_text(encoding="utf8")
    assert "【缺失评论】" in report and "000x" not in report
    manifest = json.loads((folder / "placeholders.json").read_text(encoding="utf8"))
    assert manifest["status"] == "verified"
    assert manifest["counts"]["new_inferred"] == 2 and manifest["counts"]["unplaced"] == 2
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    (tmp_path / "data/processed/ts/prior/reviewed_nodes.parquet").write_bytes(b"invalid")
    cmd[3] = "changed"
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/changed").exists()
