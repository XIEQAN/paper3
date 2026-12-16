"""Build complete discussions, retaining the disposition of every input record."""

# ruff: noqa: RUF001 -- Chinese punctuation in the report.

from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.compute as pc  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from opinion_morality.ts_context import Row, load_nodes, resolve_thread
from opinion_morality.ts_replies import PRIMARY

FILES = (
    "tree_index.parquet",
    "all_links.parquet",
    "complete_nodes.parquet",
    "complete_comments.parquet",
)
BASE = [
    "record_id",
    "root_record_id",
    "level",
    "contentId",
    "content_type",
    "comment_id",
    "is_placeholder",
    "state",
    "earlier_ids",
    "same_time",
    "unknown_time",
    "later",
    "node_id",
    "parent_node_id",
    "tree_depth",
    "parent_member_ids",
    "tree_method",
    "parent_has_placeholder",
]
EXTRA = [
    ("link_round", pa.int64()),
    ("depth_round", pa.int64()),
    ("tree_status", pa.string()),
    ("created_time", pa.timestamp("us")),
    ("source_file", pa.string()),
    ("sheet", pa.string()),
    ("excel_row", pa.int64()),
]
NODE_SCHEMA = pa.schema(
    [
        ("root_record_id", pa.string()),
        ("contentId", pa.string()),
        ("comment_id", pa.string()),
        ("node_id", pa.string()),
        ("parent_node_id", pa.string()),
        ("tree_depth", pa.int64()),
        ("author_id", pa.string()),
        ("member_ids", pa.list_(pa.string())),
        ("path_node_ids", pa.list_(pa.string())),
        ("node_order", pa.int64()),
    ]
)


def _coordinates(sources: dict[str, Path], nodes: dict[str, Row]) -> None:
    """Recover the representative, keeping all occurrences in the pinned source tables."""
    for level, flag in (("root", "is_representative"), ("reply", "counted")):
        table = pq.read_table(sources[level + "_sources"])
        for batch in table.filter(table[flag]).to_batches():
            for entry in batch.to_pylist():
                rid = entry["record_id"]
                row = nodes[rid]
                if row["level"] != level or (entry["source_file"], entry["sheet"]) != PRIMARY:
                    raise ValueError("Invalid source mapping")
                pos = entry["excel_row"]
                if "excel_row" not in row or pos < row["excel_row"]:
                    row.update(source_file=PRIMARY[0], sheet=PRIMARY[1], excel_row=pos)
    if any(rid != f"ts:{n['level']}:{n.get('excel_row')}" for rid, n in nodes.items()):
        raise ValueError("Source row does not match record ID")


def _validate(rows: dict[str, Row], nodes: dict[str, Row], root: str) -> dict[str, list[str]]:
    """Check group membership, local edges and depths before selecting whole trees."""
    groups: dict[str, list[str]] = defaultdict(list)
    by_key: dict[tuple[str, str], str] = {}
    if root not in rows or rows[root]["node_id"] != root:
        raise ValueError("Missing root")
    for rid, row in rows.items():
        focal = nodes[rid]
        if any(row[k] != focal[k] for k in BASE[:7]) or any(
            row[k] != rows[root][k] for k in ("contentId", "comment_id", "content_type")
        ):
            raise ValueError("Record or discussion mismatch")
        nid = row["node_id"]
        author = focal["author_id"]
        parent = row["parent_node_id"]
        members = row["parent_member_ids"]
        depth = row["tree_depth"]
        if (rid == root) != (row["level"] == "root") or (rid == root) != (depth == 0):
            raise ValueError("Bad root or depth")
        if bool(members) != bool(parent) or bool(parent) != bool(row["tree_method"]):
            raise ValueError("Parent evidence mismatch")
        if not parent:
            if nid != rid or (
                rid != root and (depth is not None or not focal["reply_to_author_id"])
            ):
                raise ValueError("Unlinked record merged or assigned a depth")
        else:
            if parent == nid or any(i not in rows or rows[i]["node_id"] != parent for i in members):
                raise ValueError("Invalid parent or cross-thread link")
            prev = rows[members[0]]["tree_depth"]
            if depth != (None if prev is None else prev + 1):
                raise ValueError("Broken depth chain")
            if not focal["reply_to_author_id"]:
                if members != [root] or row["tree_method"] != "direct_root":
                    raise ValueError("Missing direct root")
            elif any(
                i == root
                or nodes[i]["author_id"] != focal["reply_to_author_id"]
                or not nodes[i]["time"]
                or not focal["time"]
                or nodes[i]["time"] >= focal["time"]
                for i in members
            ):
                raise ValueError("Invalid author or parent time")
            if row["parent_has_placeholder"] != any(nodes[i]["is_placeholder"] for i in members):
                raise ValueError("Placeholder mismatch")
            if author and by_key.setdefault((parent, author), nid) != nid:
                raise ValueError("Split same-parent group")
        if groups[nid]:
            first = groups[nid][0]
            if (
                not author
                or nodes[first]["author_id"] != author
                or not parent
                or (rows[first]["parent_node_id"] != parent or rows[first]["tree_depth"] != depth)
            ):
                raise ValueError("Inconsistent node members")
        groups[nid].append(rid)
    return groups


def build_thread(group: list[Row], nodes: dict[str, Row]) -> tuple[Row, list[Row], list[Row]]:
    """Resolve one root, emitting a preorder node list only if all replies reach it."""
    root = group[0]["root_record_id"]
    rows = resolve_thread(group, nodes)
    groups = _validate(rows, nodes, root)
    replies = len(rows) - 1
    missing = sum(r["tree_depth"] is None for r in rows.values())
    if not replies:
        status = "root_only"
    elif not missing:
        status = "complete"
    else:
        status = "unlinked" if missing == replies else "partial"
    key = {k: rows[root][k] for k in ("root_record_id", "contentId", "comment_id")}
    entry = dict(
        **key,
        content_type=rows[root]["content_type"],
        tree_status=status,
        replies=replies,
        unplaced=missing,
        nodes=len(groups),
        max_known_depth=max(r["tree_depth"] or 0 for r in rows.values()),
        baseline_unplaced=sum(r["tree_depth"] is None for r in group),
    )
    for rid, row in rows.items():
        source = nodes[rid]
        row.update(tree_status=status, created_time=source["time"])
        for k in ("source_file", "sheet", "excel_row"):
            row[k] = source[k]
    ordered: list[Row] = []
    if status == "complete":
        children: dict[str, list[str]] = defaultdict(list)
        for nid, ids in groups.items():
            if nid != root:
                children[rows[ids[0]]["parent_node_id"]].append(nid)
        stack: list[tuple[str, list[str]]] = [(root, [])]
        while stack:
            nid, ancestors = stack.pop()
            ids = groups[nid]
            first = rows[ids[0]]
            path = [*ancestors, nid]
            if len(ancestors) != first["tree_depth"] or nid in ancestors:
                raise ValueError("Bad path to root")
            ordered.append(
                dict(
                    **key,
                    node_id=nid,
                    parent_node_id=first["parent_node_id"],
                    tree_depth=len(ancestors),
                    author_id=nodes[ids[0]]["author_id"],
                    member_ids=ids,
                    path_node_ids=path,
                    node_order=len(ordered) + 1,
                )
            )
            stack.extend((child, path) for child in reversed(children[nid]))
        if len(ordered) != len(groups):
            raise ValueError("Unreachable node in complete tree")
    return entry, list(rows.values()), ordered


def _take(table: pa.Table, ids: pa.Array) -> pa.Table:
    indices = pc.index_in(ids, value_set=table["record_id"])
    if indices.null_count or len(pc.unique(ids)) != len(ids):
        raise ValueError("Missing or repeated comment")
    return table.take(indices)


def _counts(index: list[Row], links: list[Row], ordered: list[Row]) -> Row:
    groups: Row = {}
    for key in ("complete", "partial", "unlinked", "root_only"):
        part = [x for x in index if x["tree_status"] == key]
        groups[key] = {
            "trees": len(part),
            **{field: sum(x[field] for x in part) for field in ("replies", "nodes", "unplaced")},
        }
    linked = Counter(x["link_round"] for x in links if x["link_round"] is not None)
    reached = Counter(
        x["depth_round"] for x in links if x["level"] == "reply" and x["depth_round"] is not None
    )
    complete = [x for x in links if x["tree_status"] == "complete"]
    baseline = sum(x["replies"] > 0 and not x["baseline_unplaced"] for x in index)
    if (
        len(links) != len(index) + sum(p["replies"] for p in groups.values())
        or len(complete) != groups["complete"]["trees"] + groups["complete"]["replies"]
        or len(ordered) != groups["complete"]["nodes"]
        or len({r["node_id"] for r in ordered}) != len(ordered)
        or sum(len(r["member_ids"]) for r in ordered) != len(complete)
        or any(x["baseline_unplaced"] < x["unplaced"] for x in index)
    ):
        raise ValueError("Tree accounting mismatch")
    return dict(
        groups=groups,
        baseline_complete=baseline,
        records=len(links),
        assigned=linked.total(),
        placed_replies=reached.total(),
        complete_records=len(complete),
        complete_placeholders=sum(x["is_placeholder"] for x in complete),
        complete_methods=dict(Counter(x["tree_method"] for x in complete if x["level"] == "reply")),
        complete_merged_nodes=sum(len(r["member_ids"]) > 1 for r in ordered),
        complete_max_depth=max((x["tree_depth"] for x in ordered), default=None),
        rounds=[
            dict(step=i, linked=linked[i], placed=reached[i])
            for i in range(max(linked, default=0) + 2)
        ],
    )


def export(sources: dict[str, Path], output: Path) -> Row:
    nodes = {n["record_id"]: n for n in load_nodes(sources)}
    _coordinates(sources, nodes)
    base = pq.read_table(sources["context"], columns=BASE)
    if len(base) != len(nodes) or set(base["record_id"].to_pylist()) != nodes.keys():
        raise ValueError("Context coverage mismatch")
    discussions: dict[str, list[Row]] = defaultdict(list)
    for batch in base.to_batches():
        for row in batch.to_pylist():
            discussions[row["root_record_id"]].append(row)
    index: list[Row] = []
    links: list[Row] = []
    ordered: list[Row] = []
    for group in discussions.values():
        entry, resolved, records = build_thread(group, nodes)
        index.append(entry)
        links.extend(resolved)
        ordered.extend(records)
    if len({(x["contentId"], x["comment_id"]) for x in index}) != len(index):
        raise ValueError("Duplicate discussion key")
    del discussions, nodes
    stats = _counts(index, links, ordered)
    edges = pa.Table.from_pylist(links, schema=pa.schema([*base.schema, *EXTRA]))
    del links
    tree_nodes = pa.Table.from_pylist(ordered, schema=NODE_SCHEMA)
    members = pc.list_flatten(tree_nodes["member_ids"]).combine_chunks()
    complete = _take(edges, members)
    if any(s != "complete" for s in complete["tree_status"].to_pylist()):
        raise ValueError("Incomplete tree in export")
    comments = _take(pq.read_table(sources["comments"]), members)
    for name in complete.column_names:
        if name not in comments.column_names:
            comments = comments.append_column(name, complete[name])
    for name, table in zip(
        FILES, (pa.Table.from_pylist(index), edges, tree_nodes, comments), strict=True
    ):
        path = output / name
        with path.open("xb") as stream:
            pq.write_table(table, stream)
        if not pq.read_table(path).equals(table):
            raise ValueError(f"Readback mismatch for {name}")
    return stats


def markdown(stats: Row) -> str:
    groups = stats["groups"]
    complete = groups["complete"]
    rounds = stats["rounds"]
    lines = [
        "# 唐山事件完整评论树",
        "",
        f"已有回复且全部可定层的根讨论由 {stats['baseline_complete']:,} 棵增至 "
        f"{complete['trees']:,} 棵。含根共 {stats['complete_records']:,} 条发言，"
        f"归入 {complete['nodes']:,} 个节点。"
        f"其中 {stats['complete_merged_nodes']:,} 个节点有多条发言。"
        f"保留 {stats['complete_placeholders']:,} 条占位记录，不作语言证据。",
        "",
        "[按树浏览原文](trees.html) · [运行清单](trees.json)",
        "",
        "| 根讨论 | 棵数 | 回复 | 未定层回复 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for key, label in (
        ("complete", "全部可定层"),
        ("partial", "部分可定层"),
        ("unlinked", "全部未定层"),
        ("root_only", "无回复"),
    ):
        g = groups[key]
        lines.append(f"| {label} | {g['trees']:,} | {g['replies']:,} | {g['unplaced']:,} |")
    lines.extend(
        [
            "",
            "根为 0 级。完整按全量已收录回复是否均能沿父节点回到同根判断。"
            "非空被回复作者 ID 下的父节点为规则推定，未用平台直接父评论 ID 验证。",
            "",
            "## 逐轮对账",
            "",
            "第 0 行为输入批次基数，之后只计新增。定层包含上游接通后恢复层级的既有关系。",
            "",
            "| 轮次 | 选定父节点 | 可定层回复 |",
            "| ---: | ---: | ---: |",
        ]
    )
    lines.extend(f"| {r['step']} | {r['linked']:,} | {r['placed']:,} |" for r in rounds)
    return "\n".join([*lines, ""])
