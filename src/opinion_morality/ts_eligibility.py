"""Separate node retention from eligibility for text processing in Tangshan."""

from collections import Counter
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from opinion_morality.ts_text_cleaning import PLACEHOLDER

FLAGS = ("embedding_eligible", "clustering_eligible", "target_model_eligible")
FIELDS = ["record_id", "level", "root_record_id", "is_placeholder", "placeholder_reason"]
FILES = ("eligibility.parquet", "eligible_ids.parquet")


def export(comments: Path, output: Path) -> dict[str, Any]:
    """Use the focal node's generation flag, never its text or its root's status."""
    raw = pq.read_table(comments, columns=[*FIELDS, "clean_text"])
    if not pa.types.is_boolean(raw["is_placeholder"].type) or raw["is_placeholder"].null_count:
        raise ValueError("Missing or non-boolean placeholder flag")
    nodes = raw.select(FIELDS)
    ids = nodes["record_id"].to_pylist()
    if not ids or len(set(ids)) != len(ids) or any(not isinstance(i, str) or not i for i in ids):
        raise ValueError("Missing or duplicate record ID")
    levels = nodes["level"].to_pylist()
    blocked = nodes["is_placeholder"].to_pylist()
    roots = {rid: flag for rid, lv, flag in zip(ids, levels, blocked, strict=True) if lv == "root"}
    counts: dict[str, Any] = {}
    included: Counter[str] = Counter()
    excluded: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    children = 0
    for batch in raw.to_batches(max_chunksize=4096):
        for row in batch.to_pylist():
            lv, root = row["level"], row["root_record_id"]
            flag, reason = row["is_placeholder"], row["placeholder_reason"]
            if (
                lv not in ("root", "reply")
                or root not in roots
                or (lv == "root" and root != row["record_id"])
            ):
                raise ValueError("Invalid root relationship")
            if flag:
                if row["clean_text"] != PLACEHOLDER or not reason:
                    raise ValueError("Inconsistent placeholder")
                excluded[lv] += 1
                reasons[reason] += 1
            else:
                if reason is not None or not row["clean_text"]:
                    raise ValueError("Inconsistent non-placeholder")
                included[lv] += 1
                if lv == "reply" and roots[root]:
                    children += 1
    allowed = pa.array([not flag for flag in blocked], type=pa.bool_())
    for name in FLAGS:
        nodes = nodes.append_column(name, allowed)
    selected = nodes.select(["record_id"]).filter(allowed)
    for name, table in zip(FILES, (nodes, selected), strict=True):
        path = output / name
        with path.open("xb") as stream:
            pq.write_table(table, stream)
        if not pq.read_table(path).equals(table):
            raise ValueError(f"Readback mismatch: {name}")
    for level in ("root", "reply"):
        counts[level] = {
            "retained": included[level] + excluded[level],
            "eligible": included[level],
            "excluded": excluded[level],
        }
    counts["all"] = {
        "retained": len(nodes),
        "eligible": len(selected),
        "excluded": excluded.total(),
    }
    counts["excluded_reasons"] = dict(reasons)
    counts["eligible_replies_under_placeholder_roots"] = children
    return counts
