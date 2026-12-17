"""Audit observable Tangshan context. No inferred edge is a verified parent link."""

# ruff: noqa: RUF001 -- Chinese punctuation in the report.

import hashlib
import json
import re
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from math import ceil
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
from openpyxl import load_workbook  # type: ignore[import-untyped]

Row = dict[str, Any]
COLUMNS = [
    "record_id",
    "level",
    "contentId",
    "content_type",
    "comment_id",
    "root_record_id",
    "is_placeholder",
    "author_id",
    "reply_to_author_id",
]
FILES = ("context.parquet", "post_coverage.parquet")
STATES = {
    "missing_target": "未记录被回复作者 ID",
    "no_match": "同根内未见该作者的其他记录",
    "later_only": "该作者只在之后出现",
    "uncertain_time": "同刻或时间缺失影响唯一性",
    "multiple": "多个更早候选",
    "single_root": "唯一更早候选为根评论",
    "single_reply": "唯一更早候选为另一条回复",
}


def posts(path: Path, wanted: dict[str, str]) -> dict[str, Row]:
    """Keep coordinates and diagnostics, not copies of post bodies."""
    result: dict[str, Row] = {}
    with closing(load_workbook(path, read_only=True, data_only=False)) as book:
        rows = book.active.iter_rows(max_col=5, values_only=True)
        if next(rows) != ("title", "id", "answerId", "type", "content"):
            raise ValueError("Unexpected post columns")
        for pos, (title, item, answer, kind, content) in enumerate(rows, 2):
            key = answer if kind == "answer" else item
            if key not in wanted:
                continue
            if key in result or wanted[key] != kind:
                raise ValueError("Duplicate post or wrong post type")
            body = content or ""
            result[key] = {
                "contentId": key,
                "content_type": kind,
                "sheet": book.active.title,
                "post_row": pos,
                "title_chars": len(title or ""),
                "has_title": bool((title or "").strip()),
                "body_chars": len(body),
                "has_body": bool(body.strip()),
                "at_excel_limit": len(body) >= 32767,
                "has_url": bool(re.search(r"(?i)https?://|www\.", body)),
                "has_entity": bool(re.search(r"&(?:#\d+|#[xX][\da-fA-F]+|[A-Za-z]\w*);", body)),
                "has_tag": bool(re.search(r"</?[a-zA-Z][^<>]*>", body)),
            }
    if result.keys() != wanted.keys():
        raise ValueError("Missing post")
    return result


def load_nodes(sources: dict[str, Path]) -> list[Row]:
    rows: list[Row] = pq.read_table(sources["comments"], columns=COLUMNS).to_pylist()
    ids = {r["record_id"]: r for r in rows}
    if len(ids) != len(rows) or not rows or any(not isinstance(i, str) or not i for i in ids):
        raise ValueError("Bad node IDs")
    if [r["record_id"] for r in rows if not r["is_placeholder"]] != pq.read_table(
        sources["eligible"]
    )["record_id"].to_pylist():
        raise ValueError("Eligibility mismatch")
    pending = set(ids)
    for level, time, author in (
        ("root", "created_time", "comment_author_id"),
        ("reply", "child_created_time", "child_author_id"),
    ):
        columns = ["record_id", "contentId", "comment_id", time, author]
        if level == "reply":
            columns.extend(["child_reply_to_author_id", "child_reply_to_author_name"])
        for src in pq.read_table(sources[level], columns=columns).to_pylist():
            rid = src["record_id"]
            r = ids[rid]
            if (
                rid not in pending
                or r["level"] != level
                or r["author_id"] != src[author]
                or r["reply_to_author_id"] != src.get("child_reply_to_author_id")
                or any(r[k] != src[k] for k in ("contentId", "comment_id"))
            ):
                raise ValueError("Node and source mismatch")
            pending.remove(rid)
            r["time"] = src[time]
            r["has_target_name"] = bool(src.get("child_reply_to_author_name"))
    if pending:
        raise ValueError("Missing source records")
    return rows


def classify(earlier: list[str], root: str, unknown: int, later: int) -> str:
    if len(earlier) > 1:
        return "multiple"
    if unknown:
        return "uncertain_time"
    if earlier:
        return "single_root" if earlier == [root] else "single_reply"
    return "later_only" if later else "no_match"


def validate_parent_rules(
    empty_target_is_root: bool,
    nonempty_target_replies_only: bool,
    use_unique_reply_parent: bool,
    prefer_first_level: bool = False,
    nearest_same_depth: bool = False,
    merge_same_parent: bool = False,
    nearest_known_depth: bool = False,
) -> None:
    if nearest_known_depth and not merge_same_parent:
        raise ValueError("--nearest-known-depth requires --merge-same-parent")
    if merge_same_parent and not nearest_same_depth:
        raise ValueError("--merge-same-parent requires --nearest-same-depth")
    if nearest_same_depth and not prefer_first_level:
        raise ValueError("--nearest-same-depth requires --prefer-first-level")
    if prefer_first_level and not use_unique_reply_parent:
        raise ValueError("--prefer-first-level requires --use-unique-reply-parent")
    if use_unique_reply_parent and not (empty_target_is_root and nonempty_target_replies_only):
        raise ValueError(
            "--use-unique-reply-parent requires --empty-target-is-root "
            "and --nonempty-target-replies-only"
        )


def _group_id(kind: str, parent: str, author: str) -> str:
    key = json.dumps([parent, author], separators=(",", ":"))
    return kind + ":" + hashlib.sha256(key.encode()).hexdigest()


def _add_tree_link(row: Row, nodes: dict[str, Row], prior: dict[str, Row]) -> None:
    """Keep record evidence intact. Only strict predecessors can supply parent text."""
    rid = row["record_id"]
    node_id = rid
    author = nodes[rid]["author_id"]
    parent = row["parent_record_id"]
    method = row["parent_method"]
    members = [parent] if parent else []
    depth = None
    if row["state"] == "root":
        depth = 0
    elif method == "direct_root":
        depth = 1
        if author:
            node_id = _group_id("first", parent, author)
    elif method == "inferred_unique_reply":
        parent = prior[members[0]]["node_id"]
        previous_depth = prior[members[0]]["tree_depth"]
        if previous_depth is not None:
            depth = previous_depth + 1
    elif row["state"] == "multiple":
        first = [i for i in row["earlier_ids"] if prior[i]["state"] == "direct_root"]
        if first:
            # Order members for display only. Never pick a representative as the parent.
            members = sorted(first, key=lambda i: (nodes[i]["time"], i))
            (parent,) = {prior[i]["node_id"] for i in members}
            method = "inferred_first_level"
            depth = 2
    row.update(
        node_id=node_id,
        parent_node_id=parent,
        parent_member_ids=members,
        tree_method=method,
        tree_depth=depth,
        parent_has_placeholder=(
            any(nodes[i]["is_placeholder"] for i in members) if members else None
        ),
    )


def _match_branches(rows: dict[str, Row], nodes: dict[str, Row]) -> None:
    """Freeze eligibility after first-level preference, then compare branches once."""
    by_depth: dict[int, list[Row]] = defaultdict(list)
    for row in rows.values():
        row.update(branch_count=None, branch_last_time=None)
        if row["state"] != "multiple" or row["parent_node_id"] is not None:
            continue
        depths = {rows[i]["tree_depth"] for i in row["earlier_ids"]}
        if len(depths) == 1 and None not in depths:
            by_depth[depths.pop()].append(row)

    # Process shallower groups first: their members may be parents of deeper candidates.
    for depth in sorted(by_depth):
        for row in by_depth[depth]:
            branches: dict[str, list[str]] = defaultdict(list)
            for i in row["earlier_ids"]:
                parents = {rows[p]["node_id"] for p in rows[i]["parent_member_ids"]}
                (parent,) = parents
                branches[parent].append(i)
            if len(branches) < 2:
                continue
            latest = {}
            for parent, ids in branches.items():
                ids.sort(key=lambda i: (nodes[i]["time"], i))
                latest[parent] = nodes[ids[-1]]["time"]
                if len(ids) > 1:
                    group = _group_id("branch", parent, nodes[ids[0]]["author_id"])
                    for i in ids:
                        rows[i]["node_id"] = group
            last = max(latest.values())
            row.update(branch_count=len(branches), branch_last_time=last)
            winners = [p for p, t in latest.items() if t == last]
            if len(winners) != 1:
                continue
            members = branches[winners[0]]
            row.update(
                tree_method="inferred_nearest_branch",
                parent_member_ids=members,
                parent_has_placeholder=any(nodes[i]["is_placeholder"] for i in members),
                tree_depth=depth + 1,
            )

    # Reconnect existing edges to merged nodes. Insertion order puts strict predecessors
    # first in each discussion. Never add later members to an earlier focal reply.
    for row in rows.values():
        members = row["parent_member_ids"]
        if members:
            (row["parent_node_id"],) = {rows[i]["node_id"] for i in members}
            if row["tree_depth"] is None:
                parent_depth = rows[members[0]]["tree_depth"]
                if parent_depth is not None:
                    row["tree_depth"] = parent_depth + 1


def _merge_same_parent(
    rows: dict[str, Row], nodes: dict[str, Row], *, refresh_only: bool = False
) -> None:
    """Group by known parent and author. A group need not be connected to the root."""
    # Within a thread all eligible predecessors have already been processed.
    # Use temporary keys so a later sibling never changes an earlier matching decision.
    groups: dict[tuple[str, str], str] = {}
    keys: dict[str, str] = {}
    for rid, row in rows.items():
        keys[rid] = row["node_id"]
        if not refresh_only:
            row["same_parent_reconnected"] = False
        if row["state"] in ("root", "direct_root"):
            continue
        candidates = row["earlier_ids"]
        if (
            not refresh_only
            and row["state"] == "multiple"
            and not row["parent_member_ids"]
            and len({keys[i] for i in candidates}) == 1
        ):
            row.update(
                tree_method="inferred_same_parent",
                parent_member_ids=sorted(candidates, key=lambda i: (nodes[i]["time"], i)),
                parent_has_placeholder=any(nodes[i]["is_placeholder"] for i in candidates),
            )
        members = row["parent_member_ids"]
        if not members:
            continue
        (parent_key,) = {keys[i] for i in members}
        author = nodes[rid]["author_id"]
        if author:
            keys[rid] = groups.setdefault((parent_key, author), rid)

    # Keep singleton record IDs. Hash groups only once the final parent IDs are known.
    sizes = Counter(keys.values())
    for rid, row in rows.items():
        members = row["parent_member_ids"]
        if not members or row["state"] == "direct_root":
            continue
        (parent,) = {rows[i]["node_id"] for i in members}
        row["parent_node_id"] = parent
        if sizes[keys[rid]] > 1:
            row["node_id"] = _group_id("branch", parent, nodes[rid]["author_id"])
        depth = rows[members[0]]["tree_depth"]
        if depth is not None and row["tree_depth"] is None:
            row["tree_depth"] = depth + 1
            if refresh_only:
                row["nearest_reconnected"] = row["tree_method"] != "inferred_nearest_known"
            else:
                row["same_parent_reconnected"] = row["tree_method"] != "inferred_same_parent"


def _match_known_depth(
    rows: dict[str, Row], nodes: dict[str, Row], *, include_single_node: bool = False
) -> None:
    """Compare the last eligible turns of distinct nodes, independently of interaction history."""
    # Keep depths and node IDs fixed until all decisions in this pass have been made.
    for row in rows.values():
        row.update(
            nearest_node_count=None,
            nearest_last_time=None,
            nearest_cross_depth=None,
            nearest_reconnected=False,
        )
        if row["state"] != "multiple" or row["parent_node_id"] is not None:
            continue
        ids = row["earlier_ids"]
        by_node: dict[str, list[str]] = defaultdict(list)
        for i in ids:
            by_node[rows[i]["node_id"]].append(i)
        if len(by_node) < 2:
            if include_single_node and by_node:
                # All earlier turns are now one node, even if its own path is incomplete.
                row.update(
                    tree_method="inferred_same_parent",
                    parent_member_ids=sorted(ids, key=lambda i: (nodes[i]["time"], i)),
                    parent_has_placeholder=any(nodes[i]["is_placeholder"] for i in ids),
                )
            continue
        depths = {rows[i]["tree_depth"] for i in ids}
        if None in depths or 1 in depths:
            continue
        latest = {key: max(nodes[i]["time"] for i in group) for key, group in by_node.items()}
        last = max(latest.values())
        row.update(
            nearest_node_count=len(by_node),
            nearest_last_time=last,
            nearest_cross_depth=len(depths) > 1,
        )
        winners = [key for key, t in latest.items() if t == last]
        if len(winners) == 1:
            members = sorted(by_node[winners[0]], key=lambda i: (nodes[i]["time"], i))
            row.update(
                tree_method="inferred_nearest_known",
                parent_member_ids=members,
                parent_has_placeholder=any(nodes[i]["is_placeholder"] for i in members),
            )
    _merge_same_parent(rows, nodes, refresh_only=True)


def resolve_thread(
    group: list[Row], nodes: dict[str, Row], *, initial_reply: str | None = None
) -> dict[str, Row]:
    """Extend the one-pass audit without mutating it or replacing any existing edge."""

    def order(row: Row) -> tuple[bool, datetime, bool, str]:
        rid = row["record_id"]
        # A reviewed edge fixes the dependency order within a timestamp, never the IDs.
        return row["level"] != "root", nodes[rid]["time"] or datetime.max, rid == initial_reply, rid

    rows = {}
    for original in sorted(group, key=order):
        row = original.copy()
        row["link_round"] = 0 if row["parent_node_id"] else None
        row["depth_round"] = 0 if row["tree_depth"] is not None else None
        rows[row["record_id"]] = row

    def mark_round(step: int) -> None:
        for row in rows.values():
            if row["link_round"] is None and row["parent_node_id"]:
                row["link_round"] = step
            if row["depth_round"] is None and row["tree_depth"] is not None:
                row["depth_round"] = step

    step = 0
    if initial_reply is not None:
        # Apply the supplied parent members and propagate existing paths before C resumes.
        step = 1
        _merge_same_parent(rows, nodes, refresh_only=True)
        mark_round(step)

    # Threads are independent. A successful round consumes at least one pending reply.
    pending = [r for r in rows.values() if r["state"] == "multiple" and not r["parent_node_id"]]
    while pending:
        step += 1
        _match_known_depth(rows, nodes, include_single_node=True)
        remaining = [r for r in pending if not r["parent_node_id"]]
        if len(remaining) == len(pending):
            break
        mark_round(step)
        pending = remaining
    return rows


def audit(
    nodes: list[Row],
    *,
    empty_target_is_root: bool = False,
    nonempty_target_replies_only: bool = False,
    use_unique_reply_parent: bool = False,
    prefer_first_level: bool = False,
    nearest_same_depth: bool = False,
    merge_same_parent: bool = False,
    nearest_known_depth: bool = False,
) -> list[Row]:
    """Compare same-discussion author matches; ties never establish temporal priority."""
    validate_parent_rules(
        empty_target_is_root,
        nonempty_target_replies_only,
        use_unique_reply_parent,
        prefer_first_level,
        nearest_same_depth,
        merge_same_parent,
        nearest_known_depth,
    )
    index = {r["record_id"]: r for r in nodes}
    by_author: dict[tuple[str, str], list[Row]] = defaultdict(list)
    threads: dict[str, list[Row]] = defaultdict(list)
    for r in nodes:
        root_id = r["root_record_id"]
        root = index[root_id]
        if (
            root["level"] != "root"
            or (r["record_id"] == root_id) != (r["level"] == "root")
            or any(r[k] != root[k] for k in ("contentId", "comment_id", "content_type"))
        ):
            raise ValueError("Bad discussion link")
        # Keep the root in the thread and in paths, excluding only its own turn from matches.
        if r["author_id"] and (not nonempty_target_replies_only or r["level"] == "reply"):
            by_author[root_id, r["author_id"]].append(r)
        threads[root_id].append(r)
    result: dict[str, Row] = {}
    for root_id, group in threads.items():
        root = index[root_id]
        for r in sorted(group, key=lambda n: n["time"] or datetime.max):
            rid = r["record_id"]
            target = r["reply_to_author_id"]
            earlier: list[str] = []
            tied = unknown = later = 0
            state = relation = "root"
            only_root = False
            if rid != root_id:
                only_root = bool(
                    r["time"]
                    and root["time"]
                    and root["time"] < r["time"]
                    and all(
                        n["time"] and n["time"] > r["time"]
                        for n in group
                        if n is not r and n is not root
                    )
                )
                if not target:
                    relation = "missing_target"
                    state = "direct_root" if empty_target_is_root else "missing_target"
                else:
                    if not root["author_id"]:
                        relation = "missing_root_author"
                    else:
                        relation = "root_author" if target == root["author_id"] else "other_author"
                    for other in by_author.get((root_id, target), []):
                        if other is r:
                            continue
                        if not r["time"] or not other["time"]:
                            unknown += 1
                        elif other["time"] == r["time"]:
                            tied += 1
                        elif other["time"] < r["time"]:
                            earlier.append(other["record_id"])
                        else:
                            later += 1
                    state = classify(earlier, root_id, unknown + tied, later)
            path: list[str] = []
            stop = state
            if state == "direct_root":
                path = [root_id]
                stop = "root"
            elif state in ("single_root", "single_reply"):
                prev = result[earlier[0]]
                path = [earlier[0], *prev["upstream_ids"]]
                stop = prev["stop"]
            result[rid] = {
                **{k: r[k] for k in COLUMNS if k not in ("author_id", "reply_to_author_id")},
                "root_placeholder": root["is_placeholder"],
                "author_missing": not r["author_id"],
                "time_missing": r["time"] is None,
                "has_target_name": r["has_target_name"],
                "target_relation": relation,
                "only_root_before": only_root,
                "earlier_ids": earlier,
                "same_time": tied,
                "unknown_time": unknown,
                "later": later,
                "state": state,
                "upstream_ids": path,
                "stop": stop,
                "upstream_placeholder": any(index[i]["is_placeholder"] for i in path),
            }
            if empty_target_is_root:
                result[rid]["confirmed_parent_id"] = root_id if state == "direct_root" else None
            if use_unique_reply_parent:
                # An unresolved ancestor does not invalidate the first hop.
                parent = result[rid]["confirmed_parent_id"]
                method = "direct_root" if parent is not None else None
                if state == "single_reply":
                    [parent] = earlier
                    method = "inferred_unique_reply"
                result[rid].update(
                    parent_record_id=parent,
                    parent_method=method,
                    parent_placeholder=index[parent]["is_placeholder"] if parent else None,
                )
            if prefer_first_level:
                _add_tree_link(result[rid], index, result)
    if nearest_same_depth:
        _match_branches(result, index)
    if merge_same_parent:
        _merge_same_parent(result, index)
    if nearest_known_depth:
        _match_known_depth(result, index)
    return [result[n["record_id"]] for n in nodes]


def post_stats(group: list[Row]) -> Row:
    lengths = sorted(p["body_chars"] for p in group if p["has_body"])
    return {
        "posts": len(group),
        "blank_title": sum(not p["has_title"] for p in group),
        "blank_body": len(group) - len(lengths),
        "p50": lengths[ceil(0.5 * len(lengths)) - 1] if lengths else None,
        "p95": lengths[ceil(0.95 * len(lengths)) - 1] if lengths else None,
        "max": max(lengths, default=None),
        **{f"over_{n}": sum(x > n for x in lengths) for n in (2000, 5000)},
        **{
            key: sum(p[key] for p in group)
            for key in ("at_excel_limit", "has_url", "has_entity", "has_tag")
        },
    }


def summarize(rows: list[Row], by_post: dict[str, Row]) -> Row:
    replies = [r for r in rows if r["level"] == "reply"]
    singles = [r for r in replies if r["state"] in ("single_reply", "single_root")]
    complete = [r for r in replies if r["stop"] == "root"]
    missing = [r for r in replies if r["target_relation"] == "missing_target"]
    partial = [r for r in singles if r["stop"] != "root"]
    stats: Row = {
        "nodes": len(rows),
        "roots": len(rows) - len(replies),
        "replies": len(replies),
        "threads": len({r["root_record_id"] for r in replies}),
        "threads_other": len(
            {r["root_record_id"] for r in replies if r["target_relation"] == "other_author"}
        ),
        "root_placeholder": sum(r["root_placeholder"] for r in replies),
        "blank_title": sum(not by_post[r["contentId"]]["has_title"] for r in rows),
        "blank_body": sum(not by_post[r["contentId"]]["has_body"] for r in rows),
        "long_body": sum(by_post[r["contentId"]]["body_chars"] > 2000 for r in rows),
        "time_missing": sum(r["time_missing"] for r in rows),
        "author_missing": sum(r["author_missing"] for r in rows),
        "relation": dict(Counter(r["target_relation"] for r in replies)),
        "state": dict(Counter(r["state"] for r in replies)),
        "name_only": sum(r["has_target_name"] for r in missing),
        "missing_only_root_before": sum(r["only_root_before"] for r in missing),
        "tied": sum(r["same_time"] > 0 for r in replies),
        "unknown": sum(r["unknown_time"] > 0 for r in replies),
        "single": len(singles),
        "reached": len(complete),
        "partial": len(partial),
        "depths_to_root": dict(Counter(str(len(r["upstream_ids"])) for r in complete)),
        "partial_stop": dict(Counter(r["stop"] for r in partial)),
        "via_placeholder": sum(r["upstream_placeholder"] for r in replies),
        "complete_text": sum(not r["upstream_placeholder"] for r in complete),
        "complete_with_post": sum(
            not r["upstream_placeholder"] and by_post[r["contentId"]]["has_body"] for r in complete
        ),
    }
    if rows and "confirmed_parent_id" in rows[0]:
        direct = [r for r in replies if r["confirmed_parent_id"] is not None]
        stats.update(
            confirmed=len(direct),
            inferred_reached=len(complete) - len(direct),
            direct_blank_root=sum(r["root_placeholder"] for r in direct),
            direct_threads=len({r["root_record_id"] for r in direct}),
            unresolved=len(replies) - len(direct) - len(singles),
        )
    if rows and "parent_record_id" in rows[0]:
        stats.update(
            assigned=sum(r["parent_record_id"] is not None for r in replies),
            inferred_parent=sum(r["parent_method"] == "inferred_unique_reply" for r in replies),
            parent_placeholder=sum(r["parent_placeholder"] is True for r in replies),
        )
    if rows and "parent_node_id" in rows[0]:
        preferred = [r for r in replies if r["tree_method"] == "inferred_first_level"]
        assigned = sum(r["parent_node_id"] is not None for r in replies)
        stats.update(
            first_preferred=len(preferred),
            first_merged=sum(len(r["parent_member_ids"]) > 1 for r in preferred),
            first_only=sum(len(r["parent_member_ids"]) == len(r["earlier_ids"]) for r in preferred),
            first_time_flag=sum(bool(r["same_time"] or r["unknown_time"]) for r in preferred),
            tree_assigned=assigned,
            tree_unresolved=len(replies) - assigned,
            tree_multiple=sum(
                r["state"] == "multiple" and r["parent_node_id"] is None for r in replies
            ),
            tree_reached=sum(r["tree_depth"] is not None for r in replies),
            tree_second=sum(r["tree_depth"] == 2 for r in replies),
        )
    if rows and "branch_count" in rows[0]:
        compared = [r for r in replies if r["branch_count"] is not None]
        selected = [r for r in compared if r["tree_method"] == "inferred_nearest_branch"]
        stats.update(
            branch_compared=len(compared),
            branch_selected=len(selected),
            branch_tied=len(compared) - len(selected),
            branch_merged=sum(len(r["earlier_ids"]) > r["branch_count"] for r in compared),
            branch_selected_merged=sum(len(r["parent_member_ids"]) > 1 for r in selected),
            branch_child_depths=dict(Counter(str(r["tree_depth"]) for r in selected)),
        )
    if rows and "same_parent_reconnected" in rows[0]:
        same = [r for r in replies if r["tree_method"] == "inferred_same_parent"]
        stats.update(
            same_parent_selected=len(same),
            same_parent_reached=sum(r["tree_depth"] is not None for r in same),
            same_parent_reconnected=sum(r["same_parent_reconnected"] for r in replies),
            tree_depths=dict(
                Counter(str(r["tree_depth"]) for r in replies if r["tree_depth"] is not None)
            ),
        )
    if rows and "nearest_node_count" in rows[0]:
        compared = [r for r in replies if r["nearest_node_count"] is not None]
        selected = [r for r in compared if r["tree_method"] == "inferred_nearest_known"]
        stats.update(
            nearest_compared=len(compared),
            nearest_selected=len(selected),
            nearest_cross_selected=sum(r["nearest_cross_depth"] for r in selected),
            nearest_same_selected=sum(not r["nearest_cross_depth"] for r in selected),
            nearest_tied=len(compared) - len(selected),
            nearest_reconnected=sum(r["nearest_reconnected"] for r in replies),
        )
    return stats


def export(
    sources: dict[str, Path],
    folder: Path,
    *,
    empty_target_is_root: bool = False,
    nonempty_target_replies_only: bool = False,
    use_unique_reply_parent: bool = False,
    prefer_first_level: bool = False,
    nearest_same_depth: bool = False,
    merge_same_parent: bool = False,
    nearest_known_depth: bool = False,
) -> Row:
    nodes = load_nodes(sources)
    by_post = posts(sources["posts"], {r["contentId"]: r["content_type"] for r in nodes})
    if any(by_post[r["contentId"]]["content_type"] != r["content_type"] for r in nodes):
        raise ValueError("Inconsistent post type")
    rows = audit(
        nodes,
        empty_target_is_root=empty_target_is_root,
        nonempty_target_replies_only=nonempty_target_replies_only,
        use_unique_reply_parent=use_unique_reply_parent,
        prefer_first_level=prefer_first_level,
        nearest_same_depth=nearest_same_depth,
        merge_same_parent=merge_same_parent,
        nearest_known_depth=nearest_known_depth,
    )
    if nonempty_target_replies_only and any(r["root_record_id"] in r["earlier_ids"] for r in rows):
        raise ValueError("Unexpected root among reply candidates")
    table = pa.Table.from_pylist(rows)
    if empty_target_is_root:
        key = "confirmed_parent_id"
        table = table.set_column(table.column_names.index(key), key, table[key].cast(pa.string()))
    if use_unique_reply_parent:
        for key in ("parent_record_id", "parent_method", "parent_placeholder"):
            dtype = pa.bool_() if key == "parent_placeholder" else pa.string()
            table = table.set_column(table.column_names.index(key), key, table[key].cast(dtype))
    if prefer_first_level:
        for key, dtype in (
            ("parent_node_id", pa.string()),
            ("tree_method", pa.string()),
            ("tree_depth", pa.int64()),
            ("parent_has_placeholder", pa.bool_()),
        ):
            table = table.set_column(table.column_names.index(key), key, table[key].cast(dtype))
    if nearest_same_depth:
        for key, dtype in (("branch_count", pa.int64()), ("branch_last_time", pa.timestamp("us"))):
            table = table.set_column(table.column_names.index(key), key, table[key].cast(dtype))
    if nearest_known_depth:
        for key, dtype in (
            ("nearest_node_count", pa.int64()),
            ("nearest_last_time", pa.timestamp("us")),
            ("nearest_cross_depth", pa.bool_()),
        ):
            table = table.set_column(table.column_names.index(key), key, table[key].cast(dtype))
    lists = ["earlier_ids", "upstream_ids"]
    if prefer_first_level:
        lists.append("parent_member_ids")
    for key in lists:
        table = table.set_column(
            table.column_names.index(key),
            key,
            pa.array([r[key] for r in rows], type=pa.list_(pa.string())),
        )
    post_rows = list(by_post.values())
    for name, data in zip(FILES, (table, pa.Table.from_pylist(post_rows)), strict=True):
        path = folder / name
        pq.write_table(data, path)
        if not pq.read_table(path).equals(data):
            raise ValueError("Context readback mismatch")
    stats = {
        k: post_stats([p for p in post_rows if k == "all" or p["content_type"] == k])
        for k in ("answer", "article", "zvideo", "all")
    }
    summary: Row = {
        "posts": stats,
        "all": summarize(rows, by_post),
        "eligible": summarize([r for r in rows if not r["is_placeholder"]], by_post),
    }
    if empty_target_is_root:
        summary["empty_target_is_root"] = True
    if nonempty_target_replies_only:
        summary["nonempty_target_replies_only"] = True
    if use_unique_reply_parent:
        summary["use_unique_reply_parent"] = True
    if prefer_first_level:
        summary["prefer_first_level"] = True
    if nearest_same_depth:
        summary["nearest_same_depth"] = True
    if merge_same_parent:
        summary["merge_same_parent"] = True
    if nearest_known_depth:
        summary["nearest_known_depth"] = True
    return summary


def markdown(stats: Row) -> str:
    """Keep the report free of user-identifying text."""
    all_rows, eligible = stats["all"], stats["eligible"]
    current = stats.get("empty_target_is_root", False)
    replies_only = stats.get("nonempty_target_replies_only", False)
    adopted = stats.get("use_unique_reply_parent", False)
    tree = stats.get("prefer_first_level", False)
    nearest = stats.get("nearest_same_depth", False)
    lines = [
        "# 唐山打人事件 · 标注上下文可恢复性",
        "",
        "按焦点记录各计一次。非占位列只限制焦点，回溯时保留全部节点。"
        + (
            "按用户确认的唐山规则，回复的被回复作者 ID 为空时，直接父评论为根评论。"
            "其余父评论匹配均为推断。"
            if current
            else "所有候选均依据当前导出记录推断，尚未证实具体的直接父评论。"
        ),
        "",
        "## 原帖文本",
        "",
        "只计有评论的原帖，每帖一次。正文长度按原字段 Unicode 码点计，"
        "分位数对非空白正文按最近秩计算。2,000 和 5,000 字符仅用于描述长度。",
        "",
        "| 类型 | 原帖 | 标题空 | 正文空 | P50 | P95 | 最长 | >2,000 | >5,000 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, label in (
        ("answer", "回答"),
        ("article", "文章"),
        ("zvideo", "视频"),
        ("all", "合计"),
    ):
        p = stats["posts"][key]
        names = (
            "posts",
            "blank_title",
            "blank_body",
            "p50",
            "p95",
            "max",
            "over_2000",
            "over_5000",
        )
        values = ["—" if p[k] is None else f"{p[k]:,}" for k in names]
        lines.append(f"| {label} | " + " | ".join(values) + " |")
    p = stats["posts"]["all"]
    lines += [
        "",
        f"正文含网址前缀 {p['has_url']:,} 条，含实体写法 {p['has_entity']:,} 条，"
        f"含标签样式 {p['has_tag']:,} 条，长度达到 32,767 的有 {p['at_excel_limit']:,} 条。"
        "这些特征可重叠。视频文字只代表导出字段。非空无法保证全文完整。",
        "",
        "## 焦点与根讨论",
    ]

    def section(items: dict[str, str], field: str = "") -> None:
        lines.extend(["", "| 项目 | 全量 | 非占位 |", "| --- | ---: | ---: |"])
        a, b = (s.get(field, {}) if field else s for s in (all_rows, eligible))
        for key, label in items.items():
            lines.append(f"| {label} | {a.get(key, 0):,} | {b.get(key, 0):,} |")

    section(
        {
            "nodes": "全部焦点",
            "roots": "根评论",
            "replies": "回复",
            "threads": "这些回复涉及的根讨论数",
            "threads_other": "其中至少一次指向其他作者的根讨论数",
            "blank_title": "所属原帖标题空",
            "blank_body": "所属原帖正文空",
            "long_body": "所属原帖正文超过 2,000 字符",
            "root_placeholder": "根评论为占位的回复",
            "time_missing": "焦点时间缺失",
            "author_missing": "焦点作者 ID 缺失",
        }
    )
    if tree:
        lines += [
            "",
            "## 评论树的节点匹配结果" if nearest else "## 评论树的一级节点优先结果",
            "",
            "同一根下同一已知作者的一级回复合并成一个节点。存在多个更早候选时，"
            "优先关联被回复作者的一级节点。只采用严格早于焦点的成员，保留同刻及时间不明标记。"
            "按回复记录计数。合并、时间标记等分项有重叠。",
        ]
        if nearest:
            timing_note = "本轮新恢复的层级不触发第二轮选择。以下均为研究推定。"
            if stats.get("nearest_known_depth"):
                timing_note = "此处统计同父合并前的首次比较。"
            elif stats.get("merge_same_parent"):
                timing_note = "仅做一轮时间选择。以下均为研究推定。"
            lines += [
                "",
                "在一级优先后，仅比较候选层级均已知、同层且分属不同父节点的回复。"
                "每个分支取焦点之前的最后发言时间。跨分支最近时间并列时保留歧义。" + timing_note,
            ]
            section(
                {
                    "branch_compared": "同层不同父节点，参与比较",
                    "branch_merged": "其中至少一个分支有多条候选",
                    "branch_selected": "按时间推定父节点",
                    "branch_selected_merged": "其中选中的父节点含多条发言",
                    "branch_tied": "最近时间跨分支并列，未选定",
                }
            )
            levels = sorted(all_rows["branch_child_depths"], key=int)
            if levels:
                section({d: f"本轮时间匹配新增 {d} 级回复" for d in levels}, "branch_child_depths")
        if stats.get("merge_same_parent"):
            lines += [
                "",
                "同一已知作者在同一已知父节点下的发言合为一个节点。"
                "全部严格更早的候选归入同一节点时，采用该节点作为推定父节点。"
                "上游中断时只保留关联，层级留空。下游接通单列。",
            ]
            section(
                {
                    "same_parent_selected": "同父合并新增父节点关联",
                    "same_parent_reached": "其中可沿父节点到根",
                    "same_parent_reconnected": "另有原已选父的下游回复接通至根",
                }
            )
            if stats.get("nearest_known_depth"):
                lines += [
                    "",
                    "同父合并后，仍有多个候选节点且候选层级均已知时，"
                    "按焦点之前最后发言的时间选择唯一最近节点。既往互动不改变选择。"
                    "仅按合并完成时的层级比较一次，跨节点最近时间并列时留空。",
                ]
                section(
                    {
                        "nearest_compared": "同父合并后参与时间比较",
                        "nearest_selected": "本轮新增推定父节点",
                        "nearest_cross_selected": "其中候选跨层",
                        "nearest_same_selected": "其中候选同层",
                        "nearest_tied": "最近时间跨节点并列",
                        "nearest_reconnected": "另有原已选父的回复接通至根",
                    }
                )
            levels = sorted(all_rows["tree_depths"], key=int)
            if levels:
                section({d: f"累计 {d} 级回复" for d in levels}, "tree_depths")
        section(
            {
                "first_preferred": "多候选中新增一级父节点关联",
                "first_only": "其中全部候选均为一级",
                "first_merged": "其中有多个一级成员",
                "first_time_flag": "其中另有同刻或时间不明记录",
                "tree_second": "推定二级回复总数（含原唯一匹配）",
                "tree_assigned": "已有父节点（含直接到根和推定）",
                "tree_reached": "可沿父节点回到根",
                "tree_unresolved": "仍无父节点",
                "tree_multiple": "其中仍有多个候选",
            }
        )
    if adopted:
        lines += [
            "",
            "## 合并及优先选择前的直接父记录" if tree else "## 研究采用的直接父评论",
            "",
            "被回复作者 ID 为空时直接到根。非空时，若同根内该作者只有一条严格更早的其他回复，"
            "且无同刻或时间不明的干扰，就采用该回复作为推定父评论。"
            "即使上游中断，仍保留已识别的直接父评论。",
            "",
            "parent_record_id 记录两种规则采用的父记录，parent_method 区分判定方式。"
            "confirmed_parent_id 仅记录空 ID 直接到根的关系。推定受已抓取记录范围限制。",
        ]
        section(
            {
                "confirmed": "空 ID 直接到根",
                "inferred_parent": "唯一匹配，推定为父评论",
                "unresolved": "未能识别直接父评论",
            }
        )
        section(
            {
                "assigned": "已有直接父评论（含推定）",
                "parent_placeholder": "其中直接父评论正文占位",
                "direct_threads": "一级回复涉及的根讨论数",
                "direct_blank_root": "一级回复中根评论正文占位",
            }
        )
    elif current:
        lines += [
            "",
            "## 直接父评论的证据",
            "",
            "仅依据回复记录的 child_reply_to_author_id 是否为空判断一级回复。"
            "保留原字段，confirmed_parent_id 只填入已确认的根记录 ID。"
            "被回复作者 ID 有值的记录仍按作者与时间找候选。",
        ]
        section(
            {
                "confirmed": "一级回复，父评论确定为根评论",
                "single": "直接父评论只有推断候选一条",
                "unresolved": "直接父评论无唯一候选",
            }
        )
        section(
            {
                "direct_threads": "一级回复涉及的根讨论数",
                "direct_blank_root": "一级回复中根评论正文占位",
            }
        )
    lines += [
        "",
        "## 被回复作者与根作者",
        "",
        "以下均按回复计。被回复作者 ID 非空时排除根评论，保留根作者在同一讨论中的其他回复。"
        if replies_only
        else "以下均按回复计。作者相同也可能回应其后续发言。",
    ]
    section(
        {
            "root_author": "与根作者相同",
            "other_author": "与根作者不同",
            "missing_root_author": "有被回复作者但根作者 ID 缺失",
            "missing_target": "被回复作者 ID 缺失",
        },
        "relation",
    )
    lines += [
        "",
        "## 父评论已确定与候选情况" if current else "## 直接父评论候选",
        "",
        (
            "在同一根讨论内按被回复作者 ID 查找严格早于焦点的其他回复。"
            if replies_only
            else "在同一根讨论内按被回复作者 ID 查找严格早于焦点的发言，排除自身。"
        )
        + "同刻和未知时间不打破并列。已找到多个更早候选时归入多候选。"
        + (
            "本表保留选择父节点前的候选状态。时间就近的适用范围见上文的节点匹配结果。"
            if stats.get("nearest_known_depth")
            else "本表保留选择父节点前的候选状态。时间就近仅用于上文的同层分支比较。"
            if nearest
            else "不以昵称、行序或时间最近代替证据。"
        ),
    ]
    states = dict(STATES)
    if adopted:
        states["single_reply"] = "唯一匹配，已采用为推定父评论"
    if replies_only:
        del states["single_root"]
        states["no_match"] = "同根内未见该作者的其他回复"
        states["later_only"] = "该作者的其他回复均晚于焦点"
    if current:
        del states["missing_target"]
        states = {"direct_root": "一级回复，按空 ID 规则确定", **states}
    section(states, "state")
    lines += ["", "下表为交叉检查，不能与上表相加。"]
    section(
        {
            "name_only": "缺被回复作者 ID 但有展示名",
            "missing_only_root_before": "缺被回复作者 ID 且此前只见根评论，无同刻其他回复",
            "tied": "同作者存在同刻记录",
            "unknown": "同作者时间不可比较",
        }
    )
    lines += [
        "",
        "## 优先选择前的记录路径" if tree else ("## 上游回溯路径" if adopted else "## 上游候选链"),
        "",
        (
            "一级回复直接到根。其余按唯一候选逐级回溯，遇到缺失或歧义停止。"
            "只要路径中存在推断，就不能当作已证实的整条链。"
            if current
            else "从焦点沿唯一候选逐级回溯，遇到缺失、歧义即停止。到根只表示候选链在导出表中连通。"
        ),
    ]
    section(
        {
            **(
                {
                    "confirmed": "直接到根，按用户规则确定",
                    "inferred_reached": "可到根，路径中含推断",
                    "reached": "合计可到根（确定及含推断）",
                }
                if current
                else {"single": "第一步有唯一候选", "reached": "沿唯一候选到根（含一步到根）"}
            ),
            "partial": "有唯一候选但回溯中断",
            "via_placeholder": "回溯中遇到占位节点",
            "complete_text": "到根且所有上游节点均非占位",
            "complete_with_post": "其中原帖正文也非空",
        }
    )
    depths = sorted(set(all_rows["depths_to_root"]), key=int)
    if depths:
        section({d: f"{d} 步到根" for d in depths}, "depths_to_root")
    if all_rows["partial_stop"]:
        section(
            {k: f"中断于{v}" for k, v in states.items() if k in all_rows["partial_stop"]},
            "partial_stop",
        )
    guidance = "候选链供核查，未经确认不放入已证实父评论字段。"
    if tree:
        guidance = (
            "按 parent_node_id 和 tree_method 取树关系。按 parent_member_ids 的顺序回查"
            "该步可用的原始发言，跳过占位正文。不要把同一节点后发的评论带入焦点语境。"
        )
    elif adopted:
        guidance = "按 parent_record_id 取直接父评论，保留推定标记。父 ID 为空时只提供已知背景。"
    lines += [
        "",
        "## 标注使用建议",
        "",
        "人工和模型共用焦点、原帖、根讨论及同版事件背景。标明正文缺失和占位。"
        + guidance
        + "证据取自焦点评论。同根背景不代表作者评价对象。",
        "",
        "逐条核查时以 context.parquet 的 record_id 回查清洗表和分层来源表，"
        "以 contentId 连接 post_coverage.parquet 的工作表和原帖行号。"
        + ("树关系为部分恢复，未抽样或标注。" if tree else "未建正式树、抽样或标注。"),
        "",
    ]
    return "\n".join(lines)
