import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from openpyxl import Workbook

from opinion_morality.ts_replies import FIELDS, PRIMARY, REFERENCE, collect, export, verify
from opinion_morality.workspace import SOURCES, TEMPLATE, WORKFLOW, sha256

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path("scripts/targets/deduplicate_ts_replies.py")
BASE = dict.fromkeys(FIELDS)
BASE.update(
    contentId="00012345678901234567890",
    comment_id="0002",
    comment_content="根",
    child_content="=回复🙂\n正文 ",
    child_author_id="0003",
    child_created_time=datetime(2020, 1, 1),
)


def save(root, source, rows, fields=FIELDS):
    filename, title = source
    path = root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.append(fields)
    for row in rows:
        sheet.append([row[name] for name in fields])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    book.save(path)
    book.close()


def test_all_columns_are_part_of_key(tmp_path):
    variants = []
    for name in FIELDS:
        value = datetime(2021, 2, 1) if name.endswith("_time") else "不同"
        variants.append(BASE | {name: value})
    save(tmp_path, PRIMARY, [BASE, *variants, BASE, BASE])
    save(tmp_path, REFERENCE, [BASE, BASE])
    groups, _ = collect(tmp_path)
    assert len(groups) == 23
    first = next(iter(groups.values()))
    assert first.primary == [2, 25, 26]
    assert first.reference == [2, 3]


def test_cli_and_full_source_replay(tmp_path):
    for rel in (SCRIPT, TEMPLATE, WORKFLOW, Path("uv.lock")):
        (tmp_path / rel).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    root_only = {k: None if k.startswith("child_") else v for k, v in BASE.items()}
    trimmed = BASE | {"child_content": BASE["child_content"].strip()}
    save(tmp_path, PRIMARY, [root_only, BASE, trimmed, BASE, root_only])
    save(tmp_path, REFERENCE, [BASE, root_only])
    (tmp_path / SOURCES).write_text(
        "".join(f"{sha256(tmp_path / p)}  {p}\n" for p, _ in (PRIMARY, REFERENCE)),
        encoding="utf-8",
    )
    cmd = [sys.executable, str(tmp_path / SCRIPT), "--run-id", "synthetic"]
    subprocess.run(cmd, cwd=tmp_path, check=True)
    folder = tmp_path / "data/interim/ts/synthetic"
    records = pq.read_table(folder / "replies.parquet").to_pylist()
    assert len(records) == 2
    assert {k: records[0][k] for k in FIELDS} == BASE
    assert [r["occurrence_count"] for r in records] == [2, 1]
    assert [r["duplicate_count"] for r in records] == [1, 0]
    source_file = folder / "reply_sources.parquet"
    links = pq.read_table(source_file)
    assert links["excel_row"].to_pylist() == [3, 5, 2, 4]
    assert links["counted"].to_pylist() == [True, True, False, True]
    assert verify(tmp_path, folder) == 4
    manifest = tmp_path / "outputs/runs/ts/synthetic/00_prepare/reply_deduplication.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["status"] == "verified" and data["counts"]["retained"] == 2
    assert subprocess.run(cmd, cwd=tmp_path, check=False).returncode != 0
    assert (
        sha256(source_file) == data["outputs_sha256"][source_file.relative_to(tmp_path).as_posix()]
    )
    pq.write_table(links.slice(1), source_file)
    with pytest.raises(ValueError, match="Source mismatch"):
        verify(tmp_path, folder)


def test_inconsistent_source_fails_closed(tmp_path):
    save(tmp_path, PRIMARY, [BASE])
    save(tmp_path, REFERENCE, [BASE, BASE])
    with pytest.raises(ValueError, match="Uncovered"):
        collect(tmp_path)
    save(tmp_path, REFERENCE, [BASE], FIELDS[:-1])
    with pytest.raises(ValueError, match="22 Tangshan"):
        collect(tmp_path)
    save(tmp_path, PRIMARY, [BASE | {"comment_id": 2}])
    with pytest.raises(ValueError, match="Unexpected value type"):
        collect(tmp_path)


def test_no_guessing_when_only_auxiliary_fields_present(tmp_path):
    root_only = {k: None if k.startswith("child_") else v for k, v in BASE.items()}
    save(tmp_path, PRIMARY, [root_only | {"child_hot": "1"}])
    with pytest.raises(ValueError, match="Ambiguous"):
        collect(tmp_path)
    save(tmp_path, PRIMARY, [root_only])
    save(tmp_path, REFERENCE, [root_only])
    with pytest.raises(ValueError, match="No primary"):
        collect(tmp_path)


def test_replay_counts_and_duplicate_coordinates(tmp_path):
    save(tmp_path, PRIMARY, [BASE, BASE, BASE, BASE])
    save(tmp_path, REFERENCE, [BASE])
    stats = export(tmp_path, tmp_path)
    assert stats["occurrence_histogram"] == {4: 1}
    assert stats["extra_occurrences"] == 3
    assert verify(tmp_path, tmp_path) == 5
    source_file = tmp_path / "reply_sources.parquet"
    links = pq.read_table(source_file)
    pq.write_table(links.take([0, 0, 2, 3, 4]), source_file)
    with pytest.raises(ValueError, match="Duplicate or misclassified"):
        verify(tmp_path, tmp_path)
