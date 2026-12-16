from datetime import datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from openpyxl import Workbook

from opinion_morality.ts_context import (
    COLUMNS,
    audit,
    export,
    markdown,
    post_stats,
    posts,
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
