from datetime import datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from openpyxl import Workbook

from opinion_morality.comment_trees import build_thread
from opinion_morality.ts_context import (
    COLUMNS,
    audit,
    export,
    markdown,
    post_stats,
    posts,
    resolve_thread,
    summarize,
)


def node(i, author, second, target=None, root="r", blank=False):
    return dict(
        record_id=i,
        author_id=author,
        reply_to_author_id=target,
        level="root" if i == root else "reply",
        root_record_id=root,
        comment_id=root,
        contentId="01",
        content_type="answer",
        is_placeholder=blank,
        time=datetime(2022, 6, 1, 0, 0, second) if second is not None else None,
        has_target_name=False,
    )


def test_candidates_are_scoped_and_not_resolved_by_recency():
    rows = [
        node("r", "x", 0),
        node("1", "a", 1, "x", blank=True),
        node("2", "b", 2, "a"),
        node("3", "x", 3, "b"),
        node("4", "x", 4, "x"),
        node("5", "c", 5),
        node("6", "d", 6, "c"),
        node("z", "x", 0, root="z"),
    ]
    records = audit(rows[::-1])
    by_id = {r["record_id"]: r for r in records}
    assert by_id["1"]["only_root_before"] and by_id["1"]["state"] == "single_root"
    assert by_id["1"]["later"] == 2
    assert by_id["3"]["upstream_ids"] == ["2", "1", "r"]
    assert by_id["3"]["upstream_placeholder"]
    assert by_id["4"]["state"] == "multiple" and set(by_id["4"]["earlier_ids"]) == {"r", "3"}
    assert by_id["6"]["stop"] == "missing_target" and by_id["6"]["upstream_ids"] == ["5"]
    stats = summarize(records, {"01": dict(has_title=True, has_body=True, body_chars=100)})
    assert stats["single"] == 4 and stats["partial"] == 1 and stats["complete_text"] == 1


def test_ties_missing_and_unordered():
    rows = [
        node("r", None, 0),
        node("1", "a", 1, "x"),
        node("2", "b", 2, "b"),
        node("3", "x", 3, "b"),
        node("4", "b", 3, "x"),
        node("5", "c", 4, "d"),
        node("6", "d", None),
    ]
    info = audit(rows)
    assert [r["state"] for r in info[1:]] == [
        "later_only",
        "later_only",
        "uncertain_time",
        "uncertain_time",
        "uncertain_time",
        "missing_target",
    ]
    assert info[3]["same_time"] == 1 and info[3]["upstream_ids"] == []
    assert info[5]["unknown_time"] == 1 and info[5]["target_relation"] == "missing_root_author"
    assert audit([node("r", "x", 0), node("1", "b", 1, "b")])[1]["state"] == "no_match"
    with pytest.raises(ValueError, match="discussion"):
        audit([rows[0], rows[1] | {"contentId": "2"}])


def test_confirmed_root_only_for_empty_target_on_reply():
    nodes = [
        node("r", "a", 0, blank=True),
        node("early", "a", 1, "a"),
        node("top", "b", 2) | {"has_target_name": True},
        node("nested", None, 3, "b"),
        node("unknown", None, 4, "a"),
        node("missing", None, None),
    ]
    rows = audit(nodes[::-1], empty_target_is_root=True)
    r = {row["record_id"]: row for row in rows}
    assert {k for k, v in r.items() if v["confirmed_parent_id"]} == {"top", "missing"}
    assert r["top"]["confirmed_parent_id"] == "r" and r["top"]["state"] == "direct_root"
    assert r["nested"]["upstream_ids"] == ["top", "r"] and r["nested"]["stop"] == "root"
    assert r["nested"]["upstream_placeholder"] and r["unknown"]["state"] == "multiple"
    assert r["early"]["state"] == "single_root"
    stats = summarize(rows, {"01": dict(has_title=True, has_body=True, body_chars=1)})
    assert stats["confirmed"] == stats["inferred_reached"] == 2
    assert stats["name_only"] == 1 and stats["unresolved"] == 1 and stats["complete_text"] == 0


def test_nonempty_target_excludes_root_but_keeps_replies_by_root_author():
    nodes = [
        node("r", "a", 0),
        node("top", "b", 1),
        node("again", "a", 2, "b", blank=True),
        node("child", "c", 3, "a"),
        node("below", "d", 4, "c"),
        node("self", "a", 5, "a"),
        node("many", "e", 6, "a"),
        node("z", "a", 0, root="z"),
        node("only", "f", 1, "a", root="z"),
        node("stops", "g", 2, "f", root="z"),
    ]
    legacy = audit(nodes, empty_target_is_root=True)
    assert legacy[3]["state"] == "multiple" and legacy[8]["state"] == "single_root"
    rows = audit(nodes[::-1], empty_target_is_root=True, nonempty_target_replies_only=True)
    r = {row["record_id"]: row for row in rows}
    assert r["top"]["confirmed_parent_id"] == "r"
    assert all(not row["confirmed_parent_id"] for row in rows if row["record_id"] != "top")
    assert r["child"]["target_relation"] == "root_author"
    assert r["child"]["earlier_ids"] == r["self"]["earlier_ids"] == ["again"]
    assert r["below"]["upstream_ids"] == ["child", "again", "top", "r"]
    assert r["below"]["upstream_placeholder"] and r["below"]["stop"] == "root"
    assert r["many"]["state"] == "multiple" and set(r["many"]["earlier_ids"]) == {"again", "self"}
    assert r["only"]["only_root_before"] and r["only"]["state"] == "no_match"
    assert r["stops"]["stop"] == "no_match" and r["stops"]["upstream_ids"] == ["only"]


@pytest.mark.parametrize("second", [None, 2, 3])
def test_root_time_never_counts_as_reply_time(second):
    nodes = [node("r", "a", second), node("x", "b", 2, "a")]
    opts = dict(empty_target_is_root=True, nonempty_target_replies_only=True)
    r = audit(nodes, **opts)[1]
    assert r["state"] == "no_match" and r["same_time"] == r["unknown_time"] == r["later"] == 0
    r = audit([*nodes, node("other", "a", second)], **opts)[1]
    assert r["state"] == ("later_only" if second == 3 else "uncertain_time")


def test_apply_unique_reply_parent_preserves_basis_and_unresolved_paths():
    nodes = [
        node("r", "a", 0),
        node("first", "a", 1, "missing", blank=True),
        node("next", "b", 2, "a"),
        node("more", "a", 3),
        node("ambiguous", "c", 4, "a"),
        node("tied", "d", 5, "b"),
        node("same", "b", 5),
        node("unknown", "e", None, "a"),
        node("nested", "f", 6, "c"),
    ]
    opts = dict(empty_target_is_root=True, nonempty_target_replies_only=True)
    before = audit(nodes, **opts)
    rows = audit(nodes, use_unique_reply_parent=True, **opts)
    for prev, current in zip(before, rows, strict=True):
        assert {k: current[k] for k in prev} == prev
    r = {row["record_id"]: row for row in rows}
    assert r["more"]["parent_record_id"] == r["more"]["confirmed_parent_id"] == "r"
    assert r["more"]["parent_method"] == "direct_root"
    assert r["next"]["parent_record_id"] == "first" and r["next"]["confirmed_parent_id"] is None
    assert r["next"]["parent_method"] == "inferred_unique_reply"
    assert r["next"]["parent_placeholder"] and r["next"]["stop"] == "no_match"
    assert r["nested"]["parent_record_id"] == "ambiguous" and r["nested"]["stop"] == "multiple"
    assert r["tied"]["earlier_ids"] == ["next"] and r["tied"]["state"] == "uncertain_time"
    for key in ("r", "first", "ambiguous", "tied", "unknown"):
        assert r[key]["parent_record_id"] is r[key]["parent_method"] is None
        assert r[key]["parent_placeholder"] is None
    with pytest.raises(ValueError, match="requires"):
        audit(nodes, use_unique_reply_parent=True)


def test_first_level_precedence_groups_only_prior_members_under_same_root():
    rows = [
        node("r", "a", 0),
        node("b1", "b", 1),
        node("c", "c", 2, "b"),
        node("b2", "b", 3, "c"),
        node("prefer", "d", 4, "b"),
        node("b3", "b", 5, blank=True),
        node("merge", "d", 6, "b"),
        node("b4", "b", 6),
        node("b5", "b", 7),
        node("other", "b", 1, root="z"),
        node("z", "a", 0, root="z"),
        node("x", None, 2),
        node("y", None, 2),
        node("below", "e", 7, "d"),
        node("chain", "f", 8, "e"),
        node("child", "g", 8, "f"),
        node("level3", "h", 7, "c"),
        node("f1", "i", 5),
        node("f2", "i", 1),
        node("only", "j", 6, "i"),
        node("continue", "k", 9, "j"),
        node("ambiguous", "l", 5, "i"),
    ]
    opts = dict(
        empty_target_is_root=True, nonempty_target_replies_only=True, use_unique_reply_parent=True
    )
    with pytest.raises(ValueError, match="requires"):
        audit(rows, prefer_first_level=True)
    base = audit(rows[::-1], **opts)
    new = audit(rows[::-1], prefer_first_level=True, **opts)
    for prev, current in zip(base, new, strict=True):
        assert {k: current[k] for k in prev} == prev
    r = {row["record_id"]: row for row in new}
    b = r["b1"]["node_id"]
    assert b == r["b3"]["node_id"] == r["b4"]["node_id"] == r["b5"]["node_id"]
    assert b not in {r["other"]["node_id"], r["b2"]["node_id"], r["c"]["node_id"]}
    assert r["x"]["node_id"] != r["y"]["node_id"]
    assert r["c"]["parent_node_id"] == r["prefer"]["parent_node_id"] == b
    assert r["prefer"]["parent_member_ids"] == r["c"]["parent_member_ids"] == ["b1"]
    assert not r["prefer"]["parent_has_placeholder"]
    assert r["merge"]["same_time"] == 1 and r["merge"]["parent_has_placeholder"]
    assert r["merge"]["parent_member_ids"] == ["b1", "b3"]
    assert r["merge"]["parent_record_id"] is None and r["merge"]["tree_depth"] == 2
    assert r["merge"]["tree_method"] == "inferred_first_level"
    assert r["only"]["parent_member_ids"] == ["f2", "f1"]
    assert r["continue"]["tree_depth"] == r["level3"]["tree_depth"] == 3
    assert r["below"]["parent_node_id"] is None and r["below"]["state"] == "multiple"
    assert r["child"]["tree_depth"] is None and r["chain"]["parent_node_id"] == "below"
    assert r["ambiguous"]["state"] == "uncertain_time"
    assert r["ambiguous"]["parent_member_ids"] == []
    stats = summarize(new, {"01": dict(has_title=True, has_body=True, body_chars=4)})
    assert stats["first_preferred"] == 3 and stats["first_time_flag"] == 1
    assert stats["first_merged"] == 2 and stats["first_only"] == stats["tree_multiple"] == 1
    assert stats["tree_assigned"] == stats["assigned"] + 3


BRANCH_RULES = dict(
    empty_target_is_root=True,
    nonempty_target_replies_only=True,
    use_unique_reply_parent=True,
    prefer_first_level=True,
    nearest_same_depth=True,
)


def test_nearest_branch_uses_last_prior_member_and_preserves_history():
    nodes = [
        node("r", "a", 0),
        node("left", "b", 1),
        node("right", "c", 2),
        node("older", "a", 3, "b"),
        node("initial", "d", 4, "a"),
        node("other", "a", 5, "c"),
        node("before", "e", 6, "a"),
        node("newer", "a", 7, "b", blank=True),
        node("same", "a", 7, "b"),
        node("focus", "f", 8, "a"),
        node("future", "a", 9, "c"),
        node("child", "g", 9, "f"),
        node("later", "h", 10, "a"),
    ]
    with pytest.raises(ValueError, match="requires"):
        audit(nodes, nearest_same_depth=True)
    rows = audit(nodes[::-1], **BRANCH_RULES)
    r = {row["record_id"]: row for row in rows}
    assert r["initial"]["parent_member_ids"] == ["older"]
    assert r["initial"]["parent_node_id"] == r["newer"]["node_id"] == r["older"]["node_id"]
    assert r["before"]["parent_member_ids"] == ["other"]
    assert r["before"]["parent_node_id"] == r["future"]["node_id"]
    focus = r["focus"]
    assert focus["tree_method"] == "inferred_nearest_branch" and focus["tree_depth"] == 3
    assert focus["branch_count"] == 2 and focus["branch_last_time"] == nodes[7]["time"]
    assert focus["parent_member_ids"] == ["older", "newer", "same"]
    assert focus["parent_node_id"] == r["same"]["node_id"] and focus["parent_has_placeholder"]
    assert focus["parent_record_id"] is None and focus["state"] == "multiple"
    assert r["child"]["tree_depth"] == 4
    assert r["later"]["parent_member_ids"] == ["other", "future"]
    s = summarize(rows, {"01": dict(has_title=True, has_body=True, body_chars=1)})
    assert s["branch_selected"] == 3 and s["branch_child_depths"] == {"3": 3}
    assert s["branch_merged"] == s["branch_selected_merged"] == 2


def test_nearest_branch_leaves_ties_mixed_depth_and_incomplete_sets_unassigned():
    nodes = [
        node("r", "root", 0),
        node("left", "b", 1),
        node("right", "c", 2),
        node("older", "a", 3, "b"),
        node("other", "a", 3, "c"),
        node("tied", "d", 4, "a"),
        node("one", "e", 5, "b"),
        node("two", "e", 6, "b"),
        node("same_parent", "g", 7, "e"),
        node("unknown", "a", None, "c"),
        node("winner", "f", 8, "b"),
        node("extra", "f", 9, "c"),
        node("first_match", "k", 10, "f"),
        node("level2", "j", 11, "b"),
        node("resolved", "k", 12, "j"),
        node("incomplete", "h", 13, "k"),
        node("third", "e", 12, "b"),
        node("deep", "e", 13, "j"),
        node("mixed", "i", 14, "e"),
    ]
    rows = audit(nodes, **BRANCH_RULES)
    r = {row["record_id"]: row for row in rows}
    assert r["tied"]["branch_count"] == 2
    assert r["first_match"]["tree_depth"] == 3
    assert r["resolved"]["tree_depth"] == r["deep"]["tree_depth"] == 3
    assert r["incomplete"]["branch_count"] is None
    for key in ("tied", "same_parent", "incomplete", "mixed"):
        assert r[key]["parent_node_id"] is None and not r[key]["parent_member_ids"]
    s = summarize(rows, {"01": dict(has_title=True, has_body=True, body_chars=1)})
    assert s["branch_tied"] == 1


def test_same_parent_merges_recursively_and_keeps_only_prior_evidence():
    nodes = [
        node("r", "a", 0),
        node("b", "b", 1),
        node("c1", "c", 2, "b"),
        node("d1", "d", 3, "c"),
        node("c2", "c", 4, "b", blank=True),
        node("d2", "d", 5, "c"),
        node("c3", "c", 5, "b"),
        node("e", "e", 6, "d"),
        node("f", "f", 7, "e"),
        node("c4", "c", 8, "b"),
        node("x", None, 9, "b"),
        node("y", None, 10, "b"),
    ]
    with pytest.raises(ValueError, match="requires"):
        audit(nodes, merge_same_parent=True)
    baseline = audit(nodes, **BRANCH_RULES)
    rows = audit(nodes, **BRANCH_RULES, merge_same_parent=True)
    reverse = audit(nodes[::-1], **BRANCH_RULES, merge_same_parent=True)[::-1]
    # The original candidate list preserves input order. The chosen members are ordered by time.
    for left, right in zip(rows, reverse, strict=True):
        assert sorted(left["earlier_ids"]) == sorted(right["earlier_ids"])
        assert left == {**right, "earlier_ids": left["earlier_ids"]}
    for old, new in zip(baseline, rows, strict=True):
        for key in ("parent_record_id", "state", "upstream_ids", "confirmed_parent_id"):
            assert old[key] == new[key]
    r = {row["record_id"]: row for row in rows}
    assert len({r[i]["node_id"] for i in ("c1", "c2", "c3", "c4")}) == 1
    assert r["d1"]["node_id"] == r["d2"]["node_id"] == r["e"]["parent_node_id"]
    assert r["d1"]["parent_member_ids"] == ["c1"]
    assert r["d2"]["parent_member_ids"] == ["c1", "c2"]
    assert r["d2"]["same_time"] == 1 and r["d2"]["parent_has_placeholder"]
    assert r["e"]["parent_member_ids"] == ["d1", "d2"]
    assert r["e"]["tree_method"] == r["d2"]["tree_method"] == "inferred_same_parent"
    assert r["e"]["tree_depth"] == 4 and r["f"]["tree_depth"] == 5
    assert r["x"]["node_id"] != r["y"]["node_id"]
    s = summarize(rows, {"01": dict(has_title=True, has_body=True, body_chars=1)})
    assert s["same_parent_selected"] == s["same_parent_reached"] == 2
    assert s["same_parent_reconnected"] == 1 and s["tree_depths"]["5"] == 1


def test_same_parent_keeps_distinct_branches_levels_and_unresolved_parents_separate():
    rows = audit(
        [
            node("r", "a", 0),
            node("b", "b", 1),
            node("other", "other", 2),
            node("c", "c", 3, "b"),
            node("d", "d", 4, "c"),
            node("deep", "c", 5, "d"),
            node("cross", "e", 6, "c"),
            node("left", "g", 7, "b"),
            node("right", "g", 7, "other"),
            node("tie", "h", 8, "g"),
            node("unknown", "i", 9, "missing"),
            node("j1", "j", 10, "i"),
            node("j2", "j", 11, "i"),
            node("local", "k", 12, "j"),
            node("u", "u", 13, "missing"),
            node("u2", "u", 14, "missing"),
            node("no_parent", "v", 15, "u"),
        ],
        **BRANCH_RULES,
        merge_same_parent=True,
    )
    r = {row["record_id"]: row for row in rows}
    for a, b, child in (("c", "deep", "cross"), ("left", "right", "tie"), ("u", "u2", "no_parent")):
        assert r[a]["node_id"] != r[b]["node_id"]
        assert r[child]["parent_node_id"] is None and r[child]["tree_depth"] is None
    assert r["local"]["parent_node_id"] == r["j1"]["node_id"] == r["j2"]["node_id"]
    assert r["local"]["tree_depth"] is None
    assert r["local"]["tree_method"] == "inferred_same_parent"


KNOWN_RULES = {**BRANCH_RULES, "merge_same_parent": True, "nearest_known_depth": True}


def test_whole_tree_membership_paths_and_incomplete_exclusion():
    turns = [
        node("r", "a", 0),
        node("b", "b", 1),
        node("other", "c", 2),
        node("one", "z", 3, "b"),
        node("leaf", "f", 4, "z"),
        node("two", "z", 5, "b"),
        node("three", "z", 6, "c"),
        node("gap", "g", 7, "missing"),
    ]
    sources = {
        r["record_id"]: dict(r, source_file="fixture", sheet="s", excel_row=i)
        for i, r in enumerate(turns, 2)
    }
    group = audit(turns, **KNOWN_RULES)
    index, links, ordered = build_thread(group[:-1], sources)
    assert index["tree_status"] == "complete" and len(links) == 7
    assert [n["member_ids"] for n in ordered] == [
        ["r"],
        ["b"],
        ["one", "two"],
        ["leaf"],
        ["other"],
        ["three"],
    ]
    assert ordered[3]["path_node_ids"] == [n["node_id"] for n in ordered[:4]]
    assert links[4]["parent_member_ids"] == ["one"]
    for subset, expected in [
        (group, "partial"),
        (group[:1], "root_only"),
        (group[:1] + group[-1:], "unlinked"),
    ]:
        index, links, ordered = build_thread(subset, sources)
        assert index["tree_status"] == expected and not ordered and len(links) == len(subset)
    group[4]["parent_member_ids"] = ["two"]
    with pytest.raises(ValueError, match="parent time"):
        build_thread(group, sources)


def test_resolve_thread_freezes_rounds_and_uses_visible_members_only():
    nodes = [
        node("r", "a", 0),
        node("b", "b", 1),
        node("older", "a", 2, "b"),
        node("recent", "a", 3, "a"),
        node("c", "c", 4, "b"),
        node("d", "d", 5, "b"),
        node("new", "c", 6, "a"),
        node("left", "d", 7, "c"),
        node("right", "d", 8, "c", blank=True),
        node("child", "e", 9, "d"),
        node("tail", "g", 10, "e"),
        node("later", "d", 11, "c"),
        node("p", "z", 12, "b"),
    ]
    original = audit(nodes[::-1], **KNOWN_RULES)
    rows = resolve_thread(original, {r["record_id"]: r for r in nodes})
    assert rows["new"]["link_round"] == 0
    assert rows["left"]["link_round"] == rows["right"]["link_round"] == 1
    assert rows["child"]["link_round"] == 2 and rows["child"]["tree_depth"] == 6
    assert rows["child"]["parent_member_ids"] == ["left", "right"]
    assert rows["child"]["parent_has_placeholder"]
    assert rows["later"]["node_id"] == rows["child"]["parent_node_id"]
    assert rows["tail"]["link_round"] == 0 and rows["tail"]["depth_round"] == 2
    assert rows["tail"]["tree_depth"] == 7
    assert next(x for x in original if x["record_id"] == "left")["tree_depth"] is None


def test_resolve_thread_keeps_ties_partial_depths_and_missing_authors_separate():
    nodes = [
        node("r", "a", 0),
        node("b", "b", 1),
        node("s", "s", 2),
        node("x", "c", 3, "b"),
        node("y", "c", 3, "s"),
        node("tie", "d", 4, "c"),
        node("z", "c", 5, "none"),
        node("partial", "e", 6, "c"),
        node("down", "u", 7, "e"),
        node("na", None, 8, "s"),
        node("nb", None, 9, "s"),
    ]
    rows = resolve_thread(audit(nodes, **KNOWN_RULES), {n["record_id"]: n for n in nodes})
    assert rows["tie"]["link_round"] is None and rows["partial"]["link_round"] is None
    assert rows["down"]["parent_member_ids"] == ["partial"]
    assert rows["down"]["depth_round"] is None
    assert rows["na"]["node_id"] != rows["nb"]["node_id"]


def test_nearest_known_depth_beats_interaction_without_leaking_later_members():
    nodes = [
        node("r", "a", 0),
        node("b", "b", 1),
        node("older", "a", 2, "b"),
        node("recent", "a", 3, "a"),
        node("f", "b", 4, "a"),
        node("first", "other", 5, "b"),
        node("fresh", "e", 6, "a"),
        node("child", "g", 7, "e"),
        node("again", "e", 8, "a"),
        node("pending", "h", 9, "e"),
    ]
    with pytest.raises(ValueError, match="requires"):
        audit(nodes, nearest_known_depth=True)
    values = audit(nodes[::-1], **KNOWN_RULES)
    rows = {row["record_id"]: row for row in values}
    assert rows["older"]["parent_member_ids"] == ["b"]
    for rid in ("f", "fresh", "again"):
        row = rows[rid]
        assert row["tree_method"] == "inferred_nearest_known"
        assert row["parent_member_ids"] == ["recent"] and row["tree_depth"] == 4
        assert row["nearest_node_count"] == 2 and row["nearest_cross_depth"]
        assert row["nearest_last_time"] == nodes[3]["time"]
        assert row["parent_record_id"] is None and row["state"] == "multiple"
    assert rows["first"]["tree_method"] == "inferred_first_level"
    assert rows["first"]["parent_member_ids"] == ["b"]
    assert rows["child"]["parent_member_ids"] == ["fresh"]
    assert rows["child"]["parent_node_id"] == rows["again"]["node_id"] == rows["fresh"]["node_id"]
    assert rows["child"]["tree_depth"] == 5 and rows["child"]["nearest_reconnected"]
    assert rows["pending"]["tree_depth"] is None and rows["pending"]["nearest_last_time"] is None
    final = resolve_thread(values, {n["record_id"]: n for n in nodes})
    assert final["pending"]["tree_method"] == "inferred_same_parent"
    assert final["pending"]["parent_member_ids"] == ["fresh", "again"]
    assert final["pending"]["tree_depth"] == 5 and final["pending"]["link_round"] == 1
    stats = summarize(values, {"01": dict(has_title=True, has_body=True, body_chars=1)})
    assert stats["nearest_selected"] == stats["nearest_cross_selected"] == 3
    assert stats["nearest_reconnected"] == 1


def test_nearest_known_depth_uses_merged_node_time_and_skips_unknown_or_tied_nodes():
    nodes = [
        node("r", "root", 0),
        node("b", "b", 1),
        node("s", "s", 2, "b"),
        node("d", "a", 3, "s"),
        node("x", "a", 4, "b"),
        node("y", "a", 4, "b", blank=True),
        node("focus", "f", 5, "a"),
        node("late", "a", 5, "s"),
        node("t1", "c", 6, "s"),
        node("t2", "c", 6, "b"),
        node("tie", "t", 7, "c"),
        node("unknown", "a", 8, "missing"),
        node("end", "z", 9, "a"),
    ]
    rows = {row["record_id"]: row for row in audit(nodes, **KNOWN_RULES)}
    focus = rows["focus"]
    assert focus["parent_member_ids"] == ["x", "y"] and focus["parent_has_placeholder"]
    assert focus["tree_depth"] == 3 and focus["same_time"] == 1
    assert rows["tie"]["nearest_node_count"] == 2 and rows["tie"]["parent_node_id"] is None
    assert rows["end"]["nearest_node_count"] is None and rows["end"]["parent_node_id"] is None


def test_nearest_known_depth_also_covers_same_depth_after_parent_merge():
    nodes = [
        node("r", "root", 0),
        node("b", "b", 1),
        node("x1", "x", 2, "b"),
        node("x2", "x", 3, "b"),
        node("y", "y", 4, "b"),
        node("left", "a", 5, "y"),
        node("right", "a", 6, "x"),
        node("focus", "f", 7, "a"),
    ]
    focus = audit(nodes, **KNOWN_RULES)[-1]
    assert focus["branch_count"] is None and focus["nearest_node_count"] == 2
    assert focus["nearest_cross_depth"] is False and focus["tree_depth"] == 4
    assert focus["parent_member_ids"] == ["right"]


def test_post_coverage(tmp_path):
    path = tmp_path / "book.xlsx"
    wb = Workbook()
    wb.active.append(["title", "id", "answerId", "type", "content"])
    wb.active.append(["标题", "01", "02", "answer", "长" * 2001])
    wb.active.append([" ", "03", "02", "zvideo", None])
    wb.active.append(["A", "04", None, "article", "<p>www.a &amp;</p>"])
    wb.save(path)
    data = posts(path, {"02": "answer", "03": "zvideo", "04": "article"})
    assert data["03"]["post_row"] == 3 and data["02"]["has_title"]
    s = post_stats(list(data.values()))
    assert (
        s["blank_title"] == s["blank_body"] == s["has_url"] == s["has_entity"] == s["has_tag"] == 1
    )
    assert s["over_2000"] == 1 and s["p95"] == 2001
    with pytest.raises(ValueError, match="Missing post"):
        posts(path, {"01": "answer"})
    with pytest.raises(ValueError, match="post type"):
        posts(path, {"02": "article"})


def test_export_preserves_hidden_ancestors_and_fails_on_misalignment(tmp_path):
    nodes = [node("r", "a", 0, blank=True), node("1", "b", 1, "a"), node("2", "a", 2, "b")]
    paths = {"posts": tmp_path / "posts.xlsx"}
    book = Workbook()
    book.active.append(["title", "id", "answerId", "type", "content"])
    book.active.append(["标题", "1", "01", "answer", None])
    book.save(paths["posts"])

    def write(key, rows):
        paths[key] = tmp_path / (key + ".parquet")
        pq.write_table(pa.Table.from_pylist(rows), paths[key])

    write("comments", [{k: n[k] for k in COLUMNS} for n in nodes])
    write("eligible", [{"record_id": n["record_id"]} for n in nodes[1:]])
    for level in ("root", "reply"):
        data = []
        for n in nodes:
            if n["level"] != level:
                continue
            row = {k: n[k] for k in ("record_id", "contentId", "comment_id")}
            if level == "root":
                row.update(created_time=n["time"], comment_author_id=n["author_id"])
            else:
                row.update(
                    child_created_time=n["time"],
                    child_author_id=n["author_id"],
                    child_reply_to_author_id=n["reply_to_author_id"],
                    child_reply_to_author_name=None,
                )
            data.append(row)
        write(level, data)
    stats = export(paths, tmp_path)
    assert stats["eligible"]["nodes"] == 2 and stats["all"]["nodes"] == 3
    assert stats["eligible"]["reached"] == 2 and stats["eligible"]["complete_text"] == 0
    assert stats["eligible"]["blank_body"] == 2
    assert "2 步到根" in markdown(stats)
    latest = tmp_path / "replies_only"
    latest.mkdir()
    stats = export(paths, latest, empty_target_is_root=True, nonempty_target_replies_only=True)
    assert stats["eligible"]["reached"] == 0 and stats["eligible"]["partial"] == 1
    assert stats["all"]["state"] == {"later_only": 1, "single_reply": 1}
    assert "中断于该作者的其他回复均晚于焦点" in markdown(stats)
    assert "唯一更早候选为根评论" not in markdown(stats)
    parents = tmp_path / "parents"
    parents.mkdir()
    stats = export(
        paths,
        parents,
        empty_target_is_root=True,
        nonempty_target_replies_only=True,
        use_unique_reply_parent=True,
    )
    assert stats["all"]["assigned"] == stats["eligible"]["inferred_parent"] == 1
    assert stats["all"]["reached"] == 0
    assert "推定父评论" in markdown(stats)
    table = pq.read_table(parents / "context.parquet")
    assert table["parent_record_id"].to_pylist() == [None, None, "1"]
    assert table["parent_method"].to_pylist() == [None, None, "inferred_unique_reply"]
    write("eligible", [{"record_id": "1"}])
    with pytest.raises(ValueError, match="Eligibility mismatch"):
        export(paths, tmp_path)
