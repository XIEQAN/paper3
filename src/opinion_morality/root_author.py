"""Reviewed passes for the Tangshan comment-tree overlay."""

# ruff: noqa: RUF001 -- Chinese punctuation in the local report.

from collections import Counter, defaultdict
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from opinion_morality import c_nearest
from opinion_morality.missing_authors import FILES, LABEL, _paths
from opinion_morality.reviewed_tree import KEYS
from opinion_morality.ts_context import Row


class Step(StrEnum):
    A1 = "root_author"
    A2 = "self_reply"
    A3 = "a3_under_root"
    B_CASE = "b_reviewed"
    B_ROOT = "b_under_root"
    C = "c_nearest"
    D = "d_same_time"


class ReviewedCase(NamedTuple):
    root: str
    reply: str


class SameTimeCase(NamedTuple):
    root: str
    reply: str
    parent: str


def validate_case(step: Step, case: ReviewedCase | SameTimeCase | None) -> None:
    if step == Step.D:
        if not isinstance(case, SameTimeCase) or not case.parent:
            raise ValueError("D requires one reviewed root, reply and same-time parent")
    elif (step == Step.B_CASE) != (case is not None) or isinstance(case, SameTimeCase):
        raise ValueError("Only the B case step requires a reviewed root and reply")


def _check_later_only(focus: Row, turns: list[Row]) -> None:
    """Recheck the original candidate pool: other replies, excluding the root and focus."""
    target = focus["reply_to_author_id"]
    when = focus["created_time"]
    matches = [
        r for r in turns if r["level"] == "reply" and r is not focus and r["author_id"] == target
    ]
    if (
        focus["level"] != "reply"
        or focus["state"] != "later_only"
        or focus["parent_node_id"] is not None
        or focus["tree_depth"] is not None
        or not target
        or not target.strip()
        or not matches
        or when is None
        or any(r["created_time"] is None or r["created_time"] <= when for r in matches)
    ):
        raise ValueError("Expected an unresolved reply to a strictly later author")


def _nearest(focus: Row, turns: list[Row]) -> Row | None:
    """Pick a real turn before mapping it to its (possibly merged) node."""
    when = focus["created_time"]
    if when is None or any(r["created_time"] is None for r in turns):
        return None
    if any(r is not focus and r["created_time"] == when for r in turns):
        return None
    prior = [r for r in turns if r["created_time"] < when]
    if not prior:
        return None
    latest = max(r["created_time"] for r in prior)
    matches = [r for r in prior if r["created_time"] == latest]
    return matches[0] if len(matches) == 1 else None


def _eligible(turns: list[Row], root_author: str | None, step: Step) -> list[Row]:
    counts = Counter(r["author_id"] for r in turns)
    incomplete = any(not a or not a.strip() for a in counts)
    eligible = []
    for r in turns:
        target = r["reply_to_author_id"]
        if (
            r["level"] != "reply"
            or r["state"] != "no_match"
            or r["tree_depth"] is not None
            or r["parent_node_id"] is not None
            or not target
            or not target.strip()
        ):
            continue
        if step == Step.A3:
            if incomplete and not counts[target] and r["missing_action"] == "incomplete_authors":
                eligible.append(r)
        elif counts[target] == 1 and target == (r["author_id"] if step == Step.A2 else root_author):
            eligible.append(r)
    return eligible


def place(
    entry: Row,
    turns: list[Row],
    nodes: list[Row],
    *,
    step: Step = Step.A1,
    case: ReviewedCase | SameTimeCase | None = None,
) -> int:
    """Update a single discussion in memory. Other parent choices stay fixed."""
    root = entry["root_record_id"]
    validate_case(step, case)
    rows = {r["record_id"]: r for r in turns}
    by_node = {n["node_id"]: n for n in nodes}
    if (
        not turns
        or root not in rows
        or root not in by_node
        or len(rows) != len(turns)
        or len(turns) != entry["replies"] + 1
        or len(by_node) != len(nodes)
        or len(nodes) != entry["nodes"]
        or entry["unplaced"] != sum(r["tree_depth"] is None for r in turns)
        or any(r[k] != entry[k] for r in turns + nodes for k in KEYS)
        or rows[root]["level"] != "root"
        or rows[root]["node_id"] != root
        or by_node[root]["parent_node_id"] is not None
    ):
        raise ValueError("Inconsistent tree index or root")
    members = {i: n["node_id"] for n in nodes for i in n["member_ids"]}
    if len(members) != sum(len(n["member_ids"]) for n in nodes) or members != {
        i: r["node_id"] for i, r in rows.items()
    }:
        raise ValueError("Inconsistent node membership")
    for r in turns:
        n = by_node[r["node_id"]]
        if n["is_inferred_missing"] or any(
            r[k] != n[k] for k in ("tree_depth", "parent_node_id", "author_id")
        ):
            raise ValueError("Inconsistent comment and node")
        if step == Step.A1:
            r["a1_anchor_record_id"] = None
        if step == Step.A3:
            r["depends_on_a3"] = False
    if step == Step.C:
        return c_nearest.connect(entry, turns, nodes)
    if isinstance(case, SameTimeCase):
        if root != case.root:
            return 0
        return c_nearest.connect(entry, turns, nodes, same_time=(case.reply, case.parent))
    if case is not None:
        if root != case.root:
            return 0
        if case.reply not in rows:
            raise ValueError("Reviewed reply missing from selected tree")
        focus = rows[case.reply]
        if focus["reply_to_author_id"] in (rows[root]["author_id"], focus["author_id"]):
            raise ValueError("The reviewed example requires a distinct target")
        eligible = [focus]
    elif step == Step.B_ROOT:
        eligible = [
            r
            for r in turns
            if r["state"] == "later_only"
            and r["tree_depth"] is None
            and r["parent_node_id"] is None
        ]
    else:
        eligible = _eligible(turns, rows[root]["author_id"], step)
    groups: dict[str, list[Row]] = defaultdict(list)
    for r in eligible:
        if step in (Step.B_CASE, Step.B_ROOT):
            _check_later_only(r, turns)
        key = r["reply_to_author_id"] if step in (Step.A3, Step.B_ROOT) else r["record_id"]
        groups[key].append(r)
    if step == Step.B_ROOT and any(
        n["is_inferred_missing"] and n["author_id"] in groups for n in nodes
    ):
        raise ValueError("Target already has a missing node in this tree")
    prefix, method = {
        Step.A1: ("missing-root", "inferred_root_author_nearest"),
        Step.A2: ("missing-self", "inferred_self_under_root"),
        Step.A3: ("missing-a3", "inferred_a3_under_root"),
        Step.B_CASE: ("missing-b", "reviewed_later_only_under_root"),
        Step.B_ROOT: ("missing-b", "inferred_later_only_under_root"),
    }[step]
    action = {
        Step.A1: "author_present",
        Step.A2: "author_present",
        Step.A3: "incomplete_authors",
        Step.B_CASE: None,
        Step.B_ROOT: None,
    }[step]
    added: set[str] = set()
    attached = 0
    for group in groups.values():
        anchor = _nearest(group[0], turns) if step == Step.A1 else rows[root]
        if anchor is None:
            continue
        support = [r["record_id"] for r in group]
        missing = f"{prefix}:{root}:{min(support)}"
        if missing in by_node:
            raise ValueError("Placeholder collision")
        by_node[missing] = dict(
            **{k: entry[k] for k in KEYS},
            node_id=missing,
            parent_node_id=anchor["node_id"],
            author_id=group[0]["reply_to_author_id"],
            member_ids=[],
            supporting_record_ids=support,
            display_label=LABEL,
            is_inferred_missing=True,
        )
        added.add(missing)
        writers = Counter(r["author_id"] for r in group if r["author_id"])
        for r in group:
            child = by_node[r["node_id"]]
            if (
                child["member_ids"] != [r["record_id"]]
                or r["parent_member_ids"]
                or r["missing_action"] != action
            ):
                raise ValueError("Invalid supporting reply")
            child["parent_node_id"] = missing
            r.update(parent_node_id=missing, tree_method=method, missing_action=step.value)
            if step == Step.A1:
                r["a1_anchor_record_id"] = anchor["record_id"]
            if step == Step.B_ROOT:
                r["merge_review"] = writers[r["author_id"]] > 1
            attached += 1
    if not added:
        return len(eligible)

    _paths(by_node, root)
    nodes[:] = sorted(by_node.values(), key=lambda n: n["node_order"] or len(by_node) + 1)
    unplaced = sum(by_node[r["node_id"]]["tree_depth"] is None for r in turns)
    status = "partial_with_missing" if unplaced else "linked_with_missing"
    for r in turns:
        n = by_node[r["node_id"]]
        if r["tree_depth"] is not None and r["tree_depth"] != n["tree_depth"]:
            raise ValueError("Existing depth changed")
        if step == Step.A3:
            r["depends_on_a3"] = not added.isdisjoint(n["path_node_ids"] or [])
        r.update(
            tree_depth=n["tree_depth"],
            tree_status=status,
            depends_on_missing=any(
                by_node[i]["is_inferred_missing"] for i in (n["path_node_ids"] or [])
            ),
        )
    entry.update(
        nodes=len(nodes),
        inferred_nodes=entry["inferred_nodes"] + len(added),
        tree_status=status,
        unplaced=unplaced,
        max_known_depth=max(r["tree_depth"] or 0 for r in turns),
        direct=entry["direct"] + attached,
        downstream=sum(r["depends_on_missing"] and bool(r["parent_member_ids"]) for r in turns),
    )
    if step == Step.A3:
        entry["deferred"] = sum(r["missing_action"] == "incomplete_authors" for r in turns)
    if step == Step.B_ROOT:
        entry["merge_review"] = sum(r["merge_review"] for r in turns)
    return len(eligible)


def export(
    source: Path,
    folder: Path,
    *,
    step: Step = Step.A1,
    case: ReviewedCase | SameTimeCase | None = None,
) -> Row:
    """Retain the whole source overlay, including unchanged discussions and prior diagnostics."""
    tables = [pq.read_table(source / name) for name in FILES]
    index, comments, nodes = [t.to_pylist() for t in tables]
    roots = {i["root_record_id"] for i in index}
    groups: dict[str, list[Row]] = defaultdict(list)
    trees: dict[str, list[Row]] = defaultdict(list)
    for r in comments:
        groups[r["root_record_id"]].append(r)
    for n in nodes:
        trees[n["root_record_id"]].append(n)
    if (
        len(roots) != len(index)
        or roots != groups.keys()
        or roots != trees.keys()
        or len({r["record_id"] for r in comments}) != len(comments)
        or ("a1_anchor_record_id" in tables[1].column_names) != (step != Step.A1)
        or ("depends_on_a3" in tables[1].column_names)
        != (step in (Step.B_CASE, Step.B_ROOT, Step.C, Step.D))
        or any((k in tables[1].column_names) != (step == Step.D) for k in c_nearest.C_ROUNDS)
        or any(k in tables[1].column_names for k in c_nearest.D_ROUNDS)
        or (step == Step.B_ROOT and sum(r["missing_action"] == Step.B_CASE for r in comments) != 1)
        or (case is not None and case.root not in roots)
        or any(r["missing_action"] == step.value for r in comments)
    ):
        raise ValueError("Invalid prior overlay")
    eligible = touched = linked = 0
    output_nodes = []
    for entry in index:
        k = entry["root_record_id"]
        old = entry["inferred_nodes"]
        eligible += place(entry, groups[k], trees[k], step=step, case=case)
        output_nodes.extend(trees[k])
        if entry["inferred_nodes"] > old:
            touched += 1
            linked += entry["unplaced"] == 0
    direct = [r for r in comments if r["missing_action"] == step.value]
    ids = {r["record_id"] for r in direct}
    if step == Step.B_CASE and (case is None or ids != {case.reply} or touched != 1):
        raise ValueError("Expected exactly one reviewed B placement")
    added = (
        len({(r["root_record_id"], r["reply_to_author_id"]) for r in direct})
        if step in (Step.A3, Step.B_ROOT)
        else len(direct)
    )
    if step in (Step.C, Step.D):
        if (
            Counter(i for n in output_nodes for i in n["member_ids"])
            != Counter(r["record_id"] for r in comments)
            or {n["node_id"] for n in output_nodes if n["is_inferred_missing"]}
            != {n["node_id"] for n in nodes if n["is_inferred_missing"]}
            or len(output_nodes) > len(nodes)
        ):
            raise ValueError("Unexpected change in members or missing nodes")
    elif len(output_nodes) != len(nodes) + added:
        raise ValueError("Invalid placeholder count")
    if len({n["node_id"] for n in output_nodes}) != len(output_nodes):
        raise ValueError("Invalid placeholder count or node collision")
    unplaced = sum(i["unplaced"] for i in index)
    if unplaced != sum(r["tree_depth"] is None for r in comments):
        raise ValueError("Remaining count mismatch")
    schemas = [table.schema for table in tables]
    if step == Step.A1:
        schemas[1] = schemas[1].append(pa.field("a1_anchor_record_id", pa.string()))
    elif step == Step.A3:
        schemas[1] = schemas[1].append(pa.field("depends_on_a3", pa.bool_()))
    elif step in (Step.C, Step.D):
        for field in c_nearest.C_ROUNDS if step == Step.C else c_nearest.D_ROUNDS:
            schemas[1] = schemas[1].append(pa.field(field, pa.int64()))
    for name, items, schema in zip(FILES, (index, comments, output_nodes), schemas, strict=True):
        t = pa.Table.from_pylist(items, schema=schema)
        path = folder / name
        with path.open("xb") as stream:
            pq.write_table(t, stream)
        if not pq.read_table(path).equals(t):
            raise ValueError(f"Readback mismatch for {name}")
    gained = sum(tables[0]["unplaced"].to_pylist()) - unplaced
    if step in (Step.C, Step.D):
        result = c_nearest.counts(
            index, comments, eligible, len(nodes), reviewed_root=case.root if case else None
        )
        if gained != result["direct_placed"] + result["downstream"]:
            raise ValueError("Time-based depth count mismatch")
        if isinstance(case, SameTimeCase):
            if result["by_method"].get(c_nearest.SAME_TIME) != 1 or result["new_trees"] != 1:
                raise ValueError("Expected exactly one reviewed D placement")
            result.update(
                reviewed_root=case.root, reviewed_reply=case.reply, reviewed_parent=case.parent
            )
        return result
    stats = dict(
        trees=len(index),
        real_comments=len(comments),
        nodes=len(output_nodes),
        total_inferred=sum(i["inferred_nodes"] for i in index),
        eligible=eligible,
        new_trees=touched,
        new_inferred=added,
        new_linked=linked,
        direct_placed=sum(r["tree_depth"] is not None for r in direct),
        downstream=gained - sum(r["tree_depth"] is not None for r in direct),
        remaining_trees=sum(bool(i["unplaced"]) for i in index),
        unplaced=unplaced,
        remaining_a=sum(
            r["state"] == "no_match" and r["tree_depth"] is None and r["parent_node_id"] is None
            for r in comments
        ),
    )
    if step == Step.A1:
        stats["deferred_time"] = eligible - len(direct)
        stats["consecutive"] = sum(r["a1_anchor_record_id"] in ids for r in direct)
    if step in (Step.B_CASE, Step.B_ROOT):
        stats["remaining_b"] = sum(
            r["state"] == "later_only" and r["tree_depth"] is None and r["parent_node_id"] is None
            for r in comments
        )
    if case is not None:
        stats.update(reviewed_root=case.root, reviewed_reply=case.reply)
    if step == Step.B_ROOT:
        stats["new_merge_review"] = sum(r["merge_review"] for r in direct)
        stats["remaining_posts"] = len({i["contentId"] for i in index if i["unplaced"]})
        if stats["remaining_b"] or stats["direct_placed"] != eligible:
            raise ValueError("Incomplete later-only placement")
    return stats


def b_report(folder: Path, stats: Row) -> str:
    """Read the reviewed path back, keeping the later real turn distinct from the gap."""
    root = stats["reviewed_root"]
    filt = [("root_record_id", "=", root)]
    turns = pq.read_table(folder / FILES[1], filters=filt).to_pylist()
    nodes = pq.read_table(folder / FILES[2], filters=filt).to_pylist()
    rows = {r["record_id"]: r for r in turns}
    by_id = {n["node_id"]: n for n in nodes}
    focus = rows[stats["reviewed_reply"]]
    gap = by_id[focus["parent_node_id"]]
    prefix = [root, gap["node_id"], focus["node_id"]]
    affected = [r for r in turns if gap["node_id"] in (by_id[r["node_id"]]["path_node_ids"] or [])]
    if (
        not gap["is_inferred_missing"]
        or gap["member_ids"]
        or gap["supporting_record_ids"] != [focus["record_id"]]
        or gap["author_id"] != focus["reply_to_author_id"]
        or gap["parent_node_id"] != root
        or focus["parent_member_ids"]
        or by_id[focus["node_id"]]["path_node_ids"] != prefix
        or len(affected) != 1 + stats["downstream"]
        or any(not r["depends_on_missing"] for r in affected)
    ):
        raise ValueError("Reviewed B path mismatch")
    lines = [
        "# 唐山打人事件 · B 类单例补入缺失评论",
        "",
        f"仅处理根 `{root}` 下的 `{focus['record_id']}`。新增 1 个结构占位，"
        f"另有 {stats['downstream']} 条回复沿原父链定层。"
        f"全批仍有 {stats['remaining_trees']} 棵树、{stats['unplaced']:,} 条未定层回复，"
        f"其中 B 类 {stats['remaining_b']} 条。",
        "",
        "【缺失评论】的作者取自焦点的被回复作者 ID。接在根下是本例的推定。"
        "不补写时间或正文，不能据此确定删除事实。表内编号沿用主表行号，根深度为 0。",
        "",
        "| 深度 | 发言 | 作者 | 时间 | 直接父节点 |",
        "| ---: | --- | --- | --- | --- |",
    ]
    names: dict[str, str] = {}
    labels = {
        n["node_id"]: "、".join(str(rows[i]["excel_row"]) for i in n["member_ids"]) or LABEL
        for n in nodes
    }
    labels[root] = f"根 {rows[root]['excel_row']}"
    for n in nodes:
        author = "未知"
        if n["author_id"]:
            alias = "甲乙"[len(names)] if len(names) < 2 else f"作者{len(names) + 1}"
            author = names.setdefault(n["author_id"], alias)
        parent = labels.get(n["parent_node_id"], "—")
        for i in n["member_ids"] or [None]:
            text = labels[n["node_id"]] if not i or i == root else str(rows[i]["excel_row"])
            time = rows[i]["created_time"] if i else "未知"
            depth = n["tree_depth"] if n["tree_depth"] is not None else "未定"
            lines.append(f"| {depth} | {text} | {author} | {time} | {parent} |")
    return "\n".join(lines) + "\n"


def b_root_report(folder: Path, stats: Row) -> str:
    """Check the grouped B paths from disk and list the rows supporting each new gap."""
    cols = [
        "record_id",
        "root_record_id",
        "node_id",
        "parent_node_id",
        "parent_member_ids",
        "state",
        "missing_action",
        "author_id",
        "reply_to_author_id",
        "tree_depth",
        "depends_on_missing",
        "merge_review",
        "excel_row",
    ]
    turns = pq.read_table(folder / FILES[1], columns=cols).to_pylist()
    nodes = {n["node_id"]: n for n in pq.read_table(folder / FILES[2]).to_pylist()}
    rows = {r["record_id"]: r for r in turns}
    index = {e["root_record_id"]: e for e in pq.read_table(folder / FILES[0]).to_pylist()}
    groups: dict[tuple[str, str], list[Row]] = defaultdict(list)
    descendants: dict[str, list[Row]] = defaultdict(list)
    for r in turns:
        path = nodes[r["node_id"]]["path_node_ids"] or []
        if r["missing_action"] == Step.B_ROOT:
            if (
                r["state"] != "later_only"
                or path != [r["root_record_id"], r["parent_node_id"], r["node_id"]]
                or r["tree_depth"] != 2
                or r["parent_member_ids"]
                or not r["depends_on_missing"]
            ):
                raise ValueError("Invalid B placement path")
            groups[r["root_record_id"], r["reply_to_author_id"]].append(r)
        elif len(path) > 3 and path[1].startswith("missing-b:"):
            descendants[path[1]].append(r)

    lines = [
        "# 唐山打人事件 · B 类缺失评论统一接根",
        "",
        f"在 {stats['new_trees']} 棵树中新增 {len(groups)} 个占位，"
        f"{stats['direct_placed']} 条直接接入，另有 {stats['downstream']} 条沿原父链定层。"
        f"本次接通 {stats['new_linked']} 棵树。此前审阅的首例保留一次，不计入本次增量。",
        "",
        f"剩余 {stats['remaining_trees']} 棵树涉及 {stats['remaining_posts']} 个原帖，"
        f"共 {stats['unplaced']:,} 条回复未定层，其中 B 类 {stats['remaining_b']} 条。",
        "",
        "每行对应同根、同目标作者的一个【缺失评论】。表中用主表行号定位真实发言。"
        "位置和共用关系均为推定，无法确认实际条数、正文、时间或删除原因。"
        f"其中 {stats['new_merge_review']} 条来自同一作者对同一占位的多次回复，"
        "保留各自节点并标记待复核。",
        "",
        "| 根行 | 直接接入 | 沿原父链定层 | 同作者多次回复 | 该树剩余未定层数 |",
        "| ---: | --- | --- | --- | ---: |",
    ]

    def display(records: list[Row]) -> str:
        return "、".join(str(i) for i in sorted(r["excel_row"] for r in records)) or "无"

    downstream = 0
    for (root, target), group in sorted(groups.items(), key=lambda x: x[1][0]["excel_row"]):
        gap = group[0]["parent_node_id"]
        n = nodes[gap]
        if (
            not n["is_inferred_missing"]
            or n["member_ids"]
            or n["author_id"] != target
            or n["parent_node_id"] != root
            or n["path_node_ids"] != [root, gap]
            or n["supporting_record_ids"] != [r["record_id"] for r in group]
            or any(r["parent_node_id"] != gap for r in group)
        ):
            raise ValueError("Invalid B group or supporting records")
        downstream += len(descendants[gap])
        flagged = [r for r in group if r["merge_review"]]
        lines.append(
            f"| {rows[root]['excel_row']} | {display(group)} | {display(descendants[gap])} | "
            f"{display(flagged)} | {index[root]['unplaced']} |"
        )
    if (
        len(groups) != stats["new_inferred"]
        or sum(map(len, groups.values())) != stats["direct_placed"]
        or downstream != stats["downstream"]
    ):
        raise ValueError("B count mismatch")
    return "\n".join(lines) + "\n"


def a3_report(folder: Path, stats: Row) -> str:
    """Verify the persisted root/target groups and list both direct and inherited paths."""
    fields = [
        "record_id",
        "root_record_id",
        "node_id",
        "parent_node_id",
        "tree_depth",
        "author_id",
        "reply_to_author_id",
        "missing_action",
        "depends_on_a3",
        "excel_row",
        "created_time",
    ]
    rows = pq.read_table(folder / FILES[1], columns=fields).to_pylist()
    records = {r["record_id"]: r for r in rows}
    nodes = {n["node_id"]: n for n in pq.read_table(folder / FILES[2]).to_pylist()}
    groups: dict[str, list[Row]] = defaultdict(list)
    downstream: dict[str, list[int]] = defaultdict(list)
    unknown: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        if not r["author_id"] or not r["author_id"].strip():
            unknown[r["root_record_id"]].append(r)
        path = nodes[r["node_id"]]["path_node_ids"] or []
        via = len(path) > 1 and path[1].startswith("missing-a3:")
        if via != r["depends_on_a3"]:
            raise ValueError("A3 path flag mismatch")
        if r["missing_action"] == Step.A3:
            if not via or path != [r["root_record_id"], r["parent_node_id"], r["node_id"]]:
                raise ValueError("A3 path mismatch")
            groups[path[1]].append(r)
        elif via:
            downstream[path[1]].append(r["excel_row"])
    if (
        len(groups) != stats["new_inferred"]
        or sum(map(len, groups.values())) != stats["eligible"]
        or sum(map(len, downstream.values())) != stats["downstream"]
        or not downstream.keys() <= groups.keys()
    ):
        raise ValueError("A3 count mismatch")
    lines = [
        "# 唐山打人事件 · A3 缺失目标占位接根",
        "",
        f"新增 {len(groups)} 个占位，直接接入 {stats['direct_placed']} 条，"
        f"沿已有父链定层 {stats['downstream']} 条，{stats['new_linked']} 棵树接通。"
        f"仍有 {stats['remaining_trees']} 棵树、{stats['unplaced']:,} 条回复未定层，"
        f"其中 A 类 {stats['remaining_a']} 条。",
        "",
        "每行对应一个占位，按根和被回复作者 ID 分组，路径为根 → 【缺失评论】 → 真实回复。"
        "表中数字均为主表行号。列出早于组中至少一条回复且缺作者 ID 的发言，"
        "仅供核查可能的重复表示，未认定其身份。",
        "",
        "| 根行 | 直接接入 | 沿原父链定层 | 更早的缺 ID 发言 |",
        "| ---: | --- | --- | --- |",
    ]

    def display(numbers: list[int]) -> str:
        return "、".join(map(str, sorted(numbers))) or "无"

    for nid, group in sorted(groups.items(), key=lambda pair: pair[1][0]["excel_row"]):
        n = nodes[nid]
        root = n["root_record_id"]
        if (
            not n["is_inferred_missing"]
            or n["member_ids"]
            or n["parent_node_id"] != root
            or n["supporting_record_ids"] != [r["record_id"] for r in group]
            or any(r["reply_to_author_id"] != n["author_id"] for r in group)
        ):
            raise ValueError("A3 supporting records mismatch")
        earlier = [
            p["excel_row"]
            for p in unknown[root]
            if p["created_time"]
            and any(r["created_time"] and p["created_time"] < r["created_time"] for r in group)
        ]
        focus = display([r["excel_row"] for r in group])
        lines.append(
            f"| {records[root]['excel_row']} | {focus} | "
            f"{display(downstream[nid])} | {display(earlier)} |"
        )
    return "\n".join(lines) + "\n"


def self_report(folder: Path, stats: Row) -> str:
    """Check all saved A2 paths and report source positions without displaying authors."""
    fields = [
        "record_id",
        "root_record_id",
        "missing_action",
        "node_id",
        "parent_node_id",
        "author_id",
        "reply_to_author_id",
        "tree_depth",
        "excel_row",
        "created_time",
    ]
    rows = pq.read_table(folder / FILES[1], columns=fields).to_pylist()
    records = {r["record_id"]: r for r in rows}
    direct = [r for r in rows if r["missing_action"] == "self_reply"]
    index = {r["root_record_id"]: r for r in pq.read_table(folder / FILES[0]).to_pylist()}
    nodes = {n["node_id"]: n for n in pq.read_table(folder / FILES[2]).to_pylist()}
    if len(direct) != stats["new_inferred"] or len(direct) != stats["eligible"]:
        raise ValueError("A2 count mismatch")
    lines = [
        "# 唐山打人事件 · A2 自身缺失发言接根",
        "",
        f"新增 {len(direct)} 个结构占位，{stats['new_linked']} 棵树接通。"
        f"尚有 {stats['remaining_trees']} 棵树、{stats['unplaced']:,} 条回复未定层，"
        f"其中 A 类 {stats['remaining_a']} 条。",
        "",
        "每条路径均为根评论 → 本人【缺失评论】 → 本人真实回复。"
        "占位无发言成员、正文或时间，不能确认实际缺失原因及原始层级。行号取主表首次记录。",
        "",
        "| 根行 | A2 行 | 真实回复时间 | 树内剩余未定层回复 |",
        "| ---: | ---: | --- | ---: |",
    ]
    for r in sorted(direct, key=lambda row: row["excel_row"]):
        root = r["root_record_id"]
        parent = nodes[r["parent_node_id"]]
        if (
            not parent["is_inferred_missing"]
            or parent["member_ids"]
            or parent["supporting_record_ids"] != [r["record_id"]]
            or parent["parent_node_id"] != root
            or not (parent["author_id"] == r["author_id"] == r["reply_to_author_id"])
            or r["tree_depth"] != 2
            or nodes[r["node_id"]]["path_node_ids"] != [root, parent["node_id"], r["node_id"]]
        ):
            raise ValueError("A2 path mismatch")
        lines.append(
            f"| {records[root]['excel_row']} | {r['excel_row']} | {r['created_time']} "
            f"| {index[root]['unplaced']} |"
        )
    return "\n".join(lines) + "\n"


def report(folder: Path, stats: Row) -> str:
    """Read the saved decisions without exposing author IDs or assigning a synthetic time."""
    cols = [
        "record_id",
        "root_record_id",
        "author_id",
        "created_time",
        "a1_anchor_record_id",
        "tree_depth",
        "excel_row",
    ]
    rows = pq.read_table(folder / FILES[1], columns=cols).to_pylist()
    records = {r["record_id"]: r for r in rows}
    direct = [r for r in rows if r["a1_anchor_record_id"]]
    lines = [
        "# 唐山打人事件 · 根作者缺失回复的时间就近处理",
        "",
        f"新增 {stats['new_inferred']} 个结构占位，{stats['direct_placed']} 条 A1 和"
        f" {stats['downstream']} 条下游回复可沿路径回根，{stats['new_linked']} 棵树接通。"
        f"时间未决 {stats['deferred_time']} 条。仍有 {stats['remaining_trees']} 棵树、"
        f"{stats['unplaced']:,} 条回复未定层，其中 A 类还有 {stats['remaining_a']} 条。",
        "",
        "每一行的推定关系为“前一条真实发言所在节点 → 根作者【缺失评论】 → C3”。"
        "前序以同一棵树中严格早于 C3 的最近发言确定，时间差只比较两条真实发言。"
        "占位没有正文、时间或发言成员，不能证明缺失数量、删除原因或实际父子关系。",
        "",
        f"有 {stats['consecutive']} 条的前序发言也属于 A1，可能使树的推定深度增加。"
        "以下编号为主表行号，根深度为 0。作者比较指前序与 C3。",
        "",
        "| 根行 | 前序行 | 前序时间 | C3 行 | C3 时间 | 间隔秒 | 作者比较 | 前序为 A1 | 深度 |",
        "| ---: | ---: | --- | ---: | --- | ---: | --- | --- | ---: |",
    ]
    for r in sorted(
        direct, key=lambda x: (records[x["root_record_id"]]["excel_row"], x["created_time"])
    ):
        p = records[r["a1_anchor_record_id"]]
        gap = int((r["created_time"] - p["created_time"]).total_seconds())
        relation = "相同" if r["author_id"] == p["author_id"] else "不同"
        if not r["author_id"] or not p["author_id"]:
            relation = "未知"
        root_row = records[r["root_record_id"]]["excel_row"]
        lines.append(
            f"| {root_row} | {p['excel_row']} | {p['created_time']} "
            f"| {r['excel_row']} | {r['created_time']} | {gap} | {relation} "
            f"| {'是' if p['a1_anchor_record_id'] else '否'} | {r['tree_depth'] or '未定'} |"
        )
    return "\n".join(lines) + "\n"
