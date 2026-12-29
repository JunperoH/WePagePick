"""Public bylines only. Preserve the words on the page without identifying aliases.

The caller supplies a public Article. No network, model, databases or private
client data are involved. Empty fields mean that attribution is unknown.
"""
from __future__ import annotations

import re


FIELDS = {
    "author": "作者 / 撰稿",
    "reporter": "记者",
    "editor": "编辑",
    "responsible_editor": "责任编辑",
    "proofreader": "校对",
    "source": "明示来源",
    "metadata_author": "网页作者字段",
    "source_hint": "首行媒体名（待核）",
    "lead_hint": "首行短句（待核）",
    "raw": "署名原文",
}
# Recognize a standalone masthead only as a hint. Never treat it as a person.
_OUTLETS = {
    "新华社", "新华社客户端", "新华社微信公众号", "央视新闻", "央视新闻客户端",
    "央视新闻微信公众号", "央视网", "人民日报", "人民日报客户端", "人民日报微信公众号",
    "人民网", "中新社", "中国新闻网", "中新网", "央广网", "央视财经", "中国日报",
    "澎湃新闻", "澎湃新闻客户端", "澎湃新闻微信公众号", "澎湃评论", "新华网",
    "澎湃讯", "外交部网站", "央视新闻综合", "央视网消息", "中国日报网", "国防部发布", "财联社", "潮新闻",
}
_OUTLET = "(?:" + "|".join(sorted(map(re.escape, _OUTLETS), key=len, reverse=True)) + ")"
_PREFIX_OUTLET = "(?:" + _OUTLET + r"[ \t　]*)?"
_LABELS = {
    "responsible_editor": r"(?:本文|本期)?(?:责任编辑|责编)",
    "editor": r"(?:本文|本期|本版)?(?:值班|微信|版面|文字|新媒体|执行|当值)?编辑",
    "proofreader": r"(?:本期)?(?:文字|责任)?校对",
    "source": r"(?:本文|内容|文章|稿件|原文|新闻)?来源|转载自",
    "reporter": _PREFIX_OUTLET + r"(?:资深|高级|特约|首席|驻站|见习|实习|本报|本台|本刊|本社)?记者",
    "author": _PREFIX_OUTLET + r"(?:特约撰稿(?:人)?|作者|撰稿(?:人)?|撰文|主笔|执笔|文)",
}
_ROLES = "|".join("(?P<" + name + ">" + expr + ")" for name, expr in _LABELS.items())
# Require a visible separator; "记者获悉" and "编辑部" are not signatures.
_MARKER = re.compile(
    r"(?:(?<![^\s|｜丨/，,；;。！？、(（\[【•·—◆●▶※*])|(?=本期编辑|责任编辑|本期责编))"
    r"(?:" + _ROLES + r")"
    r"(?:[ \t　]*[:：|｜丨/／·—–\-】\]][ \t　]*|[ \t　]+|$)"
)
_PREFIX = " \t　|｜丨/／，,；;。！？、(（[【•·—◆●▶※*-"
_STRIP = " \t　|｜丨/／,，;；、)）】]。"
_INSIDE = re.compile(r"[\u200b\u200c\u200d\ufeff\u2060]")
# A bounded personal signature may contain several aliases. Keep the source's
# spacing and separators, as "张 小宁" is not necessarily two names.
_NAMES = re.compile(r"[\w·•.．\-’'、，,／/|｜丨 \t　]{1,84}\Z")
_PROSE = re.compile(
    r"报道|获悉|表示|提问|回答|说(?:道|明)?$|透露|采访[了时]|在接受|提到|引文|介绍|告诉|注意到|了解到|发现|指出|"
    r"参加了|曾主持|负责统筹|回应了|已删除|已移除|严格把关|今日发布|研讨会|"
    r"发自|现场|发布会|会议|发言人|编辑部|请联系|微信号|公众号|客户端|转载|本文|本期|记者|"
    r"责任编辑|责编|校对|来源|详情|正文|点击|关注|版权|这里|分享|推荐|投稿|阅读原文|往期|"
    r"^(?:根据|据悉|我们|大家|已经|是|在|从|为|请|和|的)"
)
_UNKNOWN = {
    "", "—", "-", "未知", "无", "暂无", "未署名", "未显示", "未标明", "未标注",
    "未注明", "未识别", "不详", "原创", "阅读原文", "暂无署名", "无署名", "未提供",
    "n/a", "unknown",
}
_PLACEHOLDERS = {"[此处配图未能保存]", "（此处配图未能保存）"}


def _clean(s: str) -> str:
    return _INSIDE.sub("", s or "").strip()


def _comparable(s: str) -> str:
    return re.sub(r"\s+", "", _clean(s))


def _missing(value: str) -> bool:
    return _comparable(value).casefold() in _UNKNOWN


def credit_value(credits, key: str) -> str:
    """Use the same missing-value policy for new articles and restored records."""
    value = credits.get(key) if isinstance(credits, dict) else None
    if not isinstance(value, str):
        return ""
    if key == "raw":
        return value.strip()
    # The extractor joins distinct attributions with a full-width semicolon.
    # Do not split a published group or collapse spaces within a pen name.
    return "；".join(s.strip() for s in value.split("；") if not _missing(s))


def credited_editor(credits) -> str:
    """One value for display or presence checks. Keep both roles in the record."""
    return credit_value(credits, "editor") or credit_value(credits, "responsible_editor")


def _valid(value: str, role: str, account: str) -> bool:
    if _missing(value) or not any(c.isalpha() for c in value):
        return False
    if role == "source":
        return len(value) <= 80 and not re.search(r"[！？。<>]|点击|请关注|请联系|https?://", value)
    if _comparable(value) == _comparable(account) or value in _OUTLETS:
        return False
    if not _NAMES.fullmatch(value) or _PROSE.search(value):
        return False
    # Reject long uninterrupted prose that happened to follow a role in text.
    return not re.search(r"[\u3400-\u9fff]{11,}", value)


def _edge_lines(article):
    """Examine only the outer paragraphs and skip image captions and quotes."""
    parts = getattr(article, "parts", None)
    if parts:
        values = (p.value for p in parts if p.kind in ("text", "item"))
    else:
        values = (getattr(article, "body", "") or "",)
    lines = [s.strip() for p in values for s in p.splitlines() if s.strip()]
    for i, line in enumerate(lines):
        if i >= 7 and i < len(lines) - 10:
            continue
        if len(line) <= 512:
            yield i, line, lines[i+1] if i+1 < len(lines) else ""
        else:
            # For flat accessibility text, avoid scanning the entire story or
            # treating truncated strings in the middle as valid name lists.
            yield i, line[:256] + "…", ""
            yield i, "…" + line[-256:], ""


def _matches(line: str, next_line: str, account: str, marks):
    for i, marker in enumerate(marks):
        role = marker.lastgroup
        left = line[:marker.start()].strip(_PREFIX)
        if not i and left and left != "原创":
            # A flattened footer may directly follow the final sentence. Do
            # not treat a reporter being mentioned in running prose as a byline.
            if role not in ("editor", "responsible_editor", "proofreader", "source"):
                continue
            if len(line)-marker.start() > 192:
                continue
            if not marker.group().startswith(("本期", "本文编辑")) and not re.search(
                    r"[。！？…）)\n]\s*$", line[:marker.start()]):
                continue
        stop = marks[i+1].start() if i+1 < len(marks) else len(line)
        tail = line[marker.end():stop]
        value = tail.strip(_STRIP)
        raw = line[marker.start():stop].rstrip(" \t　|｜丨/／，,；;、")
        if not value and marker.end() == len(line) and len(next_line) <= 85:
            value = next_line.strip(_STRIP)
            raw += "\n" + next_line
        elif value:
            # Preserve names from a heading even if UI Automation merged the
            # first paragraph directly after an explicit double-space break.
            short = re.search(r"(?<=\S)[ \t　]{2,}(?=\S.*[。！？])", tail)
            if (not short and role != "source" and tail.rstrip().endswith("。")
                    and re.search(r"[\s，,]|[\u3400-\u9fff]{5,}", value)):
                # HTML normalization can collapse the break before a short
                # bulletin. Do not treat that sentence as a list of names.
                continue
            sep = short or re.search(r"(?<=[^ \t　])(?:[ \t　]{2,}|[。！？])(?=\S.{10,})", value)
            if short or (sep and not _valid(_clean(value), role, account)):
                value = value[:sep.start()].strip(_STRIP)
                raw = line[marker.start():marker.end()] + value
        value = _clean(value)
        if role == "author" and marker.group().strip() == "文" and not re.search(r"[:：|｜丨/／·—–\-]", marker.group()):
            continue
        if _valid(value, role, account):
            yield role, value, raw


def _credits(line: str, next_line: str, account: str):
    marks = list(_MARKER.finditer(line))
    found = list(_matches(line, next_line, account, marks))
    # Preserve original separators and spacing only when the whole line is a
    # signature. Otherwise keep each verified fragment without the article text.
    if (found and len(found) == len(marks) and line.endswith(found[-1][2])
            and not any("\n" in raw for _, _, raw in found)
            and line[:marks[0].start()].strip(_PREFIX) in ("", "原创")):
        for i, (role, value, _) in enumerate(found):
            yield role, value, line if i == 0 else ""
    else:
        yield from found


def extract(article) -> dict[str, str]:
    """Return independent string fields. No inferred identity or alias merging."""
    groups = {name: [] for name in FIELDS}
    account = getattr(article, "account", "") or ""

    def add(key, value):
        if value and value not in groups[key]:
            groups[key].append(value)

    metadata = _clean(getattr(article, "metadata_author", ""))
    if (not _missing(metadata) and _comparable(metadata) != _comparable(account)
            and len(metadata) <= 160 and not re.search(r"https?://|[<>]", metadata)):
        add("metadata_author", metadata)

    header = (getattr(article, "byline_raw", "") or "").strip()
    unlabelled = []
    if header and _comparable(header) != _comparable(account):
        lines = [s.strip() for s in header.splitlines() if s.strip()]
        header_raw = []
        for i, line in enumerate(lines):
            value = re.sub(r"^原创\s+", "", _clean(line))
            if (len(line) > 300 or _comparable(value) == _comparable(account)
                    or _missing(value) or re.search(r"https?://|[<>]", value)):
                continue
            # Preserve the dedicated page byline even for an unknown role or
            # group attribution. Never promote such a role to a personal name.
            header_raw.append(line)
            following = lines[i+1] if i+1 < len(lines) else ""
            found = list(_credits(line, following, account))
            if found:
                for role, name, _ in found:
                    add(role, name)
            elif not _MARKER.search(line) and (not i or not _MARKER.fullmatch(lines[i-1])):
                if (_valid(value, "author", account) and not re.search(
                        r"评论员|审核|统筹|策划|编审|主编|责编|编辑|摄影|制作|运营|监制|编导", value)):
                    unlabelled.append(value)
        add("raw", "\n".join(header_raw))

    for i, line, following in _edge_lines(article):
        if i == 0 and all(_clean(name) in _OUTLETS for name in re.split(r"[、，,/]",line)):
            add("source_hint", _clean(line))
        elif (i==0 and following and not _MARKER.search(line) and not _missing(line) and
              _comparable(line) not in {_comparable(account),_comparable(getattr(article,"title",""))} and
              re.fullmatch(r"[\u3400-\u9fffA-Za-z·][\u3400-\u9fffA-Za-z· 、]{0,14}",_clean(line))):
            # A standalone opening line may be a pen name, a rubric or a
            # place. Offer the literal line for review without assigning a role.
            add("lead_hint", _clean(line))
        for role, value, raw in _credits(line, following, account):
            add(role, value)
            add("raw", raw)
    if not groups["author"]:
        for value in unlabelled:
            add("author", value)
    return {key: ("\n" if key == "raw" else "；").join(items) for key, items in groups.items()}


def has_body(text: str, credits) -> bool:
    """Exclude standalone image notices and bylines, without a minimum length.

    Never change the archived text. Only discard an entire matching line for
    this decision, so even one short sentence next to a real footer survives.
    """
    if not isinstance(text, str):
        return False
    lines = [line for s in text.splitlines() if (line := _clean(s)) and line not in _PLACEHOLDERS]
    hint = credit_value(credits, "source_hint")
    raw = {_clean(s) for s in credit_value(credits, "raw").splitlines()}
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if i == 1 and line == hint:
            continue
        if len(line) > 512:
            return True
        marker = _MARKER.search(line)
        if not marker or line[:marker.start()].strip(_PREFIX) not in ("", "原创"):
            return True
        if marker.group() == "文":
            return True
        if marker.end() == len(line):
            if i < len(lines) and (_missing(lines[i]) or (line in raw and lines[i] in raw)):
                i += 1
            continue
        if line in raw:
            continue
        # A footer may mix credited and missing roles, e.g. 编辑 未标注 校对 小周.
        # Only discard it if every fragment is accounted for.
        marks = list(_MARKER.finditer(line))
        for pos, mark in enumerate(marks):
            end = marks[pos + 1].start() if pos + 1 < len(marks) else len(line)
            value = line[mark.end():end].strip(_STRIP)
            if not _missing(value) and value not in credit_value(credits, mark.lastgroup).split("；"):
                break
        else:
            continue
        # Older records may have no attribution fields at all.
        if not raw and any(part == line for _, _, part in _credits(line, "", "")):
            continue
        return True
    return False


_TEXT_MAGIC = "拾页公开文章文本 v1"
_TEXT_BODY = "\r\n\r\n—— 正文 ——\r\n"


def text_article(article, credits=None) -> bytes:
    """Human-readable UTF-8 with a BOM for Windows. The original body is last."""
    body = getattr(article, "body", "") or ""
    fields = extract(article) if credits is None else credits
    header = [
        f"{_TEXT_MAGIC}（正文 {len(body)} 字）",
        "标题　" + (getattr(article, "title", "") or "未知"),
        "公众号　" + (getattr(article, "account", "") or "未知"),
        "发布日期　" + (getattr(article, "published", "") or "未知"),
        "阅读量　" + (getattr(article, "read", "") or "未知"),
        "原文链接　" + (getattr(article, "url", "") or "未知"),
    ]
    header.extend(label + "　" + (fields.get(key) or "未知") for key, label in FIELDS.items())
    if not body.strip():
        header.append("未取得文字正文")
    return ("\r\n".join(header) + _TEXT_BODY + body).encode("utf-8-sig")


def body_from_text(data: bytes) -> str:
    """Read only our exact own format. Do not count headings as body on resume."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return ""
    head = re.match(re.escape(_TEXT_MAGIC) + r"（正文 ([0-9]{1,10}) 字）\r\n", text)
    if not head:
        return ""
    count = int(head.group(1))
    if count <= 0 or count > len(text)-head.end()-len(_TEXT_BODY):
        return ""
    if not text[:-count].endswith(_TEXT_BODY):
        return ""
    return text[-count:]
