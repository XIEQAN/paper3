"""Consolidate Tangshan root comments without treating replies as root attributes."""

from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from .ts_replies import FIELDS, PRIMARY, REFERENCE, read_rows

ROOT_FIELDS = FIELDS[: FIELDS.index("child_content")]
KEY = ROOT_FIELDS[:2]
SOURCE_FIELDS = ("record_id", "source_file", "sheet", "excel_row")
DIFF_FIELDS = (*SOURCE_FIELDS, "field", "representative_value", "source_value")
Record = dict[str, Any]


def save(path: Path, entries: list[Record], columns: tuple[str, ...]) -> None:
    # Keep column names and types even when there are no differing fields.
    types = {
        "created_time": pa.timestamp("us"),
        "representative_row": pa.int64(),
        "primary_count": pa.int64(),
        "reference_count": pa.int64(),
        "reply_record_count": pa.int64(),
        "excel_row": pa.int64(),
        "is_representative": pa.bool_(),
        "difference_count": pa.int64(),
    }
    schema = pa.schema([(name, types.get(name, pa.string())) for name in columns])
    table = pa.Table.from_pylist(entries, schema=schema)
    with path.open("xb") as stream:
        pq.write_table(table, stream, compression="zstd")
    if not pq.read_table(path).equals(table):
        raise ValueError(f"Parquet round-trip mismatch: {path.name}")


def entries(path: Path, columns: tuple[str, ...] | None = None) -> Iterator[Record]:
    with pq.ParquetFile(path) as table:
        for batch in table.iter_batches(batch_size=8192, columns=columns):
            yield from batch.to_pylist()


def as_text(value: str | datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def export(root: Path, output: Path, replies: Path) -> Record:
    roots: dict[tuple[Any, ...], Record] = {}
    sources: list[Record] = []
    differences: list[Record] = []
    for source in (PRIMARY, REFERENCE):
        for number, row in read_rows(root, source):
            key = row[:2]
            first = key not in roots
            if first:
                if source != PRIMARY:
                    raise ValueError(f"Root absent from primary sheet: {source[1]}!{number}")
                roots[key] = {
                    **dict(zip(ROOT_FIELDS, row[: len(ROOT_FIELDS)], strict=True)),
                    "record_id": f"ts:root:{number}",
                    "representative_row": number,
                    "primary_count": 0,
                    "reference_count": 0,
                    "reply_record_count": 0,
                    "difference_count": 0,
                }
            record = roots[key]
            record["primary_count" if source == PRIMARY else "reference_count"] += 1
            coord = dict(zip(SOURCE_FIELDS, (record["record_id"], *source, number), strict=True))
            changes = 0
            for i, name in enumerate(ROOT_FIELDS[2:], 2):
                if record[name] != row[i]:
                    changes += 1
                    differences.append(
                        {
                            **coord,
                            "field": name,
                            "representative_value": as_text(record[name]),
                            "source_value": as_text(row[i]),
                        }
                    )
            record["difference_count"] += changes
            sources.append({**coord, "is_representative": first, "difference_count": changes})
    if not roots:
        raise ValueError("Empty root input")

    links = []
    seen: set[str] = set()
    for reply in entries(replies, ("record_id", *KEY)):
        reply_id = reply["record_id"]
        key = (reply["contentId"], reply["comment_id"])
        if key not in roots or not reply_id or reply_id in seen:
            raise ValueError("Unmatched or duplicate reply record")
        seen.add(reply_id)
        record = roots[key]
        record["reply_record_count"] += 1
        links.append(
            {
                "reply_record_id": reply_id,
                "root_record_id": record["record_id"],
                **{name: reply[name] for name in KEY},
            }
        )

    save(
        output / "roots.parquet",
        list(roots.values()),
        (
            "record_id",
            *ROOT_FIELDS,
            "representative_row",
            "primary_count",
            "reference_count",
            "reply_record_count",
            "difference_count",
        ),
    )
    save(
        output / "root_sources.parquet",
        sources,
        (*SOURCE_FIELDS, "is_representative", "difference_count"),
    )
    save(output / "root_differences.parquet", differences, DIFF_FIELDS)
    save(output / "reply_roots.parquet", links, ("reply_record_id", "root_record_id", *KEY))
    return {
        "roots": len(roots),
        "source_rows": len(sources),
        "primary_rows": sum(r["primary_count"] for r in roots.values()),
        "reference_rows": sum(r["reference_count"] for r in roots.values()),
        "repeated_in_primary": sum(r["primary_count"] > 1 for r in roots.values()),
        "roots_with_differences": sum(r["difference_count"] > 0 for r in roots.values()),
        "differences_by_field": dict(Counter(d["field"] for d in differences)),
        "differing_source_rows": sum(s["difference_count"] > 0 for s in sources),
        "reply_links": len(links),
        "roots_with_replies": sum(r["reply_record_count"] > 0 for r in roots.values()),
        "roots_without_replies": sum(r["reply_record_count"] == 0 for r in roots.values()),
    }


def verify(root: Path, output: Path, replies: Path) -> int:
    """Replay every coordinate in workbook order and match each retained reply by both IDs."""
    roots: dict[str, Record] = {}
    keys = set()
    for r in entries(output / "roots.parquet"):
        key = (r["contentId"], r["comment_id"])
        if key in keys or r["record_id"] in roots:
            raise ValueError("Duplicate root key or record ID")
        keys.add(key)
        roots[r["record_id"]] = r

    sources = entries(output / "root_sources.parquet")
    changes = entries(output / "root_differences.parquet")
    counts: Counter[tuple[str, str]] = Counter()
    for source, column in ((PRIMARY, "primary_count"), (REFERENCE, "reference_count")):
        for number, raw in read_rows(root, source):
            link = next(sources, {})
            rid = link.get("record_id", "")
            record = roots.get(rid)
            if not record or tuple(link[k] for k in SOURCE_FIELDS[1:]) != (*source, number):
                raise ValueError(f"Missing or inconsistent source: {source[1]}!{number}")
            first = source == PRIMARY and counts[rid, column] == 0
            if first != link["is_representative"] or (
                first and (rid != f"ts:root:{number}" or record["representative_row"] != number)
            ):
                raise ValueError("Incorrect representative")
            n = link["difference_count"]
            restored = {field: as_text(record[field]) for field in ROOT_FIELDS}
            for _ in range(n):
                diff = next(changes, {})
                name = diff.get("field")
                if (
                    name not in ROOT_FIELDS[2:]
                    or any(diff[k] != link[k] for k in SOURCE_FIELDS)
                    or diff["representative_value"] != restored[name]
                    or diff["source_value"] == restored[name]
                ):
                    raise ValueError("Invalid root difference")
                restored[name] = diff["source_value"]
            if (first and n) or tuple(restored.values()) != tuple(
                map(as_text, raw[: len(ROOT_FIELDS)])
            ):
                raise ValueError(f"Root value mismatch: {source[1]}!{number}")
            counts[rid, column] += 1
            counts[rid, "difference_count"] += n
    if next(sources, None) or next(changes, None):
        raise ValueError("Unconsumed root sources or differences")

    reply_rows = entries(replies, ("record_id", *KEY))
    for reply, link in zip(reply_rows, entries(output / "reply_roots.parquet"), strict=True):
        rid = link["root_record_id"]
        if (
            reply["record_id"] != link["reply_record_id"]
            or rid not in roots
            or any(not (reply[name] == link[name] == roots[rid][name]) for name in KEY)
        ):
            raise ValueError("Incorrect reply-to-root link")
        counts[rid, "reply_record_count"] += 1
    for rid, record in roots.items():
        fields = ("primary_count", "reference_count", "difference_count", "reply_record_count")
        if not record["primary_count"] or any(counts[rid, f] != record[f] for f in fields):
            raise ValueError("Root counts do not reconcile")
    return sum(r["primary_count"] + r["reference_count"] for r in roots.values())
