"""Export the articles actually saved in this job as a self-contained offline reader."""
from __future__ import annotations

from base64 import b64encode
from hashlib import sha256
from html import escape
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import quote

from articles import normalize_url, published_at, read_value, threshold
from bylines import FIELDS, has_body, credited_editor, credit_value
from columns import SPECS, editor_label, schema
from fieldview import TABLE_CSS, TABLE_HTML, TABLE_JS


_ROLES = tuple((key, FIELDS.get(key, "首行短句（待核）")) for key in (
    "editor", "responsible_editor", "author", "reporter", "proofreader",
    "source", "lead_hint", "metadata_author", "source_hint", "raw",
))
_FORMATS = ("txt", "md", "html", "pdf")
_SAMPLE = "只收录本次有正文且已保存的文章。署名按刊出的文字归类，保留并列署名及化名，不推断真实身份。"
_PARTIAL = "本次采集未完成，以下仅为已保存的样本。"


def _value(text):
    return text.strip() if isinstance(text, str) else ""


def _local_links(root, files):
    """Allow only relative, generated article formats. Never interpret a path as a URL."""
    links = {}
    for fmt in _FORMATS:
        raw = str(files.get(fmt) or "").replace("\\", "/")
        path = PurePosixPath(raw)
        if (path.is_absolute() or re.search(r'[:\x00-\x1f]', raw) or
                any(x in {"", ".", ".."} or x != x.rstrip(" .") for x in raw.split("/")) or
                path.suffix.lower() != "." + fmt):
            continue
        try:
            if not (root / path).resolve().is_relative_to(root):
                continue
        except (ValueError, RuntimeError, OSError):
            continue
        links[fmt] = quote(path.as_posix(), safe="/-._~")
    return links


def _records(root, rows):
    records = []
    for row in rows:
        files = getattr(row, "files", None)
        body = getattr(row, "body", None)
        if not isinstance(body, str) or not files or not getattr(row, "count", True):
            continue
        source = getattr(row, "bylines", None) or {}
        if not has_body(body,source):
            continue
        bylines = {}
        for key, _ in _ROLES:
            value = credit_value(source,key)
            if value:
                bylines[key] = value
        published = _value(getattr(row, "published", None))
        stamp = published_at(published)
        read = read_value(getattr(row,"read",""))
        metrics = getattr(row,"metrics",{}) or {}
        records.append({
            "title": _value(row.title) or "未命名文章",
            "account": _value(getattr(row, "account", "")) or "未知",
            "day": stamp[:10], "published": published if stamp else "未知",
            "url": normalize_url(_value(getattr(row, "url", ""))),
            "files": _local_links(root, files), "bylines": bylines,
            "read": read or "未知", "high": threshold(read), "editor": editor_label(bylines),
            "like_num": read_value(metrics.get("like_num")), "old_like_num": read_value(metrics.get("old_like_num")),
            "read_source": (_value(getattr(row,"read_source","")) or _value(getattr(row,"source",""))) if read else "",
            "measured": _value(getattr(row,"measured","")), "state": _value(getattr(row,"state","")),
            "body": body, "chars": len(body),
        })
    # The sort is stable for same-day items with no explicit publication time.
    records.sort(key=lambda r: published_at(r["published"]), reverse=True)
    return records


def _combined(title, records, counts, complete):
    yield title + "　/　合并正文"
    yield "收录 " + str(counts["texts"]) + " 篇　明确标注编辑或责任编辑 " + str(counts["editors"]) + " 篇"
    yield _SAMPLE
    if not complete:
        yield _PARTIAL
    if not records:
        yield "本次没有同时取得正文并保存文件的文章。"
    for i, item in enumerate(records, 1):
        yield "\n" + "─" * 48
        yield f'【{i:04d}】{item["title"]}'
        yield "公众号\t" + item["account"]
        yield "发布时间\t" + item["published"]
        yield "阅读量\t" + item["read"]
        for key, label in _ROLES:
            if key in item["bylines"] or key in ("editor", "responsible_editor"):
                yield label + "\t" + item["bylines"].get(key, "未知")
        yield "原文链接\t" + (item["url"] or "未知")
        yield "\n" + item["body"]


def _digest(text):
    return b64encode(sha256(text.encode("utf-8")).digest()).decode("ascii")


def export_corpus(root: Path, title: str, rows: list, complete: bool) -> dict:
    """Write a local HTML reader and a merged UTF-8 text file from in-memory rows."""
    from publish import atomic

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    records = _records(root, rows)
    title = _value(title) or "公众号文章"
    counts = {"texts": len(records), "editors": sum(
        bool(credited_editor(r["bylines"])) for r in records)}
    merged = "\n".join(_combined(title, records, counts, complete)) + "\n"
    atomic(root / "合并正文.txt", merged.encode("utf-8"))
    del merged

    # Encode text as a non-executable JSON data block. Escape markup delimiters
    # even inside JSON strings. Only the fixed, hashed viewer can run.
    data = json.dumps({"rows": records, "labels": _ROLES, "title": title, "columns":schema(SPECS),
                       "sample": _SAMPLE, "warning": "" if complete else _PARTIAL},
                      ensure_ascii=False, separators=(",", ":"))
    data = data.translate({ord("<"): r"\u003c", ord(">"): r"\u003e", ord("&"): r"\u0026",
                           0x2028: r"\u2028", 0x2029: r"\u2029"})
    csp = (f"default-src 'none'; script-src 'sha256-{_digest(_JS)}'; "
           f"style-src 'sha256-{_digest(_CSS)}'; base-uri 'none'; form-action 'none'; "
           "object-src 'none'; connect-src 'none'; frame-src 'none'")
    safe = escape(title)
    days = [r["day"] for r in records if r["day"]]
    period = ("日期未知" if not days else days[0] if days[0] == days[-1] else days[-1] + " — " + days[0])
    notice = "" if complete else f'<p class="partial">{_PARTIAL}</p>'
    grid = TABLE_HTML.replace('<section id="fieldPane"', '<section id="fieldPane" hidden', 1)
    page = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        '<meta name="referrer" content="no-referrer">'
        '<meta name="shiye-view" content="reader-1.3">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{safe} · 内容分析</title><style>{_CSS}</style></head><body>'
        '<header><div class="brand"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M3 4h6l3 2 3-2h6v15h-6l-3 2-3-2H3ZM12 6v15"/></svg>'
        '拾页<span class="divider"></span><span>内容分析</span></div>'
        '<a href="合并正文.txt" download="合并正文.txt">全部合并正文 ↓</a></header>'
        '<main><section class="summary"><div class="identity">'
        f'<h1>{safe}</h1><span class="period">{period}</span></div>'
        '<dl class="figures">'
        f'<div><dt>已收录</dt><dd>{len(records):,}<small> 篇</small></dd></div>'
        f'<div><dt>有编辑署名</dt><dd>{counts["editors"]:,}</dd></div>'
        f'<div><dt>编辑未知</dt><dd>{len(records)-counts["editors"]:,}</dd></div>'
        f'</dl></section>{notice}<p class="scope">{_SAMPLE}</p>'
        f'{_CONTROLS}{grid}</main><script id="corpus" type="application/json">{data}</script>'
        f'<script>{_JS}</script></body></html>'
    )
    atomic(root / "内容分析.html", page.encode("utf-8"))
    return counts


_CONTROLS = """
<noscript>请启用浏览器的脚本功能，或打开同一文件夹中的合并正文.txt。</noscript>
<section class="filters" aria-label="筛选文章">
  <label>发布日期<select id="day"></select></label>
  <label>署名或线索<select id="role">
    <option value="either">编辑及责任编辑</option><option value="editor">编辑</option>
    <option value="responsible_editor">责任编辑</option>
    <option value="lead_hint">首行短句（待核）</option>
  </select></label>
  <label><span id="sigLabel">刊出署名</span><select id="signature"></select></label>
  <label>搜索范围<select id="scope">
    <option value="both">标题和正文</option><option value="title">只查标题</option>
    <option value="body">只查正文</option>
  </select></label>
  <label class="query">关键词<input id="q" type="search" maxlength="240" placeholder="输入关键词搜索" autocomplete="off" spellcheck="false"></label>
  <button id="clear" type="button">清除筛选</button>
  <div class="export">
    <div class="views" aria-label="切换内容视图" role="group">
      <button type="button" id="viewReader" aria-pressed="true">阅读正文</button>
      <button type="button" id="viewTable" aria-pressed="false">字段对照与导出</button>
    </div>
    <span id="exportHelp">可在「字段对照与导出」中只选标题、编辑、阅读量</span>
    <button id="exportTxt" type="button" disabled>导出全文 TXT（0 篇）</button>
  </div>
</section>
<div class="workspace">
  <section id="catalog" aria-label="文章目录" tabindex="-1">
    <div class="railhead"><h2>文章目录</h2><span id="count" aria-live="polite"></span></div>
    <div id="list" role="list"></div>
    <nav id="pager" aria-label="翻页"><button id="back">上一页</button><span id="page"></span><button id="forward">下一页</button></nav>
  </section>
  <article id="reader" tabindex="-1" aria-label="正文与署名">
    <div id="empty" hidden><strong id="emptyText"></strong><p id="suggestion"></p></div>
    <div id="detail" hidden>
      <nav class="turn" aria-label="阅读导航">
        <span id="ordinal"></span><a class="to-list" href="#catalog">返回目录</a>
        <button id="prev">上一篇</button><button id="next">下一篇</button>
      </nav>
      <div class="paper">
        <div id="meta"></div><h2 id="headline"></h2>
        <dl id="credits"></dl><details id="extra"><summary>查看署名原文与来源</summary><dl id="original"></dl></details>
        <nav id="links" aria-label="本地文件和微信原文"></nav>
        <div id="body"></div>
      </div>
    </div>
  </article>
</div>
"""

_CSS = """
:root{color-scheme:light;--ink:#172f2a;--muted:#536a61;--accent:#096b55;--rule:#d8ded6;--paper:#fffefa;--mist:#e8f3ee}
*{box-sizing:border-box}
body{margin:0;background:#f5f4ee;color:var(--ink);font:15px/1.58 "Microsoft YaHei UI","PingFang SC",sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
[hidden]{display:none!important}
button,select,input{font:inherit;color:inherit;background:white;border:1px solid #cdd8d0;border-radius:6px;padding:8px 10px;max-width:100%;min-width:0}
button,select{cursor:pointer}
button:hover:not(:disabled),select:hover{background:#f0f8f4;border-color:#76a393}
button:disabled{opacity:.45;cursor:default}
:focus-visible{outline:3px solid #b27929;outline-offset:2px}
a{color:var(--accent);text-decoration-thickness:1px;text-underline-offset:4px}
a:hover{text-decoration-thickness:2px}
h1,h2,p,dl,dd{margin:0}
header,.brand,.summary,.figures,.turn,.railhead,#pager,#links{display:flex;align-items:center}
header{justify-content:space-between;gap:12px;padding:15px max(4vw,calc((100vw - 1540px)/2));background:#103c34;color:#fffdf6}
header a{color:#fffdf6;font-size:14px;text-decoration:none}
header a:hover{text-decoration:underline}
.brand{font-weight:700;letter-spacing:.045em;gap:10px;font-size:19px}
.brand svg{color:#a8dbc2}
.brand span{font-size:15px;font-weight:400;letter-spacing:.08em}
.divider{height:17px;border-left:1px solid #609183;margin:0 5px}
main{max-width:1540px;width:92%;margin:0 auto;padding:26px 0 38px}
.summary{justify-content:space-between;gap:20px;flex-wrap:wrap}
.identity{flex:1 1 330px;min-width:0}
h1{font-size:clamp(24px,2.6vw,37px);font-family:"STSong","SimSun",serif;line-height:1.24;letter-spacing:.02em}
.period,.scope,#meta,.turn,#count,#pager,details{font-size:13px;color:var(--muted)}
.period{display:block;letter-spacing:.04em;margin-top:5px}
.figures{gap:19px}
.figures div{min-width:90px;padding-left:18px;border-left:1px solid #c9d1c6}
.figures dt{font-size:13px;color:var(--muted)}
.figures dd{font-size:26px;color:#0b5a48;font-weight:700;line-height:1.35}
.figures small{font-size:13px;font-weight:400}
.scope{margin-top:12px}
.partial{margin-top:14px;font-size:14px;padding:7px 14px;border-left:3px solid #b58136;color:#7a5014;background:#fff2d7}
.filters{display:grid;grid-template-columns:1.15fr 1.1fr 1.4fr 1fr 1.65fr auto;align-items:end;gap:11px;margin:16px 0 20px;padding-top:14px;border-top:1px solid var(--rule)}
label{display:grid;gap:5px;min-width:0;color:var(--muted);font-size:13px}
.export{grid-column:1/-1;display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:12px;font-size:13px;color:var(--muted)}
.views{display:flex;align-items:center;gap:3px;padding:3px;background:#e3ebe6;border-radius:9px;margin-right:auto}
.views button{color:#35625a;font-size:14px;padding:7px 14px;background:transparent;border:1px solid transparent}
.views button[aria-pressed=true]{background:#fff;border:1px solid #c0d8cf;color:#086450;font-weight:650}
#exportTxt{background:#0b5a48;border-color:#0b5a48;color:white;padding:8px 16px;font-size:14px}
#exportTxt:enabled:hover{background:#063f33}
#exportTxt:disabled{opacity:.5;cursor:not-allowed}
select,input,#clear{width:100%;height:41px;font-size:14px;color:var(--ink)}
#clear{background:#135647;color:white;border-color:#135647}
#clear:hover{background:#0d463a}
.workspace{display:grid;grid-template-columns:minmax(285px,32%) minmax(0,1fr);background:var(--paper);border:1px solid #d3dcd2;border-radius:10px;overflow:hidden}
#catalog,#reader{height:clamp(530px,77vh,950px);min-width:0;scroll-margin-top:12px}
#catalog{display:flex;flex-direction:column;border-right:1px solid var(--rule);background:#fdfdfa}
#reader,#list{overflow-y:auto;scrollbar-color:#b9c9c0 transparent}
#list{min-height:0;flex:1}
#list:empty:after{content:"没有可显示的文章";display:block;padding:26px;color:var(--muted)}
.railhead,.turn,#pager{min-height:54px;padding:10px 19px;gap:8px;border-bottom:1px solid var(--rule);background:#fcfcf8}
.railhead,#pager{justify-content:space-between}
.railhead h2{font-size:16px}
.turn{position:sticky;top:0;z-index:1}
#ordinal{margin-right:auto}
.turn button,#pager button{font-size:13px;padding:5px 10px}
.to-list{display:none}
#pager{border-top:1px solid var(--rule);border-bottom:0}
.item{display:block;width:100%;text-align:left;border:0;border-bottom:1px solid #e1e7df;border-radius:0;background:transparent;padding:16px 20px;line-height:1.5}
.item:hover:not(:disabled){background:#f0f6f2;border-color:#e1e7df}
.item:focus-visible{outline-offset:-3px}
.item[aria-current="true"]{background:var(--mist);box-shadow:inset 4px 0 #11705b}
.item strong{font-size:15px;font-weight:600;display:block;width:100%;margin:5px 0 6px;overflow-wrap:anywhere}
.item small{display:block;color:var(--muted);font-size:12px}
.item .sign{color:#256353}
.paper{max-width:850px;margin:auto;padding:35px clamp(22px,4vw,67px) 64px}
#headline{font-family:"STSong","SimSun",serif;font-size:clamp(23px,2.1vw,32px);line-height:1.42;margin:10px 0 19px}
#credits,#original{display:grid;grid-template-columns:max-content 1fr;align-items:baseline;gap:5px 13px;font-size:14px}
#credits dt,#original dt{color:var(--muted)}
#credits dd,#original dd{white-space:pre-wrap}
#original{padding:12px 14px;margin:8px 0;background:#f4f5ed}
details{margin-top:10px}
summary{cursor:pointer}
#links{flex-wrap:wrap;gap:8px 17px;margin:17px 0 22px;padding-bottom:20px;border-bottom:1px solid var(--rule);font-size:14px}
#body{white-space:pre-wrap;font:17px/1.95 "Microsoft YaHei","PingFang SC",sans-serif;letter-spacing:.015em}
mark{background:#ffe4a0;color:#402d0b}
#empty{padding:70px 26px;text-align:center;color:var(--muted)}
#empty strong{font-size:21px;color:var(--ink)}
#empty p{margin-top:8px}
@media(max-width:1120px){.filters{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:790px){
 .export{flex-direction:column;gap:6px}#exportTxt{width:100%}
 header{padding:13px 4%}.brand{gap:6px;font-size:17px}.brand span,header a{font-size:13px}
 main{padding-top:18px}.summary{gap:12px}.figures{gap:0;width:100%;justify-content:space-between}
 .figures div{min-width:0;flex:1;padding-left:12px}.figures div:first-child{padding:0;border:0}
 .figures dd{font-size:22px}.workspace{display:block}#catalog{height:auto;max-height:390px;border-right:0;border-bottom:2px solid #aac3b3}
 #reader{height:auto;overflow:visible}.turn,.railhead,#pager{padding:9px 14px;min-height:46px}
 .paper{padding:24px 20px 40px}.item{padding:12px 17px}.to-list{display:block}
 .turn{flex-wrap:wrap;background:#fafbf6}.turn button{padding:5px 8px}
 .filters{grid-template-columns:repeat(2,minmax(0,1fr))}.query{grid-column:1/-1}#clear{grid-column:1/-1}
 #body{font-size:16px}
}
@media print{.summary,.filters,header,.scope,.partial,#catalog,.turn,#links{display:none}main,.paper,.workspace,#reader{display:block;border:0;overflow:visible;width:auto;height:auto;padding:0;margin:0}#body{font-size:12pt}body{background:white}}
"""

_CSS+=TABLE_CSS

_JS = TABLE_JS+r"""
"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const {rows, labels, title, sample, warning, columns} = JSON.parse($("corpus").textContent);
  $("corpus").remove();
  const grid=mountTable(columns,["title","editor","read"],false);
  const work=document.querySelector(".workspace");
  function viewTable(show){
    $("viewReader").setAttribute("aria-pressed",String(!show));
    $("viewTable").setAttribute("aria-pressed",String(show));
    $("exportTxt").hidden=show;
    $("exportHelp").textContent=show?"只导出当前选中的列，原始文件保持不变":"可在「字段对照与导出」中只选标题、编辑、阅读量";
    $("fieldPane").hidden=!show;
    work.hidden=show;
    if(show){update();} else {drawList();read(pos,false);}
  }
  $("viewTable").onclick=()=>viewTable(true);
  $("viewReader").onclick=()=>viewTable(false);
  const day = $("day"), role = $("role"), sig = $("signature"), query = $("q"), scope = $("scope");
  const label = new Map(labels);
  const size = 40, missing = "未知";
  let hits = [], pos = 0, page = 0, needle = "", names = [], timer;
  const format = n => n.toLocaleString("zh-CN");
  function el(tag, text) {
    const obj = document.createElement(tag);
    if (text !== undefined) obj.textContent = text;
    return obj;
  }
  function option(menu, text, value) {
    const node = el("option", text);
    node.value = value;
    menu.append(node);
  }
  function link(text, url) {
    const a = el("a",text);
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.referrerPolicy = "no-referrer";
    $("links").append(a);
  }
  function marked(node, text, field) {
    node.replaceChildren();
    if (!needle || scope.value !== "both" && scope.value !== field) {
      node.textContent = text; return;
    }
    const folded = text.toLowerCase();
    if (text.length !== folded.length) { node.textContent = text; return; }
    let start = 0;
    for (let n = 0; n < 200; n++) {
      const i = folded.indexOf(needle, start);
      if (i < 0) break;
      node.append(text.slice(start, i), el("mark",text.slice(i, i + needle.length)));
      start = i + needle.length;
    }
    node.append(text.slice(start));
  }
  function signed(r) {
    const b = r.bylines;
    if (role.value !== "either") return b[role.value] ? [b[role.value]] : [];
    return [...new Set([b.editor, b.responsible_editor].filter(Boolean))];
  }
  function match(r) {
    if (day.value && (r.day || missing) !== day.value) return false;
    return !needle || (scope.value !== "body" && r.title.toLowerCase().includes(needle))
           || (scope.value !== "title" && r.body.toLowerCase().includes(needle));
  }
  const days = new Map();
  for (const r of rows) days.set(r.day || missing, (days.get(r.day || missing) || 0) + 1);
  option(day, "全部日期", "");
  for (const [d,n] of days) option(day, d + " · " + n + " 篇", d);

  function signatures(base, old) {
    const counts = new Map();
    let unknown = 0;
    for (const r of base) {
      const list = signed(r);
      if (!list.length) unknown++;
      for (const name of list) counts.set(name,(counts.get(name) || 0)+1);
    }
    names = [...counts.keys()].sort((a,b) => counts.get(b)-counts.get(a) || a.localeCompare(b,"zh-CN"));
    if (old && !counts.has(old)) names.push(old);
    const wasUnknown = sig.value === "unknown", wasKnown = sig.value === "known";
    sig.replaceChildren();
    const field = role.value === "lead_hint" ? "短句" : "署名";
    $("sigLabel").textContent = field === "短句" ? "首行短句（待核）" : "刊出署名";
    option(sig,"全部" + field + " · " + format(base.length) + " 篇","");
    option(sig,"有" + field + " · " + format(base.length-unknown) + " 篇","known");
    option(sig,"未注明 · " + format(unknown) + " 篇","unknown");
    for (let i=0; i<names.length; i++) {
      option(sig,names[i] + " · " + format(counts.get(names[i]) || 0) + " 篇",String(i));
    }
    sig.value = old ? String(names.indexOf(old)) : wasKnown ? "known" : wasUnknown ? "unknown" : "";
  }
  function update() {
    clearTimeout(timer);
    needle = query.value.trim().toLowerCase();
    const old = sig.value && names[Number(sig.value)];
    const base = rows.filter(match);
    signatures(base,old);
    hits = !sig.value ? base : base.filter(r => {
      const list = signed(r);
      if (sig.value === "known") return list.length > 0;
      if (sig.value === "unknown") return !list.length;
      return list.includes(names[Number(sig.value)]);
    });
    $("count").textContent = format(hits.length) + " / " + format(rows.length) + " 篇";
    $("exportTxt").disabled = !hits.length;
    $("exportTxt").textContent = "导出全文 TXT（" + format(hits.length) + " 篇）";
    $("detail").hidden = !hits.length;
    $("empty").hidden = !!hits.length;
    $("emptyText").textContent = rows.length ? "没有符合条件的文章" : "本次没有已保存的正文";
    $("suggestion").textContent = rows.length ? "请调整关键词、日期或署名筛选。" : "仅有标题或列表信息的条目不会进入此页。";
    pos = 0;
    page = 0;
    if (!$("fieldPane").hidden) { grid.update(hits); return; }
    drawList();
    if (hits.length) read(0, false);
  }
  function drawList() {
    const rail = $("list");
    rail.replaceChildren();
    for (let i=page*size; i<Math.min(hits.length,(page+1)*size); ++i) {
      const r = hits[i], b = r.bylines, row = el("div"), button = el("button");
      row.setAttribute("role","listitem");
      button.className = "item";
      button.id = "item-" + i;
      const title = el("strong"), meta = el("small",(r.day || "日期未知") + "　·　阅读 " + r.read);
      const info = [b.editor && "编辑 " + b.editor, b.responsible_editor && "责任编辑 " + b.responsible_editor];
      const credit = el("small",info.filter(Boolean).join("　") || "编辑署名未知");
      credit.className = "sign";
      marked(title, r.title,"title");
      button.append(meta,title,credit);
      button.addEventListener("click", () => read(i,true));
      row.append(button); rail.append(row);
    }
    $("page").textContent = (page+1) + " / " + Math.ceil(hits.length/size);
    $("back").disabled = page === 0;
    $("forward").disabled = (page+1)*size >= hits.length;
    $("pager").hidden = hits.length <= size;
    rail.scrollTop = 0;
  }
  function read(i, jump) {
    if (i < 0 || i >= hits.length) return;
    const old = $("item-" + pos);
    if (old) old.removeAttribute("aria-current");
    pos = i;
    if (page !== Math.floor(i/size)) {page = Math.floor(i/size); drawList();}
    const current = $("item-" + pos);
    current.setAttribute("aria-current","true");
    const holder = $("list"), a = current.getBoundingClientRect(), box = holder.getBoundingClientRect();
    if (a.top < box.top || a.bottom > box.bottom) holder.scrollTop += a.top - box.top;
    const r = hits[i], b = r.bylines;
    $("ordinal").textContent = "第 " + format(i+1) + " / " + format(hits.length) + " 篇";
    $("prev").disabled = i === 0;
    $("next").disabled = i === hits.length-1;
    $("meta").textContent = r.account + "　·　" + r.published + "　·　阅读 " + r.read + "　·　" + format(r.chars) + " 字符";
    marked($("headline"),r.title,"title");
    $("credits").replaceChildren();
    $("original").replaceChildren();
    $("extra").open = false;
    for (const [key,caption] of label) {
      if (!b[key] && key !== "editor" && key !== "responsible_editor") continue;
      const target = ["metadata_author","source_hint","raw"].includes(key) ? $("original") : $("credits");
      target.append(el("dt",caption),el("dd",b[key] || missing));
    }
    $("extra").hidden = !$("original").childElementCount;
    $("links").replaceChildren();
    for (const [k,url] of Object.entries(r.files)) link("本地 " + k.toUpperCase(), url);
    if (r.url) link("微信原文 ↗",r.url);
    else $("links").append(el("small","原文链接未知"));
    marked($("body"),r.body,"body");
    $("reader").scrollTop = 0;
    if (jump && matchMedia("(max-width:790px)").matches) {
      $("reader").focus({preventScroll:true});
      $("reader").scrollIntoView({block:"start"});
    }
  }
  function exportSelection() {
    if (needle !== query.value.trim().toLowerCase()) update();
    if (!hits.length) return;
    const lines = [title + "　/　所选范围正文", "命中 " + hits.length + " 篇，共 " + rows.length + " 篇样本",
      "发布日期\t" + (day.value || "全部日期"),
      role.selectedOptions[0].textContent + "\t" + sig.selectedOptions[0].textContent,
      scope.selectedOptions[0].textContent + "\t" + (query.value.trim() || "不限"), sample];
    if (warning) lines.push(warning);
    // hits is the full result set. Only the catalogue is paginated.
    hits.forEach((r, i) => {
      lines.push("", "─".repeat(48), "【" + String(i+1).padStart(4,"0") + "】" + r.title,
        "公众号\t" + r.account, "发布时间\t" + r.published, "阅读量\t" + r.read);
      for (const [key,caption] of label) {
        if (r.bylines[key] || key === "editor" || key === "responsible_editor")
          lines.push(caption + "\t" + (r.bylines[key] || missing));
      }
      lines.push("原文链接\t" + (r.url || missing), "", r.body);
    });
    const blob = new Blob(["\ufeff",lines.join("\r\n"),"\r\n"], {type:"text/plain;charset=utf-8"});
    const url = URL.createObjectURL(blob), a = el("a");
    a.download = "拾页_所选正文_" + hits.length + "篇.txt";
    a.href = url;
    a.hidden = true;
    document.body.append(a);
    try { a.click(); }
    finally { a.remove(); setTimeout(() => URL.revokeObjectURL(url), 30000); }
  }
  $("exportTxt").addEventListener("click", exportSelection);
  day.addEventListener("change",update);
  role.addEventListener("change",() => {sig.value = ""; update();});
  sig.addEventListener("change",update);
  scope.addEventListener("change",update);
  query.addEventListener("input",() => {
    clearTimeout(timer);
    if(!$("fieldPane").hidden){update();return;}
    timer=setTimeout(update,180);
  });
  query.addEventListener("search",update);
  $("clear").addEventListener("click",() => {
    grid.clear();
    day.value = ""; sig.value = ""; query.value = ""; role.value = "either"; scope.value = "both";
    update();
  });
  $("prev").addEventListener("click",() => read(pos-1,true));
  $("next").addEventListener("click",() => read(pos+1,true));
  $("back").addEventListener("click",() => read((page-1)*size,false));
  $("forward").addEventListener("click",() => read((page+1)*size,false));
  update();
})();
"""
