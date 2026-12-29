"""微信公开文章的地址、正文、时间与筛选。只处理公开展示的信息。"""
from __future__ import annotations

import base64
import binascii
import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from html import unescape
from pathlib import Path
import re
import unicodedata
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString, Tag


BEIJING = timezone(timedelta(hours=8))
SITE = "mp.weixin.qq.com"
ARTICLE = re.compile(r"/s/[A-Za-z0-9_-]+/?")
DATES = re.compile(r"(?<!\d)(20\d\d)[年./-]\s*(\d{1,2})[月./-]\s*(\d{1,2})(?:日)?(?!\d)")
TIME = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?!\d)")
COUNTER = re.compile(r"(?:阅读(?:量)?\s*[:：]?\s*)?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*万?\s*[+＋]?)")
MAX_MARKUP = 12 * 1024 * 1024
MAX_ARCHIVE = 150 * 1024 * 1024
MAX_IMAGE = 18 * 1024 * 1024
METRICS = ("like_num", "real_read_num", "old_like_num", "collect_num", "share_num",
           "star_num", "friend_like_num", "video_pv", "video_uv", "ai_summary_uv", "comment_count")


class ArticleError(Exception):
    """可向用户显示的单篇文章错误。"""


def now() -> datetime:
    return datetime.now(BEIJING)


def tidy(text) -> str:
    return " ".join(str(text or "").replace("\u200b", "").replace("\ufeff", "").split())


def folded(value: str) -> str:
    return unicodedata.normalize("NFKC", tidy(value)).casefold()


def normalize_url(value: str, *, allow_album: bool = False) -> str:
    try:
        parts = urlsplit(unescape(value.strip()))
        if (parts.hostname != SITE or parts.scheme not in {"https", "http"} or parts.username
                or parts.password or parts.port is not None):
            return ""
        fields = parse_qs(parts.query, max_num_fields=120)
    except ValueError:
        return ""
    if ARTICLE.fullmatch(parts.path):
        return "https://" + SITE + parts.path.rstrip("/")
    if parts.path == "/s":
        keys = ("__biz", "mid", "idx", "sn")
        needed = ("__biz", "mid", "idx")
    elif allow_album and parts.path == "/mp/appmsgalbum":
        keys = ("__biz", "album_id", "action")
        needed = ("__biz", "album_id")
    else:
        return ""
    values = {k: fields[k][0] for k in keys if fields.get(k) and len(fields[k]) == 1}
    if not all(values.get(k) for k in needed):
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_=/+-]{1,120}", values["__biz"]):
        return ""
    for key in ("mid", "idx", "album_id"):
        if key in values and not re.fullmatch(r"\d{1,30}", values[key]):
            return ""
    if "sn" in values and not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", values["sn"]):
        return ""
    if "action" in values and values["action"] != "getalbum":
        del values["action"]
    return urlunsplit(("https", SITE, parts.path, urlencode(values), ""))


def split_urls(text: str) -> list[str]:
    result = {}
    for link in re.findall(r"""https?://[^\s<>"'，。；【】「」（）]+""", text, re.I):
        clean = normalize_url(link.rstrip(").,;!?]"), allow_album=True)
        if clean:
            result[identity(clean)] = clean
    return list(result.values())


def identity(url: str) -> str:
    parts = urlsplit(url)
    fields = parse_qs(parts.query)
    if "mid" in fields and "idx" in fields and "__biz" in fields:
        return "/".join(fields[k][0] for k in ("__biz", "mid", "idx"))
    return url


def account_id(url: str) -> str:
    return parse_qs(urlsplit(url).query).get("__biz", [""])[0]


def image_url(value: str) -> str:
    try:
        parts = urlsplit(urljoin("https://mp.weixin.qq.com/", unescape(value.strip())))
        host = parts.hostname or ""
        if (parts.scheme not in ("https", "http") or parts.port is not None or parts.username or parts.password
                or not (host.endswith((".qpic.cn", ".qlogo.cn")) or host in {"res.wx.qq.com", "mmbiz.qpic.cn"})):
            return ""
        return urlunsplit(("https", host, parts.path, parts.query, ""))
    except ValueError:
        return ""


def published_at(text: str) -> str:
    found = DATES.search(text)
    if not found:
        return ""
    try:
        day = date(*map(int, found.groups()))
    except ValueError:
        return ""
    at = TIME.search(text, found.end())
    if not at:
        return day.isoformat()
    return f"{day.isoformat()} {int(at[1]):02}:{at[2]}" + (":" + at[3] if at[3] else "")


def read_value(text) -> str:
    match = COUNTER.fullmatch(tidy(text)) if text is not None else None
    if not match:
        return ""
    number = re.sub(r"\s+", "", match[1]).replace("＋", "+")
    return number if "." not in number or "万" in number else ""


def threshold(value: str) -> str:
    value = read_value(value).replace(",", "")
    if not value:
        return "未知"
    is_lower_bound = value.endswith("+")
    abbreviated = "万" in value
    count = float(value.rstrip("+万")) * (10000 if abbreviated else 1)
    if (is_lower_bound and count < 100000) or (abbreviated and count == 100000 and not is_lower_bound):
        return "未知"
    return "是" if count >= 100000 else "否"


def period(name: str, today: date, start: date | None = None, end: date | None = None):
    if name == "指定日期":
        if not start or not end or start > end:
            raise ValueError("请确认开始日期早于或等于结束日期。")
        return start, end
    if name == "全部时间":
        return None, None
    if name == "今天":
        return today, today
    if name == "近一周":
        return today - timedelta(days=6), today
    if name not in ("近一个月", "近一年"):
        raise ValueError("请选择时间范围。")
    months = 12 if name == "近一年" else 1
    year, month = divmod(today.year * 12 + today.month - 1 - months, 12)
    prior = date(year, month + 1, min(today.day, calendar.monthrange(year, month + 1)[1]))
    return prior + timedelta(days=1), today


@dataclass
class Part:
    kind: str
    value: str
    alt: str = ""


@dataclass
class Article:
    title: str
    account: str
    url: str
    published: str
    parts: list[Part]
    read: str = ""
    metrics: dict = field(default_factory=dict)
    source: str = "微信公开网页"
    measured: str = ""
    media: dict[str, bytes] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    read_source: str = ""
    missing_images: int = 0
    byline_raw: str = ""
    metadata_author: str = ""
    references: tuple[str,...] = ()

    @property
    def day(self):
        return date.fromisoformat(self.published[:10]) if self.published else None

    @property
    def body(self):
        return "\n".join(p.value for p in self.parts if p.kind != "image")

    @property
    def key(self):
        return identity(self.url) if self.url else self.account + "\n" + self.published + "\n" + self.title


@dataclass(frozen=True)
class Criteria:
    start: date | None = None
    end: date | None = None
    keywords: str = ""
    title_only: bool = False
    require_all: bool = False
    signature_only: bool = False

    def reason(self, article: Article, *, bylines=None) -> str:
        if self.start or self.end:
            day = article.day
            if not day:
                return "发布日期未知"
            if (self.start and day < self.start) or (self.end and day > self.end):
                return "日期不符"
        words = [folded(word) for word in re.split(r"[,，;；\n]+", self.keywords) if tidy(word)]
        if words:
            if self.signature_only:
                from bylines import extract
                credits=bylines if bylines is not None else extract(article)
                target=folded("\n".join(credits.get(k,"") for k in
                                       ("author","reporter","editor","responsible_editor","proofreader","metadata_author")))
            elif self.title_only:
                target=folded(article.title)
            else:
                target=folded("\n".join((article.title,article.byline_raw,article.metadata_author,article.body)))
            found = all if self.require_all else any
            if not found(word in target for word in words):
                return "关键词不符"
        return ""


def hidden_markup(node: Tag) -> bool:
    return (node.has_attr("hidden") or str(node.get("aria-hidden","")).casefold()=="true" or
            bool(re.search(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:!\s*important)?\s*(?:;|$)",
                           str(node.get("style","")),re.I)))


def parse_parts(root: Tag) -> list[Part]:
    """按文档顺序提取段落与配图，保留标题、引用和列表的语义。"""
    result: list[Part] = []
    pending: list[str] = []
    blocks = {"p", "section", "div", "article", "blockquote", "li", "tr", "pre", "figure",
              "figcaption", "h1", "h2", "h3", "h4", "h5", "h6"}

    def finish(kind):
        text = tidy("".join(pending))
        pending.clear()
        if text:
            result.append(Part(kind, text))

    def visit(node, kind="text"):
        if isinstance(node, NavigableString):
            if type(node) is NavigableString:
                pending.append(str(node))
            return
        if not isinstance(node, Tag) or node.name in {"script", "style", "noscript", "iframe", "object", "template"}:
            return
        if node is not root and hidden_markup(node):
            return
        if node.name == "img":
            addr = image_url(node.get("data-src") or node.get("data-original") or node.get("src", ""))
            if addr:
                finish(kind)
                result.append(Part("image", addr, tidy(node.get("alt", ""))[:150]))
            return
        if node.name in {"br", "hr"}:
            finish(kind)
            return
        is_block = node.name in blocks
        if is_block:
            finish(kind)
        if node.name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            kind = "heading"
        elif node.name in {"blockquote", "li", "figcaption"}:
            kind = {"blockquote": "quote", "li": "item", "figcaption": "caption"}[node.name]
        if node.name == "td":
            pending.append(" ")
        for child in node.children:
            visit(child, kind)
        if is_block:
            finish(kind)

    visit(root)
    finish("text")
    return result


def parse_page(html: str, url: str = "", *, origin: str = "微信公开网页") -> Article:
    document = BeautifulSoup(html, "html.parser")
    region = document.select_one("#js_content, #js_article_content, #js_text_content, #js_share_content")

    def outside_body(node):
        return region is None or (node is not region and all(parent is not region for parent in node.parents))

    def field(*selectors):
        for selector in selectors:
            node = document.select_one(selector)
            if node and outside_body(node):
                text = tidy(node.get("content") if node.name == "meta" else node.get_text(" ", strip=True))
                if text:
                    return text
        return ""

    title = field("#activity-name", "meta[property='og:title']", "#js_msg_title", "article h1")
    name = field("#js_name", "#js_wx_follow_nickname", "#js_profile_qrcode strong",
                 "meta[property='og:article:author']")
    metadata_author=field("meta[name='author']", "meta[property='article:author']")
    byline=""
    for node in document.select("#js_author_name,#js_author,#js_article_author,#js_original_author,#author_name,#author,.rich_media_meta_author,#js_author_name_text"):
        if (not outside_body(node) or hidden_markup(node) or
                any(hidden_markup(parent) or parent.name in {"script","template","noscript","style"} for parent in node.parents)):
            continue
        # Keep lines separated when importing a saved, multi-role byline.
        byline="\n".join(tidy(line) for line in node.get_text(" ",strip=True).splitlines() if tidy(line))
        if byline and folded(byline)!=folded(name):
            break
    if folded(metadata_author)==folded(name):
        metadata_author=""
    if folded(byline)==folded(name):
        byline=""
    canonical = normalize_url(field("meta[property='og:url']")) or normalize_url(url)
    published = published_at(field("#publish_time", "#js_publish_time", "meta[property='article:published_time']"))
    # A public page can state the publication date in a display variable
    # before the browser fills the time element. Ignore any dates in the body.
    if not published and origin=="微信公开网页":
        for script in document.find_all("script"):
            if not outside_body(script):
                continue
            values=script.string or ""
            stamp=re.search(r"""\b(?:var|let|const)\s+(?:createTime|publish_time)\s*=\s*['"]([0-9年月日:. /-]{8,26})['"]""",values)
            if stamp:
                published=published_at(stamp.group(1))
            if not published:
                ts=re.search(r"""\b(?:var|let|const)\s+ct\s*=\s*['"]?([12]\d{9})['"]?\s*;""",values)
                if ts and 1325347200<=int(ts.group(1))<=int(now().timestamp())+86400:
                    published=datetime.fromtimestamp(int(ts.group(1)),BEIJING).strftime("%Y-%m-%d %H:%M:%S")
            if published:
                break
    if not title or not region:
        text = tidy(document.get_text(" ", strip=True))[:900]
        if re.search(r"当前环境异常|完成验证|环境异常|安全验证|请先验证|请在微信客户端打开|请使用微信", text):
            raise ArticleError("微信要求验证或在客户端打开")
        if re.search(r"内容已被删除|该内容已删除|已被作者删除|已停止访问|链接已过期|内容暂时无法查看", text):
            raise ArticleError("原文已失效或暂时无法查看")
        raise ArticleError("页面未提供可识别的完整正文")
    if not canonical and origin != "本地存档":
        raise ArticleError("缺少有效的微信文章地址")
    refs={}
    if origin=="微信公开网页":
        # Only visible, explicitly published hyperlinks are eligible. Do not
        # execute scripts or query private history lists to find more links.
        for node in region.select("a[href], a[data-link], a[data-url], mp-common-share-article[data-url]"):
            if node.find_parent(["script","template","noscript","style"]) or hidden_markup(node) or any(
                    parent is not region and hidden_markup(parent) for parent in node.parents):
                continue
            for key in ("href","data-link","data-url"):
                if not node.get(key):
                    continue
                try:
                    link=normalize_url(urljoin(canonical,node[key]),allow_album=True)
                except (ValueError,TypeError):
                    continue
                if link and identity(link)!=identity(canonical):
                    refs[identity(link)]=link
    elif origin=="本地存档":
        known=document.select_one('meta[name="shiye-version"]')
        previous=(document.select_one("main > header > nav > b#js_name") and
                  document.select_one("main > header > nav > span#js_read_area") and
                  region.name=="article" and region.parent.name=="main" and document.select_one("main > footer"))
        if known or previous:
            for node in region.select('p[data-shiye-placeholder="image"], p.note'):
                if node.get("data-shiye-placeholder")=="image" or tidy(node.get_text())=="[此处配图未能保存]":
                    node.decompose()
    parts = parse_parts(region)
    if not parts:
        raise ArticleError("文章正文为空")
    reading = read_value(field("#js_read_area3", "#js_read_area", "#readNum3", "#readNum"))
    metrics = {}
    for selector, key in (("#likeNum", "like_num"), ("#old_likeNum", "old_like_num"),
                          ("#comment_count", "comment_count"), ("#shareNum", "share_num")):
        value = read_value(field(selector))
        if value:
            metrics[key] = value
    story=Article(title, name, canonical, published, parts, reading, metrics, origin,
                  now().isoformat(timespec="seconds") if origin != "本地存档" else "",
                  byline_raw=byline,metadata_author=metadata_author,references=tuple(refs.values()))
    if origin=="本地存档":
        # Read embedded copies written by the HTML exporter without trying the
        # network. The media layer verifies the decoded raster before saving it.
        references={p.value for p in parts if p.kind=="image"}
        for img in region.find_all("img"):
            key=image_url(img.get("data-src") or img.get("data-original") or "")
            if not key or key not in references or key in story.media:
                continue
            prefix,_,encoded=img.get("src","").partition(",")
            if not re.fullmatch("data:image/(?:jpeg|png|gif|webp|bmp|avif);base64",prefix,re.I):
                continue
            if not encoded or len(encoded)>4*((MAX_IMAGE+2)//3):
                continue
            try:
                picture=base64.b64decode(encoded,validate=True)
            except (binascii.Error,ValueError):
                continue
            if 0<len(picture)<=MAX_IMAGE:
                story.media[key]=picture
    return story


def saved_page(path: Path) -> Article:
    archive = path.suffix.lower() in (".mhtml", ".mht")
    if path.stat().st_size > MAX_ARCHIVE:
        raise ArticleError("存档文件过大")
    data = path.read_bytes()
    images = {}
    html = data
    url = ""
    if archive:
        mail = BytesParser(policy=policy.default).parsebytes(data)
        html = b""
        for part in mail.walk():
            location = str(part.get("Content-Location", ""))
            if part.get_content_type() == "text/html" and not html:
                html = part.get_payload(decode=True) or b""
                url = normalize_url(location)
                continue
            key = image_url(location)
            if key:
                payload = part.get_payload(decode=True)
                if payload and len(payload) <= MAX_IMAGE:
                    images[key] = payload
        if not html or len(html) > MAX_MARKUP:
            raise ArticleError("网页存档中找不到可读的正文")
    try:
        markup = html.decode("utf-8-sig")
    except UnicodeDecodeError:
        markup = html.decode("gb18030", "replace")
    article = parse_page(markup, url, origin="本地存档")
    article.media.update(images)
    return article


def archive_files(sources: list[Path]) -> list[Path]:
    selected = {}
    order = {".mhtml": 0, ".mht": 1, ".html": 2, ".htm": 3}
    for source in sources:
        for path in source.rglob("*") if source.is_dir() else [source]:
            suffix = path.suffix.lower()
            if path.is_symlink() or suffix not in order or not path.is_file():
                continue
            if source.is_dir() and path.name in {"内容分析.html","文章目录.html"} and (path.parent/"文章").is_dir():
                continue
            stem = str(path.with_suffix("")).casefold()
            other = selected.get(stem)
            if not other or order[suffix] < order[other.suffix.lower()]:
                selected[stem] = path
    return sorted(selected.values(), key=lambda p: p.name, reverse=True)
