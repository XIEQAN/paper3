"""Tangshan missing-author placeholders. Only real records carry text or time."""

# ruff: noqa: RUF001 -- Chinese punctuation in the local review report.

from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from opinion_morality.comment_trees import NODE_SCHEMA
from opinion_morality.reviewed_tree import KEYS
from opinion_morality.ts_context import Row

FILES = ("tree_index.parquet", "comments.parquet", "nodes.parquet")
LABEL = "【缺失评论】"


def _original_nodes(rows: dict[str, Row], root: str) -> dict[str, Row]:
    first = rows[root]
    key = {k: first[k] for k in KEYS}
    nodes: dict[str, Row] = {}
    for rid, row in rows.items():
        nid = row["node_id"]
        parent = row["parent_node_id"]
        refs = row["parent_member_ids"]
        if (
            any(row[k] != key[k] for k in KEYS)
            or (rid == root) != (row["level"] == "root")
            or (rid == root) != (row["tree_depth"] == 0)
            or row["tree_status"] != first["tree_status"]
            or not nid
            or bool(refs) != bool(parent)
            or bool(parent) != bool(row["tree_method"])
        ):
            raise ValueError("Inconsistent discussion or parent evidence")
        if not parent:
            if nid != rid or (
                rid != root and (row["tree_depth"] is not None or not row["reply_to_author_id"])
            ):
                raise ValueError("Invalid unlinked record")
        elif rid == root or any(i not in rows or rows[i]["node_id"] != parent for i in refs):
            raise ValueError("Invalid parent members")
        if nid not in nodes:
            nodes[nid] = dict(
                **key,
                node_id=nid,
                parent_node_id=parent,
                author_id=row["author_id"],
                member_ids=[],
                is_inferred_missing=False,
                supporting_record_ids=[],
                display_label=None,
            )
        node = nodes[nid]
        if (node["parent_node_id"], node["author_id"]) != (parent, row["author_id"]):
            raise ValueError("Inconsistent member group")
        node["member_ids"].append(rid)
    return nodes


def _paths(nodes: dict[str, Row], root: str) -> None:
    """Keep local parent links even when a component cannot reach the root."""
    children: dict[str, list[str]] = defaultdict(list)
    heads = []
    for nid, n in nodes.items():
        parent = n["parent_node_id"]
        if parent is None:
            if nid != root:
                heads.append(nid)
        else:
            children[parent].append(nid)
    # The reviewed tree displays inferred children first, without assigning a time.
    children[root].sort(key=lambda child: not nodes[child]["is_inferred_missing"])
    visited = 0
    for head in [root, *heads]:
        connected = head == root
        stack: list[tuple[str, list[str]]] = [(head, [])]
        while stack:
            nid, ancestors = stack.pop()
            visited += 1
            path = [*ancestors, nid] if connected else []
            nodes[nid].update(
                node_order=visited if connected else None,
                tree_depth=len(ancestors) if connected else None,
                path_node_ids=path or None,
            )
            stack.extend((child, path) for child in reversed(children[nid]))
    if visited != len(nodes):
        raise ValueError("Cycle or unknown parent")


def resolve(turns: list[Row], *, reviewed: bool = False) -> tuple[list[Row], list[Row]]:
    """Fill only fully absent author groups. Other relations stay frozen."""
    root = turns[0]["root_record_id"]
    rows = {r["record_id"]: dict(r) for r in turns}
    if len(rows) != len(turns) or root not in rows:
        raise ValueError("Missing root or repeated ID")
    nodes = _original_nodes(rows, root)
    _paths(nodes, root)
    authors = {r["author_id"] for r in turns}
    complete_ids = all(x and x.strip() for x in authors)
    groups: dict[str, list[str]] = defaultdict(list)
    for rid, r in rows.items():
        if nodes[r["node_id"]]["tree_depth"] != r["tree_depth"]:
            raise ValueError("Base depth disagrees with path")
        r.update(
            base_tree_depth=r["tree_depth"],
            base_tree_status=r["tree_status"],
            base_parent_node_id=r["parent_node_id"],
            base_tree_method=r["tree_method"],
            missing_action=None,
            merge_review=False,
        )
        if r["state"] != "no_match" or r["parent_node_id"] or rid == root:
            continue
        target = r["reply_to_author_id"]
        if not target.strip():
            raise ValueError("Empty unmatched target")
        if target in authors:
            r["missing_action"] = "author_present"
        elif not complete_ids:
            r["missing_action"] = "incomplete_authors"
        else:
            groups[target].append(rid)

    for target, support in groups.items():
        missing = f"missing:{root}:{min(support)}"
        if missing in nodes:
            raise ValueError("Placeholder ID collision")
        nodes[missing] = dict(
            **{k: rows[root][k] for k in KEYS},
            node_id=missing,
            parent_node_id=root,
            author_id=target,
            member_ids=[],
            is_inferred_missing=True,
            supporting_record_ids=support,
            display_label=LABEL,
        )
        writers = Counter(rows[r]["author_id"] for r in support)
        for rid in support:
            r = rows[rid]
            nodes[r["node_id"]]["parent_node_id"] = missing
            r.update(
                parent_node_id=missing,
                missing_action="reviewed" if reviewed else "attached",
                tree_method="reviewed_missing_parent" if reviewed else "inferred_missing_parent",
                merge_review=writers[r["author_id"]] > 1,
            )
    _paths(nodes, root)
    status = rows[root]["tree_status"]
    if groups:
        partial = any(n["tree_depth"] is None for n in nodes.values())
        status = "partial_with_missing" if partial else "linked_with_missing"
        if reviewed:
            if partial or len(groups) != 1:
                raise ValueError("Prior review scope changed")
            status = "reviewed_with_missing"
    for r in rows.values():
        n = nodes[r["node_id"]]
        depends = any(nodes[i]["is_inferred_missing"] for i in (n["path_node_ids"] or []))
        if depends != (r["base_tree_depth"] is None and n["tree_depth"] is not None):
            raise ValueError("Unexpected path change")
        r.update(tree_depth=n["tree_depth"], tree_status=status, depends_on_missing=depends)
    return list(rows.values()), sorted(
        nodes.values(), key=lambda n: n["node_order"] or len(nodes) + 1
    )


def _review_check(items: list[Row], previous: pa.Table) -> None:
    if not pa.Table.from_pylist(items, schema=previous.schema).equals(previous):
        raise ValueError("Previously reviewed tree changed")


def _entry(base: Row, rows: list[Row], nodes: list[Row]) -> Row:
    if (
        base["replies"] + 1 != len(rows)
        or base["nodes"] != sum(not n["is_inferred_missing"] for n in nodes)
        or base["unplaced"] != sum(r["base_tree_depth"] is None for r in rows)
        or base["tree_status"] != rows[0]["base_tree_status"]
        or any(rows[0][k] != base[k] for k in KEYS)
    ):
        raise ValueError("Tree index and records differ")
    unplaced = sum(r["tree_depth"] is None for r in rows)
    direct = sum(r["missing_action"] in ("attached", "reviewed") for r in rows)
    gained = base["unplaced"] - unplaced
    if gained != sum(r["depends_on_missing"] for r in rows) or gained < direct:
        raise ValueError("Incorrect recovery counts")
    return {
        **base,
        "base_tree_status": base["tree_status"],
        "base_nodes": base["nodes"],
        "base_unplaced": base["unplaced"],
        "tree_status": rows[0]["tree_status"],
        "nodes": len(nodes),
        "unplaced": unplaced,
        "max_known_depth": max(r["tree_depth"] or 0 for r in rows),
        "inferred_nodes": len(nodes) - base["nodes"],
        "direct": direct,
        "downstream": gained - direct,
        "merge_review": sum(r["merge_review"] for r in rows),
        "deferred": sum(r["missing_action"] == "incomplete_authors" for r in rows),
    }


def _counts(index: list[Row], prior: str) -> Row:
    rest = [entry for entry in index if entry["root_record_id"] != prior]
    changed = [i for i in rest if i["inferred_nodes"]]
    return dict(
        trees=len(index),
        real_comments=sum(i["replies"] + 1 for i in index),
        nodes=sum(i["nodes"] for i in index),
        total_inferred=sum(i["inferred_nodes"] for i in index),
        base_unplaced=sum(i["base_unplaced"] for i in index),
        reviewed_root=prior,
        new_trees=len(changed),
        new_inferred=sum(i["inferred_nodes"] for i in changed),
        direct=sum(i["direct"] for i in changed),
        downstream=sum(i["downstream"] for i in changed),
        new_linked=sum(not i["unplaced"] for i in changed),
        new_partial=sum(bool(i["unplaced"]) for i in changed),
        remaining_trees=sum(bool(i["unplaced"]) for i in index),
        unplaced=sum(i["unplaced"] for i in index),
        merge_review=sum(i["merge_review"] for i in rest),
        merge_review_trees=sum(bool(i["merge_review"]) for i in rest),
        deferred=sum(i["deferred"] for i in rest),
        deferred_trees=sum(bool(i["deferred"]) for i in rest),
    )


def export(links: Path, comments: Path, prior_folder: Path, prior: str, folder: Path) -> Row:
    """Build a replacement for the originally incomplete roots, including the reviewed one."""
    original = pq.read_table(links.with_name("tree_index.parquet"), filters=[("unplaced", ">", 0)])
    roots = original["root_record_id"].to_pylist()
    if len(roots) != len(set(roots)) or prior not in roots:
        raise ValueError("Missing reviewed root or duplicate tree")
    filt = [("root_record_id", "in", roots)]
    base = pq.read_table(links, filters=filt)
    texts = pq.read_table(comments, filters=filt)
    by_id = {r["record_id"]: r for r in texts.to_pylist()}
    if len(by_id) != len(texts) or len(texts) != len(base):
        raise ValueError("Source cardinality mismatch")
    groups: dict[str, list[Row]] = defaultdict(list)
    for r in base.to_pylist():
        src = by_id.pop(r["record_id"], None)
        if src is None or any(r[k] != src[k] for k in src.keys() & r.keys()):
            raise ValueError("Missing, duplicate or conflicting source")
        r.update(src)
        groups[r["root_record_id"]].append(r)
    index: list[Row] = []
    turns: list[Row] = []
    all_nodes: list[Row] = []
    for entry in original.to_pylist():
        root = entry["root_record_id"]
        if not groups[root]:
            raise ValueError("Empty discussion")
        rows, nodes = resolve(groups[root], reviewed=root == prior)
        if root == prior:
            _review_check(rows, pq.read_table(prior_folder / "reviewed_comments.parquet"))
            _review_check(nodes, pq.read_table(prior_folder / "reviewed_nodes.parquet"))
        index.append(_entry(entry, rows, nodes))
        turns.extend(rows)
        all_nodes.extend(nodes)
    if len({n["node_id"] for n in all_nodes}) != len(all_nodes) or len(turns) != len(base):
        raise ValueError("Node collision or missing records")
    fields = pa.schema(
        [
            *base.schema,
            *(f for f in texts.schema if f.name not in base.column_names),
            ("base_tree_depth", pa.int64()),
            ("base_tree_status", pa.string()),
            ("base_parent_node_id", pa.string()),
            ("base_tree_method", pa.string()),
            ("missing_action", pa.string()),
            ("depends_on_missing", pa.bool_()),
            ("merge_review", pa.bool_()),
        ]
    )
    node_fields = pa.schema(
        [
            *NODE_SCHEMA,
            ("is_inferred_missing", pa.bool_()),
            ("supporting_record_ids", pa.list_(pa.string())),
            ("display_label", pa.string()),
        ]
    )
    for name, items, schema in zip(
        FILES, (index, turns, all_nodes), (None, fields, node_fields), strict=True
    ):
        table = pa.Table.from_pylist(items, schema=schema)
        path = folder / name
        with path.open("xb") as stream:
            pq.write_table(table, stream)
        if not pq.read_table(path).equals(table):
            raise ValueError(f"Readback mismatch for {name}")
    return _counts(index, prior)


def report(folder: Path, stats: Row, example: str) -> str:
    """Use persisted rows, with author labels scoped to the chosen discussion."""
    filt = [("root_record_id", "=", example)]
    rows = pq.read_table(folder / FILES[1], filters=filt).to_pylist()
    nodes = pq.read_table(folder / FILES[2], filters=filt).to_pylist()
    if not any(n["is_inferred_missing"] for n in nodes):
        raise ValueError("Example must include a missing author")
    lines = [
        "# 唐山打人事件 · 缺失作者占位",
        "",
        f"基础批次未完整的 {stats['trees']:,} 棵树共 {stats['real_comments']:,} 条真实发言。"
        f"已审树 `{stats['reviewed_root']}` 保留一次。新处理 {stats['new_trees']} 棵，"
        f"新增 {stats['new_inferred']} 个结构占位，{stats['direct']:,} 条回复接到占位，"
        f"另有 {stats['downstream']} 条沿已有关系定层。",
        "",
        f"新增 {stats['new_linked']} 棵可按假设全部回根，"
        f"{stats['new_partial']} 棵处理后仍有其他断点。"
        f"全批还有 {stats['remaining_trees']} 棵、{stats['unplaced']:,} 条回复未定层。",
        "",
        f"## 实例 `{example}`",
        "",
        "根在库内为 0 层。缺失节点暂列在根下，位置为推定。"
        "同一代号仅代表同一作者 ID，无法确定发过几条评论。"
        "占位无时间、正文和真实发言成员。下列路径只用于结构展示。",
        "",
        "| 发言 | 时间 | 作者 | 被回复作者 | 原深度 | 当前路径 | 主表行 |",
        "| --- | --- | --- | --- | --- | --- | ---: |",
    ]
    names = {r["record_id"]: f"C{i}" for i, r in enumerate(rows, 1)}
    authors = {x: f"A{i}" for i, x in enumerate(dict.fromkeys(r["author_id"] for r in rows), 1)}
    labels = {}
    paths = {}
    gaps: list[str] = []
    for n in nodes:
        if n["is_inferred_missing"]:
            code = f"X{len(gaps) + 1}"
            authors[n["author_id"]] = code
            label = code + LABEL
            gaps.append(
                label + " 由 " + "、".join(names[k] for k in n["supporting_record_ids"]) + " 支持。"
            )
        else:
            label = " + ".join(names[k] for k in n["member_ids"])
        labels[n["node_id"]] = label
        paths[n["node_id"]] = n["path_node_ids"]
    for row in rows:
        path = paths[row["node_id"]]
        chain = " → ".join(labels[k] for k in path) if path else "尚未回根"
        depth = row["base_tree_depth"]
        target = row["reply_to_author_id"]
        to = (
            authors.get(target, "未定") if target else ("—" if row["level"] == "root" else "直回根")
        )
        lines.append(
            f"| {names[row['record_id']]} | {row['created_time']} | "
            f"{authors[row['author_id']]} | {to} | {depth if depth is not None else '未定'} | "
            f"{chain} | {row['excel_row']} |"
        )
    lines.extend(["", *gaps, "", "### 已收录原文（仅供本地复核）", ""])
    for row in rows:
        text = row["raw_text"] or ""
        lines.extend(
            [f"**{names[row['record_id']]}**", "", *["    " + s for s in text.splitlines()], ""]
        )
    return "\n".join(lines)
