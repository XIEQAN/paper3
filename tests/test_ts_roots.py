import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from openpyxl import Workbook

from opinion_morality import comment_trees, ts_replies, ts_roots
from opinion_morality.ts_replies import FIELDS, PRIMARY, REFERENCE
from opinion_morality.workspace import SOURCES, TEMPLATE, WORKFLOW, sha256

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path("scripts/targets/consolidate_ts_roots.py")
PRIOR = Path("scripts/targets/deduplicate_ts_replies.py")
PROFILE = Path("scripts/targets/profile_ts_texts.py")
CLEAN = Path("scripts/targets/clean_ts_texts.py")
ELIGIBILITY = Path("scripts/targets/prepare_ts_eligibility.py")
CONTEXT = Path("scripts/targets/profile_ts_context.py")
TREES = Path("scripts/targets/build_ts_trees.py")
BASE = {
    "contentId": "000123456789012345678901",
    "comment_id": "0002",
    "comment_content": "=保留空格🙂\n第二行 ",
    "created_time": datetime(2024, 1, 1),
    "comment_author_id": "000009",
    "like_count": "0",
}
A = BASE | {"child_content": "甲"}
B = BASE | {"child_content": "乙"}


def save(folder, source, rows):
    path = folder / source[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    sheet = book.active
    sheet.title = source[1]
    sheet.append(FIELDS)
    for row in rows:
        sheet.append([row.get(name) for name in FIELDS])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    book.save(path)
    book.close()


def prepare(folder, main, mirror):
    save(folder, PRIMARY, main)
    save(folder, REFERENCE, mirror)
    ts_replies.export(folder, folder)
    return folder / "replies.parquet"


def test_root_keys_and_differences(tmp_path):
    changed = B | {
        "created_time": datetime(2024, 1, 2),
        "like_count": None,
        "comment_author_name": "姓名",
    }
    other_content = BASE | {"contentId": "123"}
    other_root = BASE | {"comment_id": "2"}
    replies = prepare(tmp_path, [A, B, changed, other_content, other_root], [B, A, other_content])
    save(tmp_path, REFERENCE, [B, A, other_content | {"comment_content": "另一版"}])
    stats = ts_roots.export(tmp_path, tmp_path, replies)
    assert stats["roots"] == 3 and stats["roots_without_replies"] == 2
    assert stats["reply_links"] == 3 and stats["roots_with_differences"] == 2
    assert ts_roots.verify(tmp_path, tmp_path, replies) == 8
    records = pq.read_table(tmp_path / "roots.parquet").to_pylist()
    assert {k: records[0][k] for k in BASE} == BASE
    assert records[0]["primary_count"] == 3 and records[0]["reference_count"] == 2
    assert records[0]["reply_record_count"] == 3 and records[0]["difference_count"] == 3
    assert all(not k.startswith("child_") for k in records[0])
    diff = tmp_path / "root_differences.parquet"
    changes = pq.read_table(diff)
    assert [(x["field"], x["source_value"]) for x in changes.to_pylist()] == [
        ("created_time", "2024-01-02T00:00:00"),
        ("like_count", None),
        ("comment_author_name", "姓名"),
        ("comment_content", "另一版"),
    ]
    pq.write_table(changes.slice(1), diff)
    with pytest.raises(ValueError):
        ts_roots.verify(tmp_path, tmp_path, replies)


def test_repeated_root_and_broken_source(tmp_path):
    replies = prepare(tmp_path, [A, B, B, BASE | {"comment_id": "003"}], [B])
    stats = ts_roots.export(tmp_path, tmp_path, replies)
    assert stats["reply_links"] == 2 and stats["differences_by_field"] == {}
    assert pq.read_table(tmp_path / "root_differences.parquet").num_rows == 0
    assert ts_roots.verify(tmp_path, tmp_path, replies) == 5
    path = tmp_path / "root_sources.parquet"
    table = pq.read_table(path)
    pq.write_table(table.take([0, 1, 1, 3, 4]), path)
    with pytest.raises(ValueError, match="source"):
        ts_roots.verify(tmp_path, tmp_path, replies)


def test_unmatched_root_and_reply_fail(tmp_path):
    replies = prepare(tmp_path, [A], [A])
    save(tmp_path, REFERENCE, [A | {"comment_id": "missing"}])
    with pytest.raises(ValueError, match="absent"):
        ts_roots.export(tmp_path, tmp_path, replies)
    save(tmp_path, REFERENCE, [A])
    pq.write_table(
        pa.table({"contentId": ["000"], "comment_id": ["0002"], "record_id": ["r"]}), replies
    )
    with pytest.raises(ValueError, match="Unmatched"):
        ts_roots.export(tmp_path, tmp_path, replies)


def test_fresh_cli_batch_and_pinned_inputs(tmp_path):
    for path in (
        TEMPLATE,
        WORKFLOW,
        PRIOR,
        SCRIPT,
        PROFILE,
        CLEAN,
        ELIGIBILITY,
        CONTEXT,
        TREES,
        TREES.with_name("tree_reader.html"),
        Path("uv.lock"),
    ):
        (tmp_path / path).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / path, tmp_path / path)
    targeted = A | {
        "child_reply_to_author_id": BASE["comment_author_id"],
        "child_created_time": datetime(2024, 1, 2),
    }
    save(tmp_path, PRIMARY, [targeted, B | {"comment_id": "003"}, BASE | {"comment_id": "003"}])
    save(tmp_path, REFERENCE, [targeted])
    posts = "data/raw/ts/tangshan_zhuihu_question_table.xlsx"
    book = Workbook()
    book.active.append(["title", "id", "answerId", "type", "content"])
    book.active.append(["X", "0001", BASE["contentId"], "answer", "示例"])
    book.save(tmp_path / posts)
    (tmp_path / SOURCES).write_text(
        "".join(f"{sha256(tmp_path / p)}  {p}\n" for p in [PRIMARY[0], REFERENCE[0], posts]),
        encoding="utf-8",
    )
    subprocess.run(
        [sys.executable, str(tmp_path / PRIOR), "--run-id", "prior"], cwd=tmp_path, check=True
    )
    cmd = [sys.executable, str(tmp_path / SCRIPT), "--reply-run-id", "prior", "--run-id", "fresh"]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/fresh/00_prepare/root_consolidation.json"
    data = json.loads(stage.read_text(encoding="utf-8"))
    assert data["status"] == "verified" and data["counts"]["verified_sources"] == 4
    assert len(data["outputs_sha256"]) == 4
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    profile = [
        sys.executable,
        str(tmp_path / PROFILE),
        "--root-run-id",
        "fresh",
        "--reply-run-id",
        "prior",
        "--run-id",
        "stats",
    ]
    subprocess.run(profile, cwd=tmp_path, check=True)
    output = tmp_path / "outputs/runs/ts/stats/00_prepare/text_profile.json"
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "verified"
    assert result["counts"] == {"root": 2, "reply": 2, "all": 4, "excluded": 0}
    assert result["statistics"]["all"]["flags"]["newline"] == 2
    assert subprocess.run(profile, cwd=tmp_path, check=False).returncode != 0
    clean = [
        sys.executable,
        str(tmp_path / CLEAN),
        "--profile-run-id",
        "stats",
        "--run-id",
        "texts",
    ]
    subprocess.run(clean, cwd=tmp_path, check=True)
    cleaned = tmp_path / "outputs/runs/ts/texts/00_prepare/text_cleaning.json"
    report = json.loads(cleaned.read_text(encoding="utf-8"))
    assert report["status"] == "verified" and report["counts"]["verified_records"] == 4
    assert subprocess.run(clean, cwd=tmp_path, check=False).returncode != 0
    scope = [
        sys.executable,
        str(tmp_path / ELIGIBILITY),
        "--clean-run-id",
        "texts",
        "--run-id",
        "scope",
    ]
    subprocess.run(scope, cwd=tmp_path, check=True)
    path = tmp_path / "outputs/runs/ts/scope/00_prepare/eligibility.json"
    eligible = json.loads(path.read_text(encoding="utf-8"))
    assert eligible["status"] == "verified" and eligible["counts"]["all"]["eligible"] == 4
    assert subprocess.run(scope, cwd=tmp_path, check=False).returncode != 0
    context = [
        sys.executable,
        str(tmp_path / CONTEXT),
        "--eligibility-run-id",
        "scope",
        "--run-id",
        "context",
    ]
    subprocess.run(context, cwd=tmp_path, check=True)
    audit = tmp_path / "outputs/runs/ts/context/00_prepare/context.json"
    info = json.loads(audit.read_text(encoding="utf-8"))
    assert info["status"] == "verified"
    assert info["counts"]["all"]["state"] == {"missing_target": 1, "single_root": 1}
    assert info["counts"]["posts"]["answer"]["posts"] == 1
    assert subprocess.run(context, cwd=tmp_path, check=False).returncode != 0
    context[-1] = "direct"
    subprocess.run([*context, "--empty-target-is-root"], cwd=tmp_path, check=True)
    direct = tmp_path / "outputs/runs/ts/direct/00_prepare/context.json"
    totals = json.loads(direct.read_text(encoding="utf-8"))["counts"]["all"]
    assert totals["confirmed"] == totals["single"] == 1 and totals["reached"] == 2
    data = pq.read_table(tmp_path / "data/interim/ts/direct/context.parquet").to_pylist()
    for row in data:
        expected = row["root_record_id"] if row["state"] == "direct_root" else None
        assert row["confirmed_parent_id"] == expected
    context[-1] = "replies_only"
    latest = [*context, "--empty-target-is-root", "--nonempty-target-replies-only"]
    subprocess.run(latest, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/replies_only/00_prepare"
    result = json.loads((stage / "context.json").read_text(encoding="utf-8"))
    assert result["status"] == "verified" and "--nonempty-target-replies-only" in result["command"]
    assert result["counts"]["all"]["state"] == {"direct_root": 1, "no_match": 1}
    assert result["counts"]["eligible"]["reached"] == 1
    assert "排除根评论" in (stage / "context.md").read_text(encoding="utf-8")
    assert subprocess.run(latest, cwd=tmp_path, check=False).returncode != 0
    context[-1] = "parents"
    parents = [*context, "--use-unique-reply-parent"]
    assert subprocess.run(parents, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/parents").exists()
    parents.extend(["--empty-target-is-root", "--nonempty-target-replies-only"])
    subprocess.run(parents, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/parents/00_prepare"
    result = json.loads((stage / "context.json").read_text(encoding="utf-8"))
    assert result["status"] == "verified" and "--use-unique-reply-parent" in result["command"]
    assert result["counts"]["all"]["assigned"] == 1
    assert result["counts"]["eligible"]["inferred_parent"] == 0
    assert result["settings"]["input"]["relation_rules"]["unique_candidate"] == "inferred_parent"
    assert subprocess.run(parents, cwd=tmp_path, check=False).returncode != 0
    context[-1] = "first"
    first = [*context, "--prefer-first-level"]
    assert subprocess.run(first, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/first").exists()
    first.extend(parents[len(context) :])
    subprocess.run(first, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/first/00_prepare"
    result = json.loads((stage / "context.json").read_text(encoding="utf-8"))
    assert result["status"] == "verified" and "--prefer-first-level" in result["command"]
    assert result["counts"]["all"]["tree_assigned"] == 1
    assert "一级节点优先" in (stage / "context.md").read_text(encoding="utf-8")
    data = pq.read_table(tmp_path / "data/interim/ts/first/context.parquet").to_pylist()
    [top] = [row for row in data if row["state"] == "direct_root"]
    assert top["parent_member_ids"] == [top["root_record_id"]]
    assert top["tree_depth"] == 1 and top["parent_node_id"] == top["root_record_id"]
    assert subprocess.run(first, cwd=tmp_path, check=False).returncode != 0
    context[-1] = "branches"
    branches = [*context, "--nearest-same-depth"]
    assert subprocess.run(branches, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/branches").exists()
    branches.extend(first[len(context) :])
    subprocess.run(branches, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/branches/00_prepare"
    result = json.loads((stage / "context.json").read_text(encoding="utf-8"))
    assert result["status"] == "verified" and "--nearest-same-depth" in result["command"]
    assert result["counts"]["all"]["branch_selected"] == 0
    assert "最后发言时间" in (stage / "context.md").read_text(encoding="utf-8")
    table = pq.read_table(tmp_path / "data/interim/ts/branches/context.parquet")
    assert table["branch_last_time"].null_count == len(table)
    assert subprocess.run(branches, cwd=tmp_path, check=False).returncode != 0
    context[-1] = "same_parent"
    merged = [*context, "--merge-same-parent"]
    assert subprocess.run(merged, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/same_parent").exists()
    merged.extend(branches[len(context) :])
    subprocess.run(merged, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/same_parent/00_prepare"
    result = json.loads((stage / "context.json").read_text(encoding="utf-8"))
    assert result["status"] == "verified" and "--merge-same-parent" in result["command"]
    assert result["counts"]["all"]["same_parent_selected"] == 0
    assert result["counts"]["all"]["tree_depths"] == {"1": 1}
    assert "同父合并" in (stage / "context.md").read_text(encoding="utf-8")
    assert subprocess.run(merged, cwd=tmp_path, check=False).returncode != 0
    context[-1] = "nearest_known"
    nearest = [*context, "--nearest-known-depth"]
    assert subprocess.run(nearest, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/nearest_known").exists()
    nearest.extend(merged[len(context) :])
    subprocess.run(nearest, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/nearest_known/00_prepare"
    result = json.loads((stage / "context.json").read_text(encoding="utf-8"))
    assert result["status"] == "verified" and "--nearest-known-depth" in result["command"]
    assert result["settings"]["input"]["relation_rules"]["interaction_priority"] is False
    assert result["counts"]["all"]["nearest_selected"] == 0
    assert "既往互动" in (stage / "context.md").read_text(encoding="utf-8")
    assert subprocess.run(nearest, cwd=tmp_path, check=False).returncode != 0
    trees = [
        sys.executable,
        str(tmp_path / TREES),
        "--run-id",
        "trees",
        "--context-run-id",
        "branches",
    ]
    assert subprocess.run(trees, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/trees").exists()
    trees[-1] = "nearest_known"
    subprocess.run(trees, cwd=tmp_path, check=True)
    stage = tmp_path / "outputs/runs/ts/trees/00_prepare"
    result = json.loads((stage / "trees.json").read_text(encoding="utf-8"))
    assert result["status"] == "verified" and len(result["outputs_sha256"]) == 6
    assert result["counts"]["groups"]["unlinked"]["trees"] == 1
    assert result["counts"]["groups"]["complete"]["trees"] == 1
    folder = tmp_path / "data/processed/ts/trees"
    comments = pq.read_table(folder / "complete_comments.parquet")
    assert comments["tree_depth"].to_pylist() == [0, 1]
    assert comments["raw_text"].to_pylist() == [BASE["comment_content"], B["child_content"]]
    assert comments["comment_id"].to_pylist() == ["003", "003"]
    assert comments["excel_row"].to_pylist() == [3, 3]
    assert BASE["contentId"] in (stage / "trees.html").read_text(encoding="utf-8")
    assert len(pq.read_table(folder / "all_links.parquet")) == 4
    sources = {
        "context": tmp_path / "data/interim/ts/nearest_known/context.parquet",
        "eligible": tmp_path / "data/processed/ts/scope/eligible_ids.parquet",
        "comments": tmp_path / "data/processed/ts/texts/comments.parquet",
        "root": tmp_path / "data/interim/ts/fresh/roots.parquet",
        "root_sources": tmp_path / "data/interim/ts/fresh/root_sources.parquet",
        "reply": tmp_path / "data/interim/ts/prior/replies.parquet",
        "reply_sources": tmp_path / "data/interim/ts/prior/reply_sources.parquet",
    }
    rerun = tmp_path / "rerun"
    rerun.mkdir()
    counts = comment_trees.export(sources, rerun)
    assert counts == result["counts"]
    assert comment_trees.markdown(counts) == (stage / "trees.md").read_text(encoding="utf-8")
    for name in comment_trees.FILES:
        assert sha256(rerun / name) == sha256(folder / name)
    with pytest.raises(FileExistsError):
        comment_trees.export(sources, rerun)
    broken = tmp_path / "short.parquet"
    pq.write_table(pq.read_table(sources["context"]).slice(0, 3), broken)
    with pytest.raises(ValueError, match="coverage"):
        comment_trees.export({**sources, "context": broken}, rerun)
    assert subprocess.run(trees, cwd=tmp_path, check=False).returncode != 0
    (tmp_path / "data/interim/ts/nearest_known/context.parquet").write_bytes(b"mismatch")
    trees[3] = "bad_context"
    assert subprocess.run(trees, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/bad_context").exists()
    (tmp_path / "data/processed/ts/scope/eligible_ids.parquet").write_bytes(b"mismatch")
    context[-1] = "bad_scope"
    assert subprocess.run(context, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "data/interim/ts/bad_scope").exists()
    (tmp_path / "data/processed/ts/texts/comments.parquet").write_bytes(b"mismatch")
    scope[-1] = "bad_clean"
    assert subprocess.run(scope, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "data/processed/ts/bad_clean").exists()
    (tmp_path / "data/interim/ts/stats/text_features.parquet").write_bytes(b"mismatch")
    clean[-1] = "bad_features"
    assert subprocess.run(clean, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "data/processed/ts/bad_features").exists()
    (tmp_path / "data/interim/ts/fresh/roots.parquet").write_bytes(b"incorrect")
    profile[-1] = "invalid"
    assert subprocess.run(profile, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/invalid").exists()
    (tmp_path / "data/interim/ts/prior/replies.parquet").write_bytes(b"incorrect")
    cmd[-1] = "changed"
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/changed").exists()
