"""Shared schema for the desktop picker, offline table and Excel detail sheet."""
from __future__ import annotations

from articles import normalize_url, read_value
from bylines import credit_value, has_body


# The tuple order is the order in the exported files. None of the view code
# needs to infer an attribution from article text, a headline or an author.
GROUPS = (
    ("文章信息", (
        ("title", "标题", 48), ("editor", "编辑", 26), ("read", "阅读量", 15),
        ("published", "发布日期", 24), ("account", "公众号", 23), ("url", "原文链接", 42),
    )),
    ("公开署名", (
        ("responsible_editor", "责任编辑", 23), ("reporter", "记者", 23),
        ("author", "作者", 23), ("proofreader", "校对", 20),
        ("credit_source", "标注来源", 24), ("raw", "署名原文", 40),
    )),
    ("数据与正文", (
        ("high", "是否 10万+", 16), ("like_num", "点赞", 14), ("old_like_num", "在看", 14),
        ("read_source", "阅读量来源", 22), ("measured", "采集时间", 24), ("state", "采集状态", 22),
        ("chars", "正文字符数", 17), ("body", "正文", 78),
    )),
)
SPECS = {c[0]: c for _, group in GROUPS for c in group}
TRIO = ("title", "editor", "read")
BRIEF = ("title", "read", "published", "high", "like_num")
REVIEW = ("title", "editor", "read", "published", "url", "body")
PRESETS = (("标题＋编辑＋阅读量", TRIO), ("阅读概览", BRIEF), ("带正文", REVIEW))
LIST_FIELDS = frozenset(("title","read","published","account","high","like_num","read_source","measured"))


def validate_fields(keys):
    if not keys or len(keys) != len(set(keys)) or any(k not in SPECS for k in keys):
        raise ValueError("请至少选择一个有效字段，不要重复选择。")
    return tuple(keys)


def labels(keys):
    return "、".join(SPECS[k][1] for k in keys)


def editor_label(credits):
    """Preserve the role when a byline only credits a responsible editor."""
    ordinary = credit_value(credits, "editor")
    responsible = credit_value(credits, "responsible_editor")
    if ordinary:
        return ordinary
    return responsible + "（责任编辑）" if responsible else ""


def field_value(row, key):
    if key == "editor":
        value = editor_label(row.bylines)
    elif key in ("responsible_editor","reporter","author","proofreader","credit_source","raw"):
        value = credit_value(row.bylines, "source" if key == "credit_source" else key)
    elif key in ("like_num", "old_like_num"):
        value = read_value(row.metrics.get(key))
    elif key == "read":
        value = read_value(row.read)
    elif key == "url":
        value = normalize_url(row.url or "")
    elif key == "chars":
        value = str(row.body_chars) if row.body_chars else ""
    elif key == "body":
        value = row.body if has_body(row.body, row.bylines) else ""
    elif key == "read_source":
        value = (row.read_source or row.source) if row.read else ""
    else:
        value = getattr(row, key, "")
    return value or "未知"


def records(rows, keys):
    """Use a positive field list. The offline page gets no hidden extra data."""
    validate_fields(keys)
    ordered = sorted((r for r in rows if r.count), key=lambda x:x.published, reverse=True)
    return [{key:field_value(row, key) for key in keys} for row in ordered]


def schema(keys):
    return [(key, SPECS[key][1]) for key in keys]
