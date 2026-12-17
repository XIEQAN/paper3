import json
import shutil
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opinion_morality.reviewed_tree import attach
from opinion_morality.workspace import SOURCES, TEMPLATE, WORKFLOW, initialize, sha256

ROOT = Path(__file__).resolve().parents[1]
CLI = Path("scripts/targets/review_missing_parent.py")


def example():
    turns = [
        ("r", "a", None, None, "root", 0),
        ("b", "b", "000x", None, "no_match", None),
        ("c", "c", "000x", None, "no_match", None),
        ("d", "d", "c", "c", "single_reply", None),
        ("e", "e", "d", "d", "single_reply", None),
        ("f", "f", "d", "d", "single_reply", None),
        ("g", "g", None, "r", "direct_root", 1),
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
            parent_node_id=p,
            parent_member_ids=[p] if p else [],
            state=state,
            tree_status="partial",
            tree_depth=depth,
            tree_method=state if p else None,
            created_time=f"10:0{j}",
            raw_text="example " + i,
            excel_row=j + 2,
        )
        for j, (i, author, target, p, state, depth) in enumerate(turns)
    ]


def test_inferred_author_node_has_no_turn_and_keeps_source_edges():
    original = example()
    comments, nodes = attach(original, "r", ["b", "c"])
    assert [r["tree_depth"] for r in comments] == [0, 2, 2, 3, 4, 4, 1]
    assert [r["depends_on_missing"] for r in comments] == [False] + [True] * 5 + [False]
    [x] = [n for n in nodes if n["is_inferred_missing"]]
    assert x["member_ids"] == [] and x["author_id"] == "000x" and x["parent_node_id"] == "r"
    assert x["supporting_record_ids"] == ["b", "c"]
    assert [n["path_node_ids"] for n in nodes if n["node_id"] == "e"] == [
        ["r", x["node_id"], "c", "d", "e"]
    ]
    assert comments[1]["parent_node_id"] == comments[2]["parent_node_id"] == x["node_id"]
    assert all(not c["parent_member_ids"] for c in comments[1:3])
    assert original == example()
    assert [i for n in nodes for i in n["member_ids"]] == list("rbcdefg")


@pytest.mark.parametrize(
    ("pos", "key", "value"),
    [
        (1, "reply_to_author_id", None),
        (2, "reply_to_author_id", "other"),
        (1, "state", "later_only"),
        (0, "author_id", "000x"),
        (4, "author_id", "000x"),
        (6, "root_record_id", "other"),
        (4, "parent_node_id", "f"),
        (3, "tree_depth", 1),
    ],
)
def test_reject_unsupported_assumptions(pos, key, value):
    turns = example()
    turns[pos][key] = value
    with pytest.raises(ValueError):
        attach(turns, "r", ["c", "b"])


def test_review_cli_is_isolated_and_pinned(tmp_path):
    for p in (TEMPLATE, WORKFLOW, CLI, CLI.with_name("profile_ts_texts.py"), Path("uv.lock")):
        (tmp_path / p).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / p, tmp_path / p)
    file = tmp_path / "data/raw/ts/source.xlsx"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"example")
    (tmp_path / SOURCES).write_text(f"{sha256(file)}  data/raw/ts/source.xlsx\n", encoding="utf8")
    base = initialize(tmp_path, "ts", "base")
    out = base["processed"] / "all_links.parquet"
    source = Path("data/processed/ts/comments.parquet")
    cols = (
        "record_id",
        "root_record_id",
        "contentId",
        "comment_id",
        "author_id",
        "reply_to_author_id",
        "raw_text",
    )
    pq.write_table(pa.Table.from_pylist(example()).select(cols), tmp_path / source)
    pq.write_table(
        pa.Table.from_pylist(
            [
                {
                    k: v
                    for k, v in row.items()
                    if k not in ("author_id", "reply_to_author_id", "raw_text")
                }
                for row in example()
            ]
        ),
        tmp_path / out,
    )
    manifest = dict(
        status="verified",
        settings=dict(event="ts", run_id="base"),
        inputs={source.as_posix(): sha256(tmp_path / source)},
        outputs_sha256={out.as_posix(): sha256(tmp_path / out)},
    )
    (tmp_path / base["00_prepare"] / "trees.json").write_text(json.dumps(manifest), encoding="utf8")
    cmd = [
        sys.executable,
        str(tmp_path / CLI),
        "--run-id",
        "review",
        "--tree-run-id",
        "base",
        "--root-id",
        "r",
        "--reply-ids",
        "b",
        "c",
    ]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    result = tmp_path / "data/processed/ts/review"
    turns = pq.read_table(result / "reviewed_comments.parquet")
    assert turns["tree_depth"].to_pylist() == [0, 2, 2, 3, 4, 4, 1]
    assert len(pq.read_table(result / "reviewed_nodes.parquet")) == 8
    log = json.loads(
        (tmp_path / "outputs/runs/ts/review/00_prepare/review.json").read_text(encoding="utf8")
    )
    assert log["status"] == "verified" and log["counts"]["recovered"] == 5
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    (tmp_path / out).write_bytes(b"changed")
    cmd[3] = "changed"
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/changed").exists()
