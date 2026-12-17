"""Apply one explicitly reviewed missing-author decision, keeping the base tree immutable."""

from collections import defaultdict
from pathlib import Path

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from opinion_morality.comment_trees import NODE_SCHEMA
from opinion_morality.ts_context import Row

FILES = ("reviewed_comments.parquet", "reviewed_nodes.parquet")
KEYS = ("root_record_id", "contentId", "comment_id")


def attach(turns: list[Row], root: str, reply_ids: list[str]) -> tuple[list[Row], list[Row]]:
    """Fill the approved gap only. A synthetic node never gets a record ID or text."""
    rows = {t["record_id"]: dict(t) for t in turns}
    selected = set(reply_ids)
    if (
        root not in rows
        or rows[root]["node_id"] != root
        or rows[root]["tree_depth"] != 0
        or len(rows) != len(turns)
        or not selected
        or len(selected) != len(reply_ids)
        or not selected <= rows.keys()
    ):
        raise ValueError("Invalid root or reviewed reply IDs")
    key = {k: rows[root][k] for k in KEYS}
    if key["root_record_id"] != root or any(any(row[k] != key[k] for k in KEYS) for row in turns):
        raise ValueError("Mixed discussions")
    x = rows[reply_ids[0]]["reply_to_author_id"]
    if not x or any(t["author_id"] == x for t in turns):
        raise ValueError("Target author must be absent from the entire discussion")
    supporters = [t["record_id"] for t in turns if t["record_id"] in selected]
    missing = f"missing:{root}:{min(selected)}"
    parents: dict[str, str | None] = {missing: root}
    authors: dict[str, str | None] = {missing: x}
    members: dict[str, list[str]] = defaultdict(list)
    groups: dict[tuple[str, str], str] = {}
    for rid, row in rows.items():
        nid = row["node_id"]
        if nid == missing or (rid == root) != (row["level"] == "root"):
            raise ValueError("Invalid record identity")
        if rid in selected:
            if (
                row["state"] != "no_match"
                or row["reply_to_author_id"] != x
                or row["parent_node_id"]
                or row["parent_member_ids"]
                or row["tree_depth"] is not None
            ):
                raise ValueError("Only reviewed unmatched replies to one absent author are allowed")
            row.update(parent_node_id=missing, tree_method="reviewed_missing_parent")
        else:
            refs = row["parent_member_ids"]
            if rid == root:
                if refs or row["parent_node_id"]:
                    raise ValueError("Unexpected root parent")
            elif not refs or any(
                i not in rows or rows[i]["node_id"] != row["parent_node_id"] for i in refs
            ):
                raise ValueError("Unreviewed gap or inconsistent member links")
        parent = row["parent_node_id"]
        author = row["author_id"]
        if parents.setdefault(nid, parent) != parent or authors.setdefault(nid, author) != author:
            raise ValueError("Inconsistent node")
        if author and parent and groups.setdefault((parent, author), nid) != nid:
            raise ValueError("This decision would require an additional node merge")
        members[nid].append(rid)
    children: dict[str, list[str]] = defaultdict(list)
    for nid, p in parents.items():
        if p is not None:
            children[p].append(nid)
    nodes: list[Row] = []
    stack: list[tuple[str, list[str]]] = [(root, [])]
    while stack:
        nid, ancestors = stack.pop()
        path = [*ancestors, nid]
        for rid in members[nid]:
            row = rows[rid]
            depth = row["tree_depth"]
            if depth is not None and depth != len(ancestors):
                raise ValueError("Previously known depth changed")
            row.update(
                base_tree_depth=depth,
                base_tree_status=row["tree_status"],
                tree_status="reviewed_with_missing",
                tree_depth=len(ancestors),
                depends_on_missing=missing in ancestors,
            )
        nodes.append(
            dict(
                **key,
                node_id=nid,
                parent_node_id=parents[nid],
                tree_depth=len(ancestors),
                author_id=authors[nid],
                member_ids=members[nid],
                path_node_ids=path,
                node_order=len(nodes) + 1,
                is_inferred_missing=nid == missing,
                supporting_record_ids=supporters if nid == missing else [],
            )
        )
        stack.extend((i, path) for i in reversed(children[nid]))
    if len(nodes) != len(parents) or sum(len(n["member_ids"]) for n in nodes) != len(rows):
        raise ValueError("Cycle or disconnected component")
    return list(rows.values()), nodes


def export(links: Path, comments: Path, root: str, reply_ids: list[str], folder: Path) -> Row:
    filt = [("root_record_id", "=", root)]
    base = pq.read_table(links, filters=filt)
    texts = pq.read_table(comments, filters=filt)
    data = {t["record_id"]: t for t in texts.to_pylist()}
    turns = base.to_pylist()
    if len(data) != len(texts) or set(data) != {r["record_id"] for r in turns}:
        raise ValueError("Missing or duplicate source records")
    for r in turns:
        original = data[r["record_id"]]
        if any(r[k] != original[k] for k in original.keys() & r.keys()):
            raise ValueError("Source and relationship records disagree")
        r.update(original)
    rows, nodes = attach(turns, root, reply_ids)
    schema = pa.schema(
        [
            *base.schema,
            *(f for f in texts.schema if f.name not in base.column_names),
            ("base_tree_depth", pa.int64()),
            ("base_tree_status", pa.string()),
            ("depends_on_missing", pa.bool_()),
        ]
    )
    node_schema = pa.schema(
        [
            *NODE_SCHEMA,
            ("is_inferred_missing", pa.bool_()),
            ("supporting_record_ids", pa.list_(pa.string())),
        ]
    )
    for name, items, fields in zip(FILES, (rows, nodes), (schema, node_schema), strict=True):
        table = pa.Table.from_pylist(items, schema=fields)
        path = folder / name
        with path.open("xb") as stream:
            pq.write_table(table, stream)
        if not pq.read_table(path).equals(table):
            raise ValueError("Reviewed tree readback mismatch")
    return dict(
        real_comments=len(rows),
        nodes=len(nodes),
        missing_nodes=1,
        recovered=sum(r["base_tree_depth"] is None for r in rows),
        max_depth=max(r["tree_depth"] for r in rows),
    )


def report(folder: Path) -> str:
    """Render local node paths using the original comment numbers, without publishing text."""
    comments = pq.read_table(folder / FILES[0]).to_pylist()
    nodes = pq.read_table(folder / FILES[1]).to_pylist()
    labels = {c["record_id"]: f"C{i}" for i, c in enumerate(comments, 1)}
    names = {
        n["node_id"]: "X"
        if n["is_inferred_missing"]
        else " + ".join(labels[i] for i in n["member_ids"])
        for n in nodes
    }
    lines = [
        "# 已审阅的缺失作者节点",
        "",
        f"根记录 `{comments[0]['root_record_id']}`。",
        f"共 {len(comments)} 条真实发言、{len(nodes)} 个结构节点。",
        "X 为推定一级节点。原文、发表时间和实际发言条数未知。仅真实发言进入评论表。",
        "",
        "| 节点 | 层级 | 根至当前节点 | 主表行号 |",
        "| --- | ---: | --- | --- |",
    ]
    coords = {c["record_id"]: str(c["excel_row"]) for c in comments}
    for n in nodes:
        path = " → ".join(names[i] for i in n["path_node_ids"])
        pos = "、".join(coords[i] for i in n["member_ids"]) or "无原文"
        lines.append(f"| {names[n['node_id']]} | {n['tree_depth']} | {path} | {pos} |")
    return "\n".join([*lines, ""])
