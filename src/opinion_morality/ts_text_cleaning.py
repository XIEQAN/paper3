"""Clean only the focal text and preserve evidence offsets into the original export."""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
from openpyxl import load_workbook  # type: ignore[import-untyped]

from opinion_morality.ts_text_profile import FIELDS, PATTERNS

POSTS = Path("data/raw/ts/tangshan_zhuihu_question_table.xlsx")
PLACEHOLDER = "无意义文本"
SPECIAL = {"[图片]": "image_only", "该评论已被删除": "deleted"}
VERSION = "ts_clean_v1"
# A separated prefix and one internal double space are typical of this export.
# Extra spaces or a new prefix start a different token. Never join all words first.
SCHEME = r"(?:https?|ftp|baiduhaokan)://"
WWW = r"(?<![a-z0-9@._-])www\."
DOMAIN = (
    r"(?<![a-z0-9@._-])(?:[a-z0-9-]+\.)+"
    r"(?:com|cn|net|org|gov|edu|tv|cc|io|me|co|uk|ly|info|xyz|app|tech|hk|tw)"
    r"(?![a-z0-9_-])"
)
PART = r"[a-z0-9._~:/?#$&*+,;=%!-]+"
URL = re.compile(
    rf"#baiduhaokan://{PART}#"
    rf"|(?:{SCHEME}(?:www\.)?|{WWW}) +{PART}(?:  (?!{SCHEME}|www\.){PART})?"
    rf"|(?:{SCHEME}|{WWW}){PART}"
    rf"|{DOMAIN}(?::[0-9]+)?(?:[/?#](?:{PART})?)?",
    re.I | re.ASCII,
)
PROTECTED = frozenset("\"'“”‘’「」『』《》〈〉«»‹›〝〞＂＇@＠[]‼⁉〰")  # noqa: RUF001
REASONS = ("url", "entity", "space", "punctuation", "image_only", "deleted", "blank")


def urls(text: str) -> Iterator[tuple[int, int]]:
    """Return raw half-open ranges, keeping adjacent prose and bracketed reactions."""
    if "." not in text and "://" not in text:
        return
    for match in URL.finditer(text):
        token = match[0]
        if token.endswith("?") and "?" in token[:-1] and "%" in token:
            yield match.span()
            continue
        if re.search(r"&(?:[a-zA-Z]+|#[0-9]+);$", token):
            token = token.rstrip(".,:!?")
        else:
            token = token.rstrip(".,:;!?")
        yield match.start(), match.start() + len(token)


def clean(text: str) -> tuple[str, list[int], list[tuple[int, int, str]]]:
    """Keep clean-to-original code point indices and the reason for each removed run."""
    if text in SPECIAL:
        return PLACEHOLDER, [], [(0, len(text), SPECIAL[text])]
    changes: list[tuple[int, int, str]] = []
    kept: list[int] = []
    spans = iter(urls(text))
    link = next(spans, None)
    i = 0
    while i < len(text):
        ch = text[i]
        if link and i == link[0]:
            changes.append((*link, "url"))
            i = link[1]
            link = next(spans, None)
            continue
        if ch == "&" and (entity := PATTERNS["entity"].match(text, i)):
            changes.append((i, entity.end(), "entity"))
            i = entity.end()
            continue
        if ch == " ":
            reason = "space"
        elif (
            kept
            and text[kept[-1]] == ch
            and ch not in PROTECTED
            and unicodedata.category(ch).startswith("P")
            and not text.startswith(("\ufe0f", "\u20e3"), i + 1)
        ):
            reason = "punctuation"
        else:
            kept.append(i)
            i += 1
            continue
        if changes and changes[-1][1:] == (i, reason):
            changes[-1] = (changes[-1][0], i + 1, reason)
        else:
            changes.append((i, i + 1, reason))
        i += 1
    output = "".join(text[j] for j in kept)
    if output and output.isspace():
        changes.extend((j, j + 1, "blank") for j in kept)
        changes.sort()
        kept.clear()
    return output if kept else PLACEHOLDER, kept, changes


def post_types(path: Path) -> dict[str, str]:
    result = {}
    with closing(load_workbook(path, read_only=True, data_only=False)) as book:
        rows = book.active.iter_rows(max_col=4, values_only=True)
        if next(rows) != ("title", "id", "answerId", "type"):
            raise ValueError("Unexpected post columns")
        for _, item, answer, kind in rows:
            key = answer if kind == "answer" else item
            if (
                not isinstance(key, str)
                or not key
                or key in result
                or kind not in ("answer", "article", "zvideo")
            ):
                raise ValueError("Invalid or duplicate post")
            result[key] = kind
    return result


def _schema(names: str, **extra: Any) -> Any:
    return pa.schema({**dict.fromkeys(names.split(), pa.string()), **extra})


COMMENTS = _schema(
    "record_id level contentId comment_id content_type root_record_id author_id "
    "reply_to_author_id raw_text clean_text placeholder_reason",
    is_placeholder=pa.bool_(),
    raw_offsets=pa.list_(pa.int32()),
)
EDITS = _schema("record_id reason", raw_start=pa.int32(), raw_end=pa.int32())


def _record(
    row: dict[str, Any], level: str, kind: str, root_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    rid = row["record_id"]
    original = row[FIELDS[level]]
    cleaned, offsets, changes = clean(original)
    placeholder = not offsets
    reason = None
    if placeholder:
        reason = SPECIAL.get(
            original, "url_only" if any(c[2] == "url" for c in changes) else "empty"
        )
    comment = {
        "record_id": rid,
        "level": level,
        "contentId": row["contentId"],
        "comment_id": row["comment_id"],
        "content_type": kind,
        "root_record_id": root_id,
        "author_id": row["comment_author_id" if level == "root" else "child_author_id"],
        "reply_to_author_id": row.get("child_reply_to_author_id"),
        "raw_text": original,
        "clean_text": cleaned,
        "is_placeholder": placeholder,
        "placeholder_reason": reason,
        "raw_offsets": offsets,
    }
    edits = [
        {"record_id": rid, "reason": why, "raw_start": a, "raw_end": b} for a, b, why in changes
    ]
    return comment, edits


def export(inputs: dict[str, Path], posts: Path, features: Path, output: Path) -> dict[str, Any]:
    """Write a full node table and a reversible removal ledger. Validate each level."""
    types = post_types(posts)
    root_map: dict[tuple[str, str], str] = {}
    blank_roots = set()
    touched: set[str] = set()
    profile = pq.read_table(features, columns=["record_id", "level", "raw_len", "url", "shape"])
    attrs = {x["record_id"]: x for x in profile.to_pylist()}
    if len(attrs) != len(profile):
        raise ValueError("Duplicate profile IDs")
    links = pq.read_table(inputs["root"].with_name("reply_roots.parquet"))
    lookup = {x["reply_record_id"]: x["root_record_id"] for x in links.to_pylist()}
    if len(lookup) != len(links):
        raise ValueError("Duplicate reply links")
    stats: dict[str, Any] = {}
    tables = []
    changes = []
    for level, field in FIELDS.items():
        counts: Counter[str] = Counter()
        names = ["record_id", "contentId", "comment_id", field]
        names.extend(
            ["comment_author_id"]
            if level == "root"
            else ["child_author_id", "child_reply_to_author_id"]
        )
        for batch in pq.ParquetFile(inputs[level]).iter_batches(columns=names, batch_size=4096):
            nodes = []
            edits = []
            for row in batch.to_pylist():
                rid = row["record_id"]
                key = (row["contentId"], row["comment_id"])
                original = row[field]
                feat = attrs.pop(rid)
                if (
                    feat["level"] != level
                    or not isinstance(original, str)
                    or len(original) != feat["raw_len"]
                ):
                    raise ValueError("Focal record or text mismatch")
                if level == "root":
                    if key in root_map:
                        raise ValueError("Duplicate root key")
                    root_map[key] = rid
                elif lookup.pop(rid) != root_map[key]:
                    raise ValueError("Root link mismatch")
                root_id = root_map[key]
                node, spans = _record(row, level, types[key[0]], root_id)
                nodes.append(node)
                edits.extend(spans)
                counts["records"] += 1
                counts[node["content_type"]] += 1
                if node["is_placeholder"]:
                    counts["placeholders"] += 1
                    counts[node["placeholder_reason"]] += 1
                    if level == "root":
                        blank_roots.add(rid)
                if level == "reply" and root_id in blank_roots:
                    touched.add(root_id)
                    counts["replies_under_placeholder_roots"] += 1
                if node["clean_text"] != original:
                    counts["changed"] += 1
                counts.update({s["reason"] + "_records" for s in spans})
                counts["urls"] += sum(s["reason"] == "url" for s in spans)
                if feat["url"] and not any(s["reason"] == "url" for s in spans):
                    raise ValueError("Missed a profiled URL")
                if PATTERNS["entity"].search(original):
                    counts["with_original_entity"] += 1
            tables.append(pa.Table.from_pylist(nodes, schema=COMMENTS))
            changes.append(pa.Table.from_pylist(edits, schema=EDITS))
        stats[level] = dict(counts)
    if attrs or lookup:
        raise ValueError("Unmatched profile or reply records")
    stats["placeholder_roots_with_replies"] = len(touched)
    stats["excluded"] = 0
    for name, blocks in (("comments", tables), ("text_edits", changes)):
        table = pa.concat_tables(blocks)
        path = output / f"{name}.parquet"
        with path.open("xb") as f:
            pq.write_table(table, f)
        if not pq.read_table(path).equals(table):
            raise ValueError(f"Readback mismatch: {name}")
    return stats


def verify(output: Path) -> int:
    """Reconstruct all retained positions from disjoint source ranges on disk."""
    ledger: dict[str, list[dict[str, Any]]] = {}
    for item in pq.read_table(output / "text_edits.parquet").to_pylist():
        ledger.setdefault(item["record_id"], []).append(item)
    ids: set[str] = set()
    for block in pq.ParquetFile(output / "comments.parquet").iter_batches(batch_size=4096):
        for row in block.to_pylist():
            rid = row["record_id"]
            old = row["raw_text"]
            new = row["clean_text"]
            if rid in ids or not new or " " in new or PATTERNS["entity"].search(new):
                raise ValueError("Invalid output ID or text")
            ids.add(rid)
            if re.search(r"://|www\.", new, re.I):
                raise ValueError("Unresolved URL prefix")
            cursor = 0
            indices: list[int] = []
            for edit in ledger.pop(rid, []):
                a, b = edit["raw_start"], edit["raw_end"]
                if not cursor <= a < b <= len(old) or edit["reason"] not in REASONS:
                    raise ValueError("Invalid edit")
                indices.extend(range(cursor, a))
                cursor = b
            indices.extend(range(cursor, len(old)))
            restored = "".join(old[i] for i in indices) if indices else PLACEHOLDER
            if (
                indices != row["raw_offsets"]
                or new != restored
                or row["is_placeholder"] != (not indices)
                or bool(row["placeholder_reason"]) != row["is_placeholder"]
            ):
                raise ValueError("Offset or placeholder mismatch")
    if ledger:
        raise ValueError("Orphan edits")
    return len(ids)
