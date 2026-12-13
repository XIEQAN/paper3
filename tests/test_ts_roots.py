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

from opinion_morality import ts_replies, ts_roots
from opinion_morality.ts_replies import FIELDS, PRIMARY, REFERENCE
from opinion_morality.workspace import SOURCES, TEMPLATE, WORKFLOW, sha256

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path("scripts/targets/consolidate_ts_roots.py")
PRIOR = Path("scripts/targets/deduplicate_ts_replies.py")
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
    for path in (TEMPLATE, WORKFLOW, PRIOR, SCRIPT, Path("uv.lock")):
        (tmp_path / path).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / path, tmp_path / path)
    save(tmp_path, PRIMARY, [A, B, BASE | {"comment_id": "003"}])
    save(tmp_path, REFERENCE, [A])
    (tmp_path / SOURCES).write_text(
        "".join(f"{sha256(tmp_path / p)}  {p}\n" for p, _ in (PRIMARY, REFERENCE)), encoding="utf-8"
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
    (tmp_path / "data/interim/ts/prior/replies.parquet").write_bytes(b"incorrect")
    cmd[-1] = "changed"
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    assert not (tmp_path / "outputs/runs/ts/changed").exists()
