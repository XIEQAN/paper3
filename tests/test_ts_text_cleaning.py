# ruff: noqa: RUF001 -- literal Chinese punctuation is under test.

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from openpyxl import Workbook

from opinion_morality.ts_text_cleaning import PLACEHOLDER, clean, export, post_types, verify


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("@甲  你说得对！！？", "@甲你说得对！？"),
        ("““对””「『！』」\t \n", "““对””「『！』」\t\n"),
        ("甲\u3000乙\t丙\n 丁", "甲\u3000乙\t丙\n丁"),
        ("@@甲 ＠乙 [捂脸][doge] 😂😂", "@@甲＠乙[捂脸][doge]😂😂"),
        ("👩‍💻👍🏻🇨🇦1️⃣#️⃣*️⃣❤️", "👩‍💻👍🏻🇨🇦1️⃣#️⃣*️⃣❤️"),
        ("！？！？哈哈哈？？？……。。。", "！？！？哈哈哈？…。"),
        ("! !&amp;!?!?", "!?!?"),
        (" &gt; &lt;&#34;&#x3c; ", PLACEHOLDER),
        ("[图片]", "无意义文本"),
        ("该评论已被删除", PLACEHOLDER),
        ("还有[图片]。", "还有[图片]。"),
        (" \t ", PLACEHOLDER),
        ("https://www.  example.com/question/12  34/answer/5678", PLACEHOLDER),
        ("甲http://  x.cn/item?id=1&amp;  b=3  [赞同]！！", "甲[赞同]！"),
        ("前 https://  b23.tv/12345     后", "前后"),
        ("看“https://host.cn/path” @甲", "看“”@甲"),
        ("前www.example.org/a后", "前后"),
        ("回复 example.net/long/path?item=1#anchor。", "回复。"),
        ("#baiduhaokan://home/path/?k=x&amp;v=y#好", "好"),
        ("https://example.com/a https://example.com/b[doge]", "[doge]"),
        ("邮件a@example.com 表情.jpg", "邮件a@example.com表情.jpg"),
        ("甲 https://x.cn/a... [捂脸]", "甲.[捂脸]"),
    ],
)
def test_content_and_offsets(text, want):
    out, positions, edits = clean(text)
    assert out == want
    assert [k for k in range(len(text)) if all(k < a or b <= k for a, b, _ in edits)] == positions
    assert "".join(text[i] for i in positions) == (want if positions else "")
    assert bool(positions) == (want != PLACEHOLDER)


def test_literal_placeholder_is_not_generated():
    assert clean(PLACEHOLDER) == (PLACEHOLDER, list(range(len(PLACEHOLDER))), [])


def test_end_to_end_offsets_and_links(tmp_path):
    path = tmp_path / "posts.xlsx"
    book = Workbook()
    for row in [
        ("title", "id", "answerId", "type"),
        ("X", "q", "00001", "answer"),
        ("Y", "00002", "q", "article"),
        ("Z", "00003", None, "zvideo"),
    ]:
        book.active.append(row)
    book.save(path)
    assert post_types(path) == {"00001": "answer", "00002": "article", "00003": "zvideo"}
    inputs = {"root": tmp_path / "roots.parquet", "reply": tmp_path / "replies.parquet"}
    key = {"contentId": "00001", "comment_id": "002"}
    root = key | {"record_id": "ts:root:2", "comment_content": "[图片]", "comment_author_id": "01"}
    reply = key | {
        "record_id": "ts:reply:2",
        "child_content": "@甲 好！！&amp;",
        "child_author_id": "02",
        "child_reply_to_author_id": "01",
    }
    for k, v in (("root", root), ("reply", reply)):
        pq.write_table(pa.Table.from_pylist([v]), inputs[k])
    features = tmp_path / "features.parquet"
    pq.write_table(
        pa.table(
            {
                "record_id": [root["record_id"], reply["record_id"]],
                "level": ["root", "reply"],
                "raw_len": [4, len(reply["child_content"])],
                "url": [False, False],
                "shape": ["image", "other"],
            }
        ),
        features,
    )
    links = tmp_path / "reply_roots.parquet"
    pq.write_table(
        pa.table({"root_record_id": [root["record_id"]], "reply_record_id": [reply["record_id"]]}),
        links,
    )
    stats = export(inputs, path, features, tmp_path)
    assert stats["placeholder_roots_with_replies"] == 1
    assert stats["reply"]["replies_under_placeholder_roots"] == 1
    assert verify(tmp_path) == 2
    table = tmp_path / "comments.parquet"
    a, b = pq.read_table(table).to_pylist()
    assert a["is_placeholder"] and not a["raw_offsets"] and a["placeholder_reason"] == "image_only"
    assert b["clean_text"] == "@甲好！" and b["raw_offsets"] == [0, 1, 3, 4]
    assert b["reply_to_author_id"] == "01" and b["root_record_id"] == a["record_id"]
    b["raw_offsets"] = [0, 1, 3, 5]
    pq.write_table(pa.Table.from_pylist([a, b]), table)
    with pytest.raises(ValueError, match="Offset"):
        verify(tmp_path)
    pq.write_table(
        pa.table({"root_record_id": ["no_root"], "reply_record_id": [reply["record_id"]]}), links
    )
    with pytest.raises(ValueError, match="Root link"):
        export(inputs, path, features, tmp_path)
