"""Create standalone, script-free article copies in a new job directory."""
from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
import os
import re
import tempfile
from urllib.parse import quote

from articles import Article, ArticleError, threshold, tidy
from bylines import extract,text_article,has_body


def safe_name(value, limit=72):
    value = re.sub(r'[\x00-\x1f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]', " ", tidy(value))
    value = tidy(value).strip(" .")[:limit].rstrip(" .") or "未命名"
    if re.fullmatch(r"(?:CON|AUX|PRN|NUL|COM\d|LPT\d)(?:\..*)?", value, re.I):
        value = "_" + value
    return value


def new_folder(root: Path, base: str):
    root.mkdir(parents=True,exist_ok=True)
    serial = 1
    while True:
        path = root / (base if serial == 1 else base + f" ({serial})")
        try:
            path.mkdir()
            return path
        except FileExistsError:
            serial += 1


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="shiy_", suffix=".tmp", delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def address(value):
    return quote(str(value).replace("\\", "/"), safe="/-._~")


def md_text(value):
    return re.sub(r"([\\\[\]*_\x60~!#|])", r"\\\1", escape(str(value), quote=False))


STYLE = """
:root{color-scheme:light}*{box-sizing:border-box}body{margin:0;color:#1b3136;background:#f2f5f4;
font:17px/1.9 "Microsoft YaHei","PingFang SC",sans-serif;overflow-wrap:anywhere}
main{width:min(780px,100%);padding:44px 55px 60px;background:white;margin:26px auto;border-radius:15px}
h1,h2{line-height:1.45;letter-spacing:-.02em}h1{font-size:1.75em;margin:0 0 16px}h2{font-size:1.23em}
header{padding-bottom:22px;border-bottom:1px solid #e5eeeb;margin-bottom:30px}
a{color:#086b5b;text-underline-offset:.22em}small,footer,.note,figcaption{color:#60757c;font-size:14px}
nav{display:flex;gap:9px 18px;flex-wrap:wrap;font-size:14px;color:#60757c}
blockquote{margin:20px 0;background:#f1f7f5;padding:15px 20px;border-left:3px solid #118474}
img{max-width:100%;height:auto;display:block;margin:18px auto}
article p{white-space:pre-wrap;margin:1em 0}footer{border-top:1px solid #dce4e1;margin-top:30px;padding-top:18px}
.entry{padding:17px 0;border-bottom:1px solid #dce4e1}.entry h2{margin:4px 0 9px}b{color:#0d6559}
@media(max-width:640px){body{font-size:16px}main{margin:0;padding:24px 20px;border-radius:0}}
@media print{main{margin:0;width:100%;padding:0}body{background:white}img{max-height:240mm}}
"""

INDEX_STYLE = """
.entries .entry{content-visibility:auto;contain-intrinsic-size:auto 136px}
.entry[data-reach="high"] .read{font-weight:700;color:#076551}
.entry[data-reach="unknown"] .read{color:#956015}
.choice{position:absolute;opacity:0;width:1px;height:1px;margin:0}
.choice+label{display:inline-block;background:#edf4f2;color:#275550;font-size:14px;
 border:1px solid transparent;cursor:pointer;padding:6px 14px;margin:0 8px 10px 0;border-radius:9px}
.choice:checked+label{color:white;background:#0d6e5d}
.choice:focus-visible+label{outline:3px solid #c08b33;outline-offset:2px}
#only-high:checked~.entries .entry:not([data-reach="high"]),
#only-unknown:checked~.entries .entry:not([data-reach="unknown"]){display:none}
.indexhint{font-size:14px;color:#60757c;margin:0 0 8px}
.to-top{position:fixed;bottom:22px;right:24px;padding:6px 14px;font-size:14px;background:white;
 border:1px solid #d1e2dc;border-radius:12px;box-shadow:0 2px 9px #14272c0d;text-decoration:none}
@media print{.to-top,.choice,.choice+label,.indexhint{display:none}.entries .entry{content-visibility:visible}}
"""


def html_page(title, contents, metadata="", extra_style=""):
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            'img-src data:; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
            f"<title>{escape(title)}</title>{metadata}<style>{STYLE}{extra_style}</style></head>"
            f"<body><main>{contents}</main></body></html>").encode("utf-8")


@dataclass
class Entry:
    title: str
    account: str = ""
    url: str = ""
    published: str = ""
    read: str = ""
    metrics: dict = field(default_factory=dict)
    measured: str = ""
    source: str = ""
    state: str = ""
    files: dict = field(default_factory=dict)
    images: int = 0
    wanted: int = 0
    count: bool = True
    note: str = ""
    read_source: str = ""
    body_chars: int = 0
    bylines: dict = field(default_factory=dict)
    body: str = ""
    @property
    def high(self):
        return threshold(self.read)


def entry_for(a: Article, *, credits=None):
    return Entry(a.title, a.account, a.url, a.published, a.read, a.metrics, a.measured, a.source,
                 body_chars=len(a.body), read_source=a.read_source,bylines=extract(a) if credits is None else credits)


def reading_info(a):
    return ("阅读 " + a.read) if a.read else "阅读量未知"


def html_article(a, types, note):
    metadata = (f'<meta property="og:url" content="{escape(a.url)}">'
                f'<meta property="og:title" content="{escape(a.title)}">'
                '<meta name="shiye-version" content="1.2">')
    if a.metadata_author:
        metadata+=f'<meta name="author" content="{escape(a.metadata_author)}">'
    byline=f'<span id="js_author_name">{escape(a.byline_raw)}</span>' if a.byline_raw else ""
    link = f'<a href="{escape(a.url)}" rel="noreferrer">微信原文 ↗</a>' if a.url else ""
    meta = (f'<header><h1 id="activity-name">{escape(a.title)}</h1><nav>'
            f'<b id="js_name">{escape(a.account)}</b>{byline}'
            f'<time id="publish_time">{escape(a.published or "发布日期未知")}</time>'
            f'<span id="js_read_area">{escape(reading_info(a))}</span>{link}</nav></header>')
    chunks = [meta, '<article id="js_content">']
    for p in a.parts:
        if p.kind == "image":
            if p.value not in types:
                chunks.append('<p class="note" data-shiye-placeholder="image">[此处配图未能保存]</p>')
                continue
            mime = {"jpg":"jpeg"}.get(types[p.value], types[p.value])
            data = b64encode(a.media[p.value]).decode("ascii")
            chunks.append(f'<img alt="{escape(p.alt or "正文配图")}" data-src="{escape(p.value)}" '
                          f'src="data:image/{mime};base64,{data}">')
        else:
            tag = {"quote":"blockquote", "caption":"figcaption", "heading":"h2"}.get(p.kind, "p")
            chunks.append(f'<{tag}>' + ("• " if p.kind == "item" else "") + escape(p.value) + f'</{tag}>')
    foot = " · ".join(x for x in [a.source, a.measured, note] if x)
    chunks.append(f'</article><footer>{escape(foot)}</footer>')
    return html_page(a.title, "".join(chunks), metadata)


def markdown(a, types, root, stem, note):
    pieces = ["# " + md_text(a.title), " · ".join(md_text(s) for s in (a.account, a.published, reading_info(a)) if s)]
    if a.byline_raw:
        pieces.append("页眉署名　"+md_text(a.byline_raw))
    if a.metadata_author and a.metadata_author!=a.byline_raw:
        pieces.append("网页标注作者　"+md_text(a.metadata_author))
    if a.url:
        pieces.append(f"[微信原文](<{a.url}>)")
    saved = {}
    folder = root / (stem + "_配图")
    for p in a.parts:
        if p.kind == "image":
            if p.value not in types:
                if "已按选择仅保存文字" not in note:
                    pieces.append("（此处配图未能保存）")
                continue
            if p.value not in saved:
                folder.mkdir(exist_ok=True)
                path = folder / (f"{len(saved)+1:03d}." + types[p.value])
                atomic(path, a.media[p.value])
                saved[p.value] = address(path.relative_to(root))
            pieces.append(f"![{md_text(p.alt or '正文配图')}]({saved[p.value]})")
        else:
            marker = {"heading":"## ", "item":"- ", "quote":"> "}.get(p.kind, "")
            pieces.append(marker + md_text(p.value))
    pieces.extend(["---", " · ".join(md_text(s) for s in (a.source, a.measured, note) if s)])
    return ("\n\n".join(pieces) + "\n").encode("utf-8")


def export_story(a: Article, row: Entry, job_dir: Path, formats, types):
    base = safe_name((a.published[:10] or "日期未知") + "  " + a.title, min(82, max(15, 212-len(str(job_dir)))))
    folder = job_dir / "文章"
    folder.mkdir(exist_ok=True)
    stem, serial = base, 1
    while any((folder/(stem+"."+ext)).exists() for ext in formats):
        serial += 1
        stem = base + f" ({serial})"
    errors = []
    for fmt in formats:
        path = folder / (stem + "." + fmt)
        try:
            if fmt == "html":
                data = html_article(a,types,row.note)
            elif fmt == "md":
                data = markdown(a,types,folder,stem,row.note)
            elif fmt == "txt":
                if not has_body(a.body,row.bylines):
                    errors.append("没有可用于文本分析的正文")
                    continue
                data = text_article(a,row.bylines)
            elif fmt == "pdf":
                from printing import pdf_article
                data = pdf_article(a,types,row.note)
            else:
                continue
            atomic(path, data)
            row.files[fmt] = path.relative_to(job_dir).as_posix()
        except Exception as exc:
            why = str(exc) if isinstance(exc,ArticleError) else type(exc).__name__
            errors.append(fmt.upper()+" 未保存（"+why+"）")
    return errors


def filter_controls(levels):
    if not levels:
        return ""
    switches=[("all","全部",len(levels)),("high","10万+",levels.count("high")),
              ("unknown","待确认",levels.count("unknown"))]
    controls=[]
    for key,label,n in switches:
        if n:
            selected=" checked" if key=="all" else ""
            controls.append(f'<input class="choice" type="radio" id="only-{key}" name="view"{selected}>'
                            f'<label for="only-{key}">{label}　{n:,}</label>')
    if levels.count("unknown"):
        controls.append('<p class="indexhint">待确认表示微信未显示阅读量，或显示值不足以判断是否达到 10万+。</p>')
    if len(levels)>10:
        controls.append('<a class="to-top" href="#catalog">回到筛选 ↑</a>')
    return "".join(controls)


def index_file(root, title, note, rows, errors, report):
    from columns import editor_label
    items=[f'<header><small>拾页　/　微信公众号文章</small><h1>{escape(title)}</h1>'
           f'<p>{escape(note)}</p>']
    if (root/"内容分析.html").is_file():
        items.append('<a href="内容分析.html">一起查看编辑、阅读量和正文</a>　')
    if report:
        items.append(f'<a href="{address(report.name)}">打开 Excel 统计表</a>')
    selected=[row for row in rows if row.count]
    levels=[{"是":"high","否":"normal","未知":"unknown"}[row.high] for row in selected]
    items.append('</header><div id="catalog" role="group" aria-label="按阅读量筛选文章">')
    items.append(filter_controls(levels))
    items.append('<div class="entries">')
    for row,level in zip(selected,levels):
        editor=editor_label(row.bylines)
        credit=f'　编辑 {escape(editor)}' if editor else ""
        links = [f'<a href="{address(path)}">{fmt.upper()}</a>' for fmt,path in row.files.items()]
        if row.url:
            links.append(f'<a href="{escape(row.url)}" rel="noreferrer">微信原文 ↗</a>')
        items.append(f'<section class="entry" data-reach="{level}"><small>{escape(row.published or "日期未知")}　'
                     f'{escape(row.account)}{credit}　<span class="read">阅读 {escape(row.read or "未知")}</span></small>'
                     f'<h2>{escape(row.title)}</h2><nav>{"".join(links)}'
                     f'<span>{escape(row.state)}　{escape(row.note)}</span></nav></section>')
    items.append('</div></div>')
    if errors:
        items.append('<h2>需要留意</h2><ul>'+''.join(f'<li>{escape(x)}</li>' for x in errors)+'</ul>')
    items.append('<footer>阅读量按本次看到的值记录。离线存档中的数字仅代表存档时的显示值。</footer>')
    atomic(root/"文章目录.html",html_page(title,"".join(items),extra_style=INDEX_STYLE))
