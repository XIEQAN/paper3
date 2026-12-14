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
    write("eligible", [{"record_id": "1"}])
    with pytest.raises(ValueError, match="Eligibility mismatch"):
        export(paths, tmp_path)
