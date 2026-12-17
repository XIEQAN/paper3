"""Resume the time-based resolver after B or one reviewed same-time link."""

# ruff: noqa: RUF001 -- Chinese punctuation in the local review report.

from collections import Counter, defaultdict
from pathlib import Path

import pyarrow.parquet as pq  # type: ignore[import-untyped]

from opinion_morality.missing_authors import FILES, _paths
from opinion_morality.ts_context import Row, resolve_thread

RELATION = (
    "node_id",
    "parent_node_id",
    "parent_member_ids",
    "tree_depth",
    "tree_method",
    "parent_has_placeholder",
)
SAME_TIME = "inferred_unique_same_time"
C_ROUNDS = ("c_link_round", "c_depth_round")
D_ROUNDS = ("d_link_round", "d_depth_round")


def _pending(r: Row) -> bool:
    return r["state"] == "multiple" and r["parent_node_id"] is None and r["tree_depth"] is None


def _check_candidates(r: Row, turns: list[Row]) -> None:
    target = r["reply_to_author_id"]
    when = r["created_time"]
    earlier = {
        other["record_id"]
        for other in turns
        if other["level"] == "reply"
        and other["author_id"] == target
        and other["created_time"] is not None
        and when is not None
        and other["created_time"] < when
    }
    if (
        r["level"] != "reply"
        or not target
        or not target.strip()
        or r["parent_member_ids"]
        or len(earlier) < 2
        or len(earlier) != len(r["earlier_ids"])
        or earlier != set(r["earlier_ids"])
    ):
        raise ValueError("Invalid C candidate set")


def _rebuild(root: str, rows: dict[str, Row], nodes: list[Row]) -> dict[str, Row]:
    """Coalesce real siblings only. Keep each missing node and its original anchor."""
    remap: dict[str, str] = {}
    for n in nodes:
        if not n["is_inferred_missing"]:
            (dest,) = {rows[i]["node_id"] for i in n["member_ids"]}
            remap[n["node_id"]] = dest
    result: dict[str, Row] = {}
    for n in nodes:
        old = n["node_id"]
        if n["is_inferred_missing"]:
            parent = n["parent_node_id"]
            result[old] = dict(n, parent_node_id=remap.get(parent, parent))
            continue
        key = remap[old]
        first = rows[n["member_ids"][0]]
        current = result.setdefault(
            key, dict(n, node_id=key, parent_node_id=first["parent_node_id"], member_ids=[])
        )
        current["member_ids"].extend(n["member_ids"])
    for n in result.values():
        if len(n["member_ids"]) > 1:
            n["member_ids"].sort(
                key=lambda i: (rows[i]["created_time"] is None, rows[i]["created_time"], i)
            )
    _paths(result, root)
    return result


def _reviewed_pair(turns: list[Row], reply: str, parent: str) -> Row:
    """Validate the nominated pair independently of row order and text."""
    rows = {r["record_id"]: r for r in turns}
    if reply not in rows or parent not in rows:
        raise ValueError("Reviewed same-time pair missing from tree")
    focus = rows[reply]
    when = focus["created_time"]
    target = focus["reply_to_author_id"]
    matches = [
        r for r in turns if r["level"] == "reply" and r is not focus and r["author_id"] == target
    ]
    equal = [r["record_id"] for r in matches if r["created_time"] == when]
    if (
        focus["level"] != "reply"
        or focus["state"] != "uncertain_time"
        or focus["tree_depth"] is not None
        or focus["parent_node_id"] is not None
        or focus["parent_member_ids"]
        or focus["earlier_ids"]
        or focus["same_time"] != 1
        or focus["unknown_time"] != 0
        or not target
        or not target.strip()
        or when is None
        or equal != [parent]
        or rows[parent]["tree_depth"] is None
        or any(r["created_time"] is None or r["created_time"] < when for r in matches)
    ):
        raise ValueError("Expected one reviewed same-time reply with no earlier candidate")
    return rows[parent]


def connect(
    entry: Row, turns: list[Row], nodes: list[Row], *, same_time: tuple[str, str] | None = None
) -> int:
    """Keep original round numbers and use separate rounds for each pass."""
    todo = [r for r in turns if _pending(r)]
    link, depth = D_ROUNDS if same_time else C_ROUNDS
    for r in turns:
        r[link] = r[depth] = None
    if not todo and not same_time:
        return 0
    # Only structural fields and timestamps enter selection. No text is needed.
    data = {
        r["record_id"]: dict(
            time=r["created_time"], author_id=r["author_id"], is_placeholder=r["is_placeholder"]
        )
        for r in turns
    }
    fields = (*RELATION, "record_id", "level", "state", "earlier_ids")
    group = {r["record_id"]: {k: r[k] for k in fields} for r in turns}
    initial = None
    if same_time:
        initial, nominated = same_time
        parent = _reviewed_pair(turns, initial, nominated)
        group[initial].update(
            tree_method=SAME_TIME,
            parent_member_ids=[nominated],
            parent_has_placeholder=parent["is_placeholder"],
        )
    for r in todo:
        _check_candidates(r, turns)
    solved = resolve_thread(list(group.values()), data, initial_reply=initial)
    if not same_time and not any(solved[r["record_id"]]["link_round"] for r in todo):
        return len(todo)
    rows = {r["record_id"]: r for r in turns}
    for i, r in rows.items():
        new = solved[i]
        if i != initial and r["parent_member_ids"] != new["parent_member_ids"] and not _pending(r):
            raise ValueError("Existing parent evidence changed")
        if r["tree_depth"] is not None and r["tree_depth"] != new["tree_depth"]:
            raise ValueError("Known depth changed")
        r.update({k: new[k] for k in RELATION})
        r[link] = new["link_round"] or None
        r[depth] = new["depth_round"] or None

    root = entry["root_record_id"]
    rebuilt = _rebuild(root, rows, nodes)
    unplaced = sum(r["tree_depth"] is None for r in turns)
    if entry["inferred_nodes"]:
        status = "partial_with_missing" if unplaced else "linked_with_missing"
    else:
        status = "partial" if unplaced else "complete"
    for r in turns:
        n = rebuilt[r["node_id"]]
        if any(n[k] != r[k] for k in ("author_id", "tree_depth", "parent_node_id")) or any(
            rows[i]["node_id"] != r["parent_node_id"] for i in r["parent_member_ids"]
        ):
            raise ValueError("C group or path mismatch")
        path = n["path_node_ids"] or []
        r.update(
            tree_status=status,
            depends_on_missing=any(rebuilt[k]["is_inferred_missing"] for k in path),
            depends_on_a3=any(k.startswith("missing-a3:") for k in path),
        )
    nodes[:] = sorted(rebuilt.values(), key=lambda n: n["node_order"] or len(rebuilt) + 1)
    entry.update(
        tree_status=status,
        unplaced=unplaced,
        nodes=len(nodes),
        max_known_depth=max(r["tree_depth"] or 0 for r in turns),
    )
    return len(todo) + int(same_time is not None)


def counts(
    index: list[Row],
    turns: list[Row],
    eligible: int,
    before_nodes: int,
    *,
    reviewed_root: str | None = None,
) -> Row:
    link, depth = D_ROUNDS if reviewed_root else C_ROUNDS
    linked = [r for r in turns if r.get(link)]
    gained = [r for r in turns if r.get(depth)]
    affected = {r["root_record_id"] for r in linked}
    left = [r for r in turns if r["tree_depth"] is None]
    unresolved = Counter("downstream" if r["parent_node_id"] else r["state"] for r in left)
    pending = sum(
        _pending(r) and (not reviewed_root or r["root_record_id"] == reviewed_root) for r in left
    )
    if len(linked) + pending != eligible:
        raise ValueError("Time-based link count mismatch")
    return dict(
        trees=len(index),
        real_comments=len(turns),
        nodes=sum(e["nodes"] for e in index),
        total_inferred=sum(e["inferred_nodes"] for e in index),
        node_reduction=before_nodes - sum(e["nodes"] for e in index),
        eligible=eligible,
        new_trees=len(affected),
        new_linked=sum(not e["unplaced"] and e["root_record_id"] in affected for e in index),
        direct=len(linked),
        direct_placed=sum(bool(r[link]) for r in gained),
        downstream=sum(not r[link] for r in gained),
        by_method=dict(Counter(r["tree_method"] for r in linked)),
        by_round={str(k): v for k, v in sorted(Counter(r[link] for r in linked).items())},
        remaining_trees=sum(bool(e["unplaced"]) for e in index),
        remaining_posts=len({r["contentId"] for r in left}),
        unplaced=len(left),
        remaining_c=unresolved["multiple"],
        remaining_d=unresolved["uncertain_time"],
        remaining_e=unresolved["downstream"],
    )


def report(folder: Path, stats: Row) -> str:
    """Audit saved selections, separating a reviewed same-time link from strict matches."""
    reviewed = stats.get("reviewed_reply")
    link, depth = D_ROUNDS if reviewed else C_ROUNDS
    columns = [
        "record_id",
        "root_record_id",
        "node_id",
        "excel_row",
        "created_time",
        "parent_member_ids",
        "parent_node_id",
        "earlier_ids",
        link,
        depth,
        "tree_depth",
        "tree_method",
        "state",
        "depends_on_missing",
    ]
    filters = [("root_record_id", "=", stats["reviewed_root"])] if reviewed else None
    turns = pq.read_table(folder / FILES[1], columns=columns, filters=filters).to_pylist()
    rows = {r["record_id"]: r for r in turns}
    rounds: dict[int, list[Row]] = defaultdict(list)
    for r in turns:
        if r[link]:
            rounds[r[link]].append(r)
    title = "C 类时间就近结果"
    note = "各轮仅在同根、同目标作者、严格更早的真实回复中选择。"
    if reviewed:
        title = "D 类同秒唯一候选与后续定层"
        focus = rows[reviewed]
        parent = rows[stats["reviewed_parent"]]
        if (
            rounds[1] != [focus]
            or focus[depth] != 1
            or focus["tree_method"] != SAME_TIME
            or focus["parent_member_ids"] != [parent["record_id"]]
            or focus["parent_node_id"] != parent["node_id"]
            or focus["created_time"] != parent["created_time"]
            or focus["tree_depth"] != parent["tree_depth"] + 1
        ):
            raise ValueError("Saved same-time link mismatch")
        note = (
            f"第 1 轮仅将 `{reviewed}` 接至 `{parent['record_id']}`，"
            f"两条均为 {focus['created_time']}。同秒关系为单例推定，无法判断实际先后。"
            "后续轮次仅在同根、同目标作者、严格更早的真实回复中选择。"
        )
    lines = [
        f"# 唐山打人事件 · {title}",
        "",
        f"本次确定 {stats['direct']:,} 条推定父关系，另有 {stats['downstream']} 条沿原父链定层。"
        f"{stats['new_linked']} 棵树接通，剩余 {stats['remaining_trees']} 棵树、"
        f"{stats['unplaced']} 条未定层回复。",
        "",
        f"{note}"
        "同一节点保留合格成员，多节点须层级均已知且最近时间唯一。不按正文改选。"
        "行号均为主表行，深度从根 0 开始。接通不代表已证实平台父关系。",
        "",
        "| 轮次 | 新增父关系 | 本轮定层（含下游） |",
        "| ---: | ---: | ---: |",
    ]
    depths = Counter(r[depth] for r in turns)
    for step in sorted(rounds):
        lines.append(f"| {step} | {len(rounds[step])} | {depths[step]} |")
    lines.extend(
        [
            "",
            "## 本批新增父关系",
            "",
            "| 根行 | 回复行 | 轮次 | 候选发言数 | 父成员行 | 间隔秒 | 深度 | 含占位 |",
            "| ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |",
        ]
    )
    for step in sorted(rounds):
        for r in sorted(rounds[step], key=lambda x: x["excel_row"]):
            refs = r["parent_member_ids"]
            same = r["record_id"] == reviewed
            candidates = refs if same else r["earlier_ids"]
            last = max(rows[i]["created_time"] for i in candidates)
            if (
                not refs
                or (not same and last >= r["created_time"])
                or last != rows[refs[-1]]["created_time"]
                or not set(refs) <= set(candidates)
                or any(rows[i]["node_id"] != r["parent_node_id"] for i in refs)
            ):
                raise ValueError("Saved parent does not match nearest candidate")
            delay = int((r["created_time"] - last).total_seconds())
            members = "、".join(str(rows[i]["excel_row"]) for i in refs)
            lines.append(
                f"| {rows[r['root_record_id']]['excel_row']} | {r['excel_row']} | {step} | "
                f"{len(candidates)} | {members} | {delay} | {r['tree_depth'] or '未定'} | "
                f"{'是' if r['depends_on_missing'] else '否'} |"
            )
    return "\n".join(lines) + "\n"
