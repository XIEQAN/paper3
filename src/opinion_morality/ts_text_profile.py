"""Describe Tangshan focal texts without changing, filtering or classifying opinions."""

# ruff: noqa: RUF001 -- Chinese report punctuation and literal Unicode symbol matching.

import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

FIELDS = {"root": "comment_content", "reply": "child_content"}
# A local inventory of facial expressions and reactions, not a platform dictionary.
REACTIONS = (  # noqa: SIM905 -- keep the inventory grouped on compact lines.
    "捂脸 惊喜 思考 飙泪笑 大笑 doge 尴尬 赞同 生气 赞 捂嘴 大哭 好奇 吃瓜 为难 酷 发呆 "
    "滑稽 微笑 拜托 调皮 流泪 可怜 害羞 爱 衰 笑哭 耶 惊讶 蹲 看看你 小情绪 机智 魔性笑 "
    "语塞 开心 白眼 撇嘴 嘘 抱抱 不抬杠 握手 谢邀 红心 发火 泪 潜水 口罩 强 庆祝 恐惧 哭 "
    "汗 疼 吃惊 凝重 委屈 柠檬 旺柴 挖鼻 爱心 灵光一闪 瑟瑟发抖 棒 泣不成声 疑惑 擦汗 "
    "摊手 尬笑 面无表情 哈哈 干杯 鲁豫脸 无辜 种草 暗中观察 喝奶茶 OK 笔芯 认真 拒绝 "
    "笑倒地 欢呼 扶额 扔 抱拳 比心 狗头保命 允悲 不错 感谢 有、厉害"
).split()
TAG = re.compile(r"\[(?:" + "|".join(map(re.escape, REACTIONS)) + r")\]")
BRACKET = re.compile(r"\[[^\[\]\r\n]+\]")
IMAGE = re.compile(r"\[图片\]")
# Heuristic Unicode pictographs, including modifiers, flags, keycaps and joined sequences.
PICTO = (
    r"[\U0001f300-\U0001f3fa\U0001f400-\U0001f6ff\U0001f7e0-\U0001f7eb"
    r"\U0001f900-\U0001faff\U0001f004\U0001f0cf\U0001f191-\U0001f19a"
    r"\U0001f201-\U0001f251⏩⏪⏫⏬⌨☀☁☂☔☕☝☑☹☺♀♂⚠⚡⛰⛓⛵✂✈✊✋✌✔✖❌❎❓❗❤➕➖➗➡⬆⭐⭕]"
    r"\ufe0f?[\U0001f3fb-\U0001f3ff]?"
)
EMOJI = re.compile(rf"{PICTO}(?:\u200d{PICTO})*|[\U0001f1e6-\U0001f1ff]{{2}}|[0-9#*]\ufe0f?\u20e3")
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
SPACE = re.compile(r"\s+")
REPEAT = re.compile(r"(\S)\1{2,}")
LINE = re.compile(r"[\r\n\u2028\u2029]")
PUNCT = re.compile(r"(?:[^\w\s]|_){3,}")
SENTINEL = re.compile(
    r"null|none|nan|undefined|已删除|该评论已被删除|该评论已删除|\[已删除\]", re.I
)
PATTERNS = {
    "url": re.compile(r"https?://|www\.", re.I),
    "url_space": re.compile(r"(?:https?://|www\.)\s+", re.I),
    "image": re.compile(r"\[图片\]|<img\b[^>]*>|\ufffc", re.I),
    "html": re.compile(r"</?[a-z][a-z0-9-]*(?:\s[^<>]*)?/?>", re.I),
    "entity": re.compile(r"&(?:[a-z]\w{1,30}|#\d+|#x[0-9a-f]+);", re.I),
    "at": re.compile(r"[@\uff20]\w"),
    "quote": re.compile(r'“[^”]+”|‘[^’]+’|「[^」]+」|『[^』]+』|"[^"]+"|^\s*>', re.M),
    "reply_prefix": re.compile(r"^\s*(?:回复|回覆|回復)\s*[^\s:\uff1a]{0,24}[:\uff1a]"),
    "newline": LINE,
    "tab": re.compile(r"\t"),
    "spaces": re.compile(r" {2,}"),
    "invisible": re.compile(r"[\u200b\u200c\u2060\ufeff\ufffd]"),
    "radical": re.compile(r"[\u2e80-\u2fdf]"),
}
SHAPES = {
    "null": "缺失值",
    "empty": "空串",
    "blank": "仅空白",
    "sentinel": "整条命中删除或空值占位词",
    "image": "仅 [图片] 标记",
    "tag": "仅方括号表情候选",
    "emoji": "仅 Unicode 表情候选",
    "both": "仅上述两种表情混排",
    "digits": "纯十进制数字",
    "punct": "纯标点",
    "symbols": "纯符号（已单列纯表情）",
    "mixed": "其余仅标点、符号、数字或标记组合",
    "other": "其余原文",
}
FLAGS = {
    "short": "非空白长度 1–5",
    "short_han": "非空白长度 1–5 且标记外有汉字",
    "no_han": "标记外无汉字（含数字、外文等）",
    "tag": "含方括号表情候选",
    "tag_han": "含方括号表情候选且标记外有汉字",
    "emoji": "含 Unicode 表情候选",
    "only_reaction": "纯表情候选合计（含混排）",
    "other_bracket": "另含未归类方括号内容",
    "url": "含网址前缀",
    "url_space": "网址前缀紧跟空白",
    "image": "含图片标记、img 标签或对象替代符",
    "html": "含 HTML 标签候选",
    "entity": "含 HTML 实体写法",
    "at": "含 @ 或全角形式后接文字、数字或下划线",
    "quote": "成对引号或行首引用符",
    "reply_prefix": "开头出现回复格式",
    "repeat": "连续至少 3 个相同非空白字符",
    "punct_run": "连续至少 3 个标点（可不同）",
    "newline": "含换行",
    "tab": "含制表符",
    "spaces": "连续至少 2 个半角空格",
    "outer_space": "首尾空白",
    "invisible": "含零宽空格等格式符或替换字符",
    "radical": "含部首区字符",
}
LENGTHS = {"raw_len": "原文码点数", "nonspace_len": "非空白码点数", "han_len": "标记外汉字数"}
BINS = (0, 1, 2, 3, 4, 5, 10, 20, 30, 50, 100, 200, 500, 1000)


def shape(value: str | None, compact: str, residue: str, tag: bool, emoji: bool) -> str:
    if value is None:
        return "null"
    if not value:
        return "empty"
    if not compact:
        return "blank"
    if SENTINEL.fullmatch(value.strip()):
        return "sentinel"
    if not residue:
        if "[图片]" in value:
            return "image" if not (tag or emoji) else "mixed"
        if tag and emoji:
            return "both"
        return "tag" if tag else "emoji"
    if compact.isdecimal():
        return "digits"
    if any(c.isalpha() for c in residue):
        return "other"
    kinds = {unicodedata.category(c)[0] for c in compact}
    if kinds == {"P"}:
        return "punct"
    if kinds == {"S"}:
        return "symbols"
    if all(unicodedata.category(c)[0] in "PSN" for c in residue):
        return "mixed"
    return "other"


def describe(value: str | None) -> dict[str, Any]:
    """Use temporary counts only. Keep whitespace inside potential markers significant."""
    text = value or ""
    compact = SPACE.sub("", text)
    untagged, tags = TAG.subn("", text)
    unmarked = IMAGE.sub("", untagged)
    rest, emoji = EMOJI.subn("", unmarked)
    han = len(HAN.findall(unmarked))
    kind = shape(value, compact, SPACE.sub("", rest), bool(tags), bool(emoji))
    short = 1 <= len(compact) <= 5
    return {
        "raw_len": len(text),
        "nonspace_len": len(compact),
        "han_len": han,
        "shape": kind,
        "short": short,
        "short_han": short and han > 0,
        "no_han": value is not None and han == 0,
        "tag": tags > 0,
        "tag_han": tags > 0 and han > 0,
        "emoji": emoji > 0,
        "only_reaction": kind in {"tag", "emoji", "both"},
        "other_bracket": bool(BRACKET.search(unmarked)),
        "repeat": bool(REPEAT.search(text)),
        "punct_run": any(
            re.search("PPP", "".join(unicodedata.category(c)[0] for c in run))
            for run in PUNCT.findall(text)
        ),
        "outer_space": text != text.strip(),
        **{key: bool(pattern.search(text)) for key, pattern in PATTERNS.items()},
    }


def distribution(lengths: list[int]) -> dict[str, Any]:
    """Quantiles use the nearest rank, never an interpolated number of characters."""
    sizes = sorted(lengths)
    n = len(sizes)
    points = {f"p{k}": sizes[(n * k - 1) // 100] for k in (5, 10, 25, 50, 75, 90, 95, 99)}
    bins = {}
    start = idx = 0
    for bound in BINS:
        left = idx
        while idx < n and sizes[idx] <= bound:
            idx += 1
        name = str(bound) if start == bound else f"{start}–{bound}"
        bins[name] = idx - left
        start = bound + 1
    bins[f">{BINS[-1]}"] = n - idx
    return {
        "min": sizes[0],
        **points,
        "max": sizes[-1],
        "mean": round(sum(sizes) / n, 3),
        "bins": bins,
    }


def summarize(table: Any, values: list[str | None]) -> dict[str, Any]:
    n = table.num_rows
    kinds = Counter(table["shape"].to_pylist())
    if not n or n != len(values) or set(kinds) - SHAPES.keys():
        raise ValueError("Invalid profile coverage or shape")
    counts = Counter(v for v in values if v is not None)
    return {
        "records": n,
        "distinct_texts": len(counts),
        "same_text_groups": sum(v > 1 for v in counts.values()),
        "same_text_records": sum(v for v in counts.values() if v > 1),
        "shapes": {key: kinds[key] for key in SHAPES},
        "flags": {key: sum(table[key].to_pylist()) for key in FLAGS},
        "lengths": {key: distribution(table[key].to_pylist()) for key in LENGTHS},
    }


def export(inputs: dict[str, Path], expected: dict[str, int], output: Path) -> dict[str, Any]:
    """One row per focal ID, with no author, text, or duplicate weighting in the export."""
    tables = []
    texts: list[str | None] = []
    seen: set[str] = set()
    for level, column in FIELDS.items():
        source = pq.read_table(inputs[level], columns=["record_id", column])
        ids = source["record_id"].to_pylist()
        if (
            not ids
            or len(ids) != expected[level]
            or any(not isinstance(i, str) or not i.startswith(f"ts:{level}:") for i in ids)
        ):
            raise ValueError("Invalid focal record count or ID")
        seen.update(ids)
        values = source[column].to_pylist()
        texts.extend(values)
        if len(seen) != len(texts):
            raise ValueError("Duplicate focal record ID")
        for start in range(0, len(values), 8192):
            block = values[start : start + 8192]
            detail = pa.Table.from_pylist([describe(v) for v in block])
            detail = detail.add_column(0, "level", pa.array([level] * len(block)))
            tables.append(detail.add_column(0, "record_id", pa.array(ids[start : start + 8192])))
    table = pa.concat_tables(tables)
    with output.open("xb") as f:
        pq.write_table(table, f)
    saved = pq.read_table(output)
    if not saved.equals(table):
        raise ValueError("Profile readback mismatch")
    split = expected["root"]
    return {
        "root": summarize(saved.slice(0, split), texts[:split]),
        "reply": summarize(saved.slice(split), texts[split:]),
        "all": summarize(saved, texts),
    }


def markdown(stats: dict[str, Any], root_run: str, reply_run: str) -> str:
    groups = [stats[key] for key in ("root", "reply", "all")]
    lines = [
        "# 唐山打人事件 · 焦点评论原文摸底",
        "",
        f"根评论取 `{root_run}/roots.parquet` 的 `comment_content`，"
        f"回复取 `{reply_run}/replies.parquet` 的 `child_content`。",
        "每个记录 ID 计一次。所有记录保留。统计描述导出文本，不能据此判断有无评价对象。",
        "",
        "| 统计范围 | 根评论 | 回复 | 合计 |",
        "| --- | ---: | ---: | ---: |",
    ]

    def row(label: str, numbers: list[int], rate: bool = True) -> None:
        cells = [
            f"{n:,} ({100 * n / g['records']:.2f}%)" if rate else f"{n:,}"
            for n, g in zip(numbers, groups, strict=True)
        ]
        lines.append("| " + " | ".join([label, *cells]) + " |")

    row("记录数", [g["records"] for g in groups], False)
    row("不重复原文种数", [g["distinct_texts"] for g in groups], False)
    row("出现多次的原文种数", [g["same_text_groups"] for g in groups], False)
    row("同文组内全部记录", [g["same_text_records"] for g in groups])
    lines += [
        "",
        "同文按非缺失原文逐字比较。合计跨两层重算，含组内第一条。相同原文可来自不同讨论。",
        "",
        "## 长度分布",
        "",
        "原文按 Unicode 码点计数。非空白长度跳过空白。标记外汉字数只在计数时"
        "跳过本批表情候选方括号和 [图片]，保留其他文字。缺失长度记 0，缺失状态另列。",
        "分位数取排序后向上取整的秩。长度分段只用于描述，未设筛选门槛。",
        "",
        "| 口径 | 分组 | 最小 | P10 | P25 | 中位数 | P75 | P90 | P95 | P99 | 最大 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, label in LENGTHS.items():
        for name, g in zip(("根评论", "回复", "合计"), groups, strict=True):
            d = g["lengths"][key]
            cols = ("min", "p10", "p25", "p50", "p75", "p90", "p95", "p99", "max")
            lines.append(f"| {label} | {name} | " + " | ".join(f"{d[k]:,}" for k in cols) + " |")
    header = ["", "| 项目 | 根评论 | 回复 | 合计 |", "| --- | ---: | ---: | ---: |"]
    for key, label in LENGTHS.items():
        lines.extend(["", f"### {label}", *header])
        for band in stats["all"]["lengths"][key]["bins"]:
            row(band, [g["lengths"][key]["bins"][band] for g in groups])
    for section, title, labels in (
        ("shapes", "整条原文形态（互斥）", SHAPES),
        ("flags", "局部特征与交叉计数（可重叠）", FLAGS),
    ):
        lines.extend(["", f"## {title}", *header])
        for item, label in labels.items():
            row(label, [g[section][item] for g in groups])
    lines.extend(
        [
            "",
            "各百分比的分母为本列全部记录。整条形态忽略标记间和字符间的空白，标记内部按原文匹配。",
            "表情由本批候选词表和 Unicode 范围近似识别。链接只查 http(s):// 和 www. 前缀。",
            "引用、回复和 @ 仅为形式线索，无法确定作者立场、实际指向或精确父评论。",
            "",
            "详见同目录 [统计与运行清单](text_profile.json)。"
            "按明细中的 level 与 record_id 回连两批原文和来源表。",
        ]
    )
    return "\n".join(lines) + "\n"
