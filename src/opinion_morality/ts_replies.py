"""Group Tangshan reply exports by all 22 original cell values, before cleaning."""

from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
from openpyxl import load_workbook  # type: ignore[import-untyped]

PRIMARY = ("data/raw/ts/tangshanzhihu_comment_table_article_video.xlsx", "ts_all_cmt")
REFERENCE = ("data/raw/ts/tangshanzhihu_comment_table.xlsx", "tangshanzhihu_comment_table")
FIELDS = (
    "contentId",
    "comment_id",
    "comment_content",
    "created_time",
    "like_count",
    "comment_author_id",
    "comment_author_name",
    "comment_author_headline",
    "comment_author_gender",
    "comment_author_ip",
    "comment_author_hot",
    "child_content",
    "child_created_time",
    "child_like_count",
    "child_author_id",
    "child_author_name",
    "child_author_headline",
    "child_author_gender",
    "child_author_ip",
    "child_hot",
    "child_reply_to_author_name",
    "child_reply_to_author_id",
)
REPLY_FIELDS = ("child_content", "child_created_time", "child_author_id", "child_author_name")
REPLY_INDEX = tuple(FIELDS.index(name) for name in REPLY_FIELDS)
TIMES = ("created_time", "child_created_time")
Row = tuple[str | datetime | None, ...]


@dataclass
class Group:
    record_id: str
    primary: list[int] = field(default_factory=list)
    reference: list[int] = field(default_factory=list)


def read_rows(root: Path, source: tuple[str, str]) -> Iterator[tuple[int, Row]]:
    path, sheet = source
    with closing(load_workbook(root / path, read_only=True, data_only=False)) as book:
        if book.sheetnames != [sheet]:
            raise ValueError(f"Unexpected sheets: {path}")
        rows = book[sheet].iter_rows()
        if tuple(cell.value for cell in next(rows, ())) != FIELDS:
            raise ValueError(f"Expected the 22 Tangshan columns: {sheet}")
        for number, cells in enumerate(rows, 2):
            row = tuple(cell.value for cell in cells)
            if row == FIELDS or not all(row[:2]):
                raise ValueError(f"Invalid content or root ID: {sheet}!{number}")
            for name, cell in zip(FIELDS, cells, strict=True):
                if cell.value is None:
                    continue
                expected = datetime if name in TIMES else str
                if cell.data_type not in ("s", "d") or not isinstance(cell.value, expected):
                    raise ValueError(f"Unexpected value type: {sheet}!{number} {name}")
            yield number, row


def collect(root: Path) -> tuple[dict[Row, Group], Counter[str]]:
    """Only the primary sheet contributes occurrences. Keep all mirror coordinates."""
    groups: dict[Row, Group] = {}
    counts: Counter[str] = Counter()
    for source in (PRIMARY, REFERENCE):
        sheet = source[1]
        for number, row in read_rows(root, source):
            counts[sheet + "_rows"] += 1
            if not any(row[i] is not None and str(row[i]).strip() for i in REPLY_INDEX):
                if any(v is not None for v in row[11:]):
                    raise ValueError(f"Ambiguous reply fields: {sheet}!{number}")
                counts[sheet + "_root_only"] += 1
                continue
            counts[sheet + "_reply_rows"] += 1
            if source == PRIMARY:
                if row not in groups:
                    groups[row] = Group(f"ts:reply:{number}")
                groups[row].primary.append(number)
            else:
                group = groups.get(row)
                if group is None or len(group.reference) >= len(group.primary):
                    raise ValueError(f"Uncovered reply occurrence: {sheet}!{number}")
                group.reference.append(number)
    if not groups:
        raise ValueError("No primary replies")
    return groups, counts


def write_checked(path: Path, columns: dict[str, list[Any]]) -> None:
    table = pa.table(columns)
    with path.open("xb") as out:
        pq.write_table(table, out, compression="zstd")
    if not pq.read_table(path).equals(table):
        raise ValueError(f"Parquet round-trip mismatch: {path.name}")


def export(root: Path, output: Path) -> dict[str, Any]:
    groups, counts = collect(root)
    occurrences = [len(g.primary) for g in groups.values()]
    records: dict[str, list[Any]] = {
        "record_id": [g.record_id for g in groups.values()],
        "occurrence_count": occurrences,
        "duplicate_count": [n - 1 for n in occurrences],
    }
    for i, name in enumerate(FIELDS):
        records[name] = [row[i] for row in groups]
    write_checked(output / "replies.parquet", records)

    links: dict[str, list[Any]] = {
        "record_id": [],
        "source_file": [],
        "sheet": [],
        "excel_row": [],
        "counted": [],
    }
    for group in groups.values():
        for source, numbers in ((PRIMARY, group.primary), (REFERENCE, group.reference)):
            for number in numbers:
                links["record_id"].append(group.record_id)
                links["source_file"].append(source[0])
                links["sheet"].append(source[1])
                links["excel_row"].append(number)
                links["counted"].append(source == PRIMARY)
    write_checked(output / "reply_sources.parquet", links)
    return {
        "source_counts": dict(counts),
        "retained": len(groups),
        "extra_occurrences": sum(occurrences) - len(groups),
        "occurrence_histogram": dict(sorted(Counter(occurrences).items())),
        "source_links": len(links["record_id"]),
    }


def verify(root: Path, output: Path) -> int:
    """Reconstruct every reply from the two saved tables, independently of grouping."""
    records = pq.read_table(output / "replies.parquet")
    values: dict[str, Row] = {}
    expected: dict[str, int] = {}
    for batch in records.to_batches(max_chunksize=4096):
        for entry in batch.to_pylist():
            key = entry["record_id"]
            expected[key] = entry["occurrence_count"]
            if key in values or entry["duplicate_count"] != expected[key] - 1:
                raise ValueError("Invalid record ID or duplicate count")
            values[key] = tuple(entry[name] for name in FIELDS)
    if len(set(values.values())) != len(values):
        raise ValueError("Unmerged duplicate")
    links: dict[tuple[str, str, int], str] = {}
    for batch in pq.ParquetFile(output / "reply_sources.parquet").iter_batches():
        for link in batch.to_pylist():
            source = (link["source_file"], link["sheet"])
            coord = (*source, link["excel_row"])
            if coord in links or link["counted"] != (source == PRIMARY):
                raise ValueError("Duplicate or misclassified source coordinate")
            links[coord] = link["record_id"]
    total = len(links)
    counts: Counter[str] = Counter()
    for source in (PRIMARY, REFERENCE):
        for number, row in read_rows(root, source):
            if not any(v is not None for v in row[11:]):
                continue
            record_id = links.pop((*source, number), "")
            if values.get(record_id) != row:
                raise ValueError(f"Source mismatch: {source[1]}!{number}")
            if source == PRIMARY:
                if record_id not in counts and record_id != f"ts:reply:{number}":
                    raise ValueError("Record ID must identify the first primary occurrence")
                counts[record_id] += 1
    if links or dict(counts) != expected:
        raise ValueError("Unaccounted source links or occurrence counts")
    return total
