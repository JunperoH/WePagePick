"""Re-export a desktop reader's data locally without executing any saved scripts."""
from __future__ import annotations

import json
from pathlib import Path

from bs4 import BeautifulSoup

from articles import (Article, ArticleError, Part, MAX_ARCHIVE, MAX_MARKUP, identity,
                      normalize_url, published_at, read_value, tidy)
from bylines import FIELDS, credit_value


def reader_path(paths):
    if len(paths) != 1:
        return None
    p=Path(paths[0])
    if p.is_dir():
        p=p/"内容分析.html"
    if p.name=="内容分析.html" and p.is_file():
        return p
    return None


def unavailable_fields(path):
    """Older reader files omit counters other than the catalog's displayed read."""
    if not path:
        return set()
    try:
        with path.open("rb") as f:
            header=f.read(4096)
    except OSError:
        return set()
    if b'name="shiye-view" content="reader-1.3"' in header:
        return set()
    missing={"like_num","old_like_num","measured"}
    if not (path.parent/"文章目录.html").is_file():
        missing.update(("read","high","read_source"))
    return missing


def _text(path,limit):
    if path.is_symlink() or path.stat().st_size>limit:
        raise ArticleError("旧结果文件过大或为链接，请选择原始结果文件夹。")
    with path.open("rb") as f:
        buf=f.read(limit+1)
    if len(buf)>limit:
        raise ArticleError("旧结果超过可读取的大小。")
    return buf.decode("utf-8-sig")


def _readings(folder):
    index=folder/"文章目录.html"
    if not index.is_file():
        return {}
    page=BeautifulSoup(_text(index,MAX_MARKUP),"html.parser")
    values={}
    for entry in page.select("section.entry"):
        head=entry.find("h2")
        counter=entry.select_one("small span.read")
        urls={normalize_url(a["href"]) for a in entry.select("nav a[href]")}
        urls.discard("")
        if not head or not counter or len(urls)!=1:
            continue
        key=identity(urls.pop()),tidy(head.get_text())
        value=read_value(counter.get_text())
        # Two inconsistent saved counts must not be silently resolved.
        if key in values and values[key]!=value:
            value=""
        values[key]=value
    return values


def load_reader(path):
    try:
        text=_text(path,MAX_ARCHIVE)
        start='<script id="corpus" type="application/json">'
        if text.count(start)!=1:
            raise ArticleError("请选择常规下载生成的「内容分析.html」。已按字段导出的结果可以直接打开网页继续选列。")
        raw,closed,_=text.partition(start)[2].partition("</script>")
        if not closed:
            raise ValueError()
        data=json.loads(raw)
        if not isinstance(data,dict) or not isinstance(data.get("rows"),list):
            raise ValueError()
        rows=data["rows"]
        if not all(isinstance(r,dict) and isinstance(r.get("bylines"),dict)
                   and all(isinstance(r.get(k),str) for k in ("title","account","published","url","body"))
                   for r in rows):
            raise ValueError()
        readings=_readings(path.parent) if any("read" not in item for item in rows) else {}
    except (ValueError,OSError,RecursionError,TypeError,OverflowError) as exc:
        raise ArticleError("无法解析这个旧结果。请确认「内容分析.html」和「文章目录.html」未被改写。") from exc
    return rows, readings, bool(data.get("warning"))


def events(path,cancel):
    from sources import Stopped
    yield {"type":"status","text":"正在核对本地内容分析和文章目录"}
    rows,readings,partial=load_reader(path)
    boundary="仅含原分析页收录的文章，按存档时的数值导出，未访问微信"
    if partial:
        boundary+="。原任务未完成"
    yield {"type":"plan","account":"","total":len(rows),"boundary":boundary,"complete":not partial,
           "inputs":[str(i)+"\n"+tidy(row["title"])+"\n"+normalize_url(row["url"])
                     for i,row in enumerate(rows,1)],"archive":True}
    for pos,item in enumerate(rows,1):
        if cancel.is_set():
            raise Stopped()
        url=normalize_url(item["url"])
        title=tidy(item["title"])
        # Match by normalized WeChat link AND title, never position or title alone.
        read=read_value(item["read"]) if "read" in item else (
            readings.get((identity(url),title),"") if url else "")
        credits={k:credit_value(item["bylines"],k) for k in (*FIELDS,"lead_hint")}
        article=Article(title,tidy(item["account"]),url,published_at(item["published"]),
                        [Part("text",item["body"])],read=read,
                        source="本地存档",read_source="存档时显示值" if read else "",
                        measured=tidy(item.get("measured")),byline_raw=credits.get("raw",""),
                        metadata_author=credits.get("metadata_author",""))
        for k in ("like_num","old_like_num"):
            count=read_value(item.get(k))
            if count:
                article.metrics[k]=count
        yield {"type":"progress","position":pos,"total":len(rows),"title":title}
        yield {"type":"article","article":article,"credits":credits,"archive_position":pos}
    yield {"type":"done","complete":not partial,"boundary":boundary}
