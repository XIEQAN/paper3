import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opinion_morality.ts_text_profile import FLAGS, describe, distribution, export, markdown


@pytest.mark.parametrize(
    ("text", "shape"),
    [
        (None, "null"),
        ("", "empty"),
        (" \t\n\u3000", "blank"),
        ("该评论已被删除", "sentinel"),
        ("[图片] [图片]", "image"),
        ("[赞同] [doge]", "tag"),
        ("👍🏻 🇨🇦 1️⃣ 👩‍💻", "emoji"),
        ("[捂脸]😅", "both"),
        ("12 3", "digits"),
        ("?!?", "punct"),
        ("++", "symbols"),
        ("[图片][赞]", "mixed"),
        ("[赞]!!", "mixed"),
        ("[标题]", "other"),
        ("[1]", "mixed"),
        ("OK", "other"),
        ("👩\u200b", "other"),
    ],
)
def test_whole_text_shapes(text, shape):
    record = describe(text)
    assert record["shape"] == shape
    assert record["only_reaction"] == (shape in {"tag", "emoji", "both"})
    assert set(record) == set(FLAGS) | {"shape", "raw_len", "nonspace_len", "han_len"}


def test_length_and_orthogonal_flags():
    text = " [捂脸]骂\n"
    row = describe(text)
    assert (row["raw_len"], row["nonspace_len"], row["han_len"]) == (7, 5, 1)
    assert all(row[k] for k in ("tag", "tag_han", "short", "short_han", "outer_space", "newline"))
    assert not describe("[捂脸][图片]")["han_len"]
    assert not describe("[捂 脸]")["tag"]
    assert describe("[别的]")["other_bracket"]
    assert describe("abc123")["no_han"] and not describe("abc123")["short"]
    assert describe("!!!")["repeat"] and describe("!?!")["punct_run"]
    assert not describe("!?!")["repeat"] and not describe("哈哈哈")["punct_run"]
    assert not describe("   ")["repeat"]
    flag = describe('回复甲: @乙 "原话" <img src="https://www.  test.invalid">&amp;\t')
    assert all(
        flag[k]
        for k in (
            "reply_prefix",
            "at",
            "quote",
            "html",
            "image",
            "url",
            "url_space",
            "entity",
            "spaces",
            "tab",
        )
    )
    assert not describe("谢谢回复")["reply_prefix"]
    assert not describe("https://example.invalid")["url_space"]
    assert not describe("1 < 2")["html"]


def test_distribution_boundaries():
    d = distribution([1001, 0, 10, 11, 1000, 5])
    assert d["p50"] == 10 and d["p95"] == 1001
    assert sum(d["bins"].values()) == 6
    assert [d["bins"][k] for k in ("0", "5", "6–10", "11–20", "501–1000", ">1000")] == [1] * 6  # noqa: RUF001


def test_record_grain_and_raw_field_choice(tmp_path):
    inputs = {k: tmp_path / (k + ".parquet") for k in ("root", "reply")}
    counts = {"root": 1, "reply": 2}
    detail = tmp_path / "features.parquet"
    pq.write_table(
        pa.table({"record_id": ["ts:root:2"], "comment_content": ["原文"]}), inputs["root"]
    )
    replies = pa.table(
        {
            "record_id": ["ts:reply:2", "ts:reply:3"],
            "comment_content": ["原文", "原文"],
            "child_content": ["[赞]", "原文"],
            "occurrence_count": [4, 3],
        }
    )
    pq.write_table(replies, inputs["reply"])
    s = export(inputs, counts, detail)
    assert s["all"]["records"] == 3 and s["all"]["same_text_records"] == 2
    assert s["reply"]["same_text_records"] == 0 and s["reply"]["shapes"]["tag"] == 1
    assert s["root"]["flags"]["tag"] == 0
    assert "child_content" in markdown(s, "a", "b")
    assert pq.read_table(detail)["han_len"].to_pylist() == [2, 0, 2]
    with pytest.raises(FileExistsError):
        export(inputs, counts, detail)
    with pytest.raises(ValueError, match="count"):
        export(inputs, counts | {"root": 2}, detail)
    pq.write_table(replies.take([0, 0]), inputs["reply"])
    with pytest.raises(ValueError, match="Duplicate"):
        export(inputs, counts, detail)
