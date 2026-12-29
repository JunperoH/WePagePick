"""Analyses of the local ledger only. No network or inference about people."""
from __future__ import annotations
from collections import defaultdict
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
import re

from articles import folded, now, published_at, read_value, threshold
from columns import editor_label
from taskstore import DIRECTORY

UNKNOWN="未知"
OMITTED="未采集"
STATS=("文章数","有阅读量","阅读未知","确认10万+","达标未知","确认占比")
ARTICLE=("标题","公众号","编辑","阅读量","是否10万+","发布日期","阅读记录时间","阅读量来源","记录数","原文链接","结果目录","去重依据")
NOTES={
    "文章库":"仅含成功记录。同一原文链接合并为一行，缺少链接时逐条保留，可能重复。双击可打开最近的结果目录。",
    "编辑统计":"按公众号和公开署名原样分组。联合署名作为一组，只有责任编辑时保留角色。未知不代表未达标。",
    "阅读变化":"只比较同一链接最近两次有显示值的记录。存档、时间不明、来源不一致、万字缩写或带加号的读数不计算差值。",
    "阅读记录":"列出历次成功记录，包括阅读量未知或未采集的条目。读取旧存档的时间不是原始阅读量的测量时间。",
    "标题短语":"按标题中重复出现的短语统计，每篇每个短语只计一次。不同短语可重叠，结果仅用于查找选题线索。",
    "发布时间":"按原文可见的发布时间分组。只有日期的文章归入「时刻未知」。",
    "前后期对比":"按文章发布日期分组，比较本期和上一个等长周期。无记录不等于未发文，数据只代表本地文章库。",
    "10万+文章":"仅含已确认达标的记录。读数不明确或未显示时均不列入，不能用于推断实际达标总量。",
}
STOP={"不是","为什么","什么","这些","一个","他们","我们","可以","如何","这样","没有","这个","还是","时候","已经","自己","记者",
      "今天","最新","但是","这是","背后","开始","进行","知道","这么","那些","可能","一年","今年","明年","一下","到了","就是"}
CUT=set("的了是有与和在把被让从到对为吗又都就这那也将着或及之")
def phrases(title):
    terms=set()
    for word in re.findall(r"[\u4e00-\u9fff]+|[A-Za-z][A-Za-z0-9+-]{1,23}",title):
        if word.isascii():
            terms.add(word.lower())
            continue
        for i in range(len(word)-1):
            for n in range(2,min(4,len(word)-i)+1):
                s=word[i:i+n]
                if s[0] not in CUT and s[-1] not in CUT and s not in STOP:
                    terms.add(s)
    return terms


def metrics(rows):
    n=len(rows)
    known=sum(bool(r["value"]) for r in rows)
    yes=sum(r["high"]=="是" for r in rows)
    unclear=sum(r["high"]==UNKNOWN for r in rows)
    return (n,known,n-known,yes,unclear,yes/n if n else None)


def group(rows,key):
    groups=defaultdict(list)
    for entry in rows: groups[key(entry)].append(entry)
    return groups


def day_of(text):
    try: return date.fromisoformat(published_at(text)[:10])
    except (TypeError,ValueError): return None


def period_name(raw):
    dt=published_at(raw)
    if len(dt)<16: return "时刻未知"
    x=int(dt[11:13])
    return next(name for limit,name in [(6,"00:00–05:59"),(9,"06:00–08:59"),(12,"09:00–11:59"),
          (14,"12:00–13:59"),(18,"14:00–17:59"),(21,"18:00–20:59"),(24,"21:00–23:59")] if x<limit)


def enrich(item):
    r=item.copy()
    r["day"]=day_of(r["published"])
    r["account"]=r["account"] or UNKNOWN
    r["by"]=editor_label(r) or UNKNOWN if r["can_editor"] else OMITTED
    r["value"]=read_value(r["read"]) if r["can_read"] else ""
    r["display"]=r["value"] or (UNKNOWN if r["can_read"] else OMITTED)
    r["high"]=threshold(r["value"])
    r["origin"]=(r["read_source"] or r["source"] or UNKNOWN) if r["can_read"] else OMITTED
    r["when"]=r["measured"] or r["scan_time"]
    r["local"]="存档" in r["origin"] or "存档" in r["source"]
    if r["local"]: r["when"]=r["when"]+"（存档）"
    return r


def diff(prior,current):
    if prior["local"] or current["local"]: return UNKNOWN
    if prior["origin"]!=current["origin"] or prior["origin"] in (UNKNOWN,OMITTED): return UNKNOWN
    a,b=published_at(prior["when"]),published_at(current["when"])
    if not a or not b or a>=b: return UNKNOWN
    x=prior["value"].replace(",","")
    y=current["value"].replace(",","")
    return int(y)-int(x) if x.isdecimal() and y.isdecimal() else UNKNOWN


def article_row(r):
    return (r["title"],r["account"],r["by"],r["display"],r["high"],r["published"] or UNKNOWN,
            r["when"] if r["can_read"] else OMITTED,r["origin"],r["times"],r["url"] or "未保留",
            r["folder"],"无链接，单列" if r["key"].startswith("unlinked:") else "原文链接")


def collapse(points):
    # Most recent run which requested that field. A genuine missing observation
    # in that run must never silently acquire an older number.
    a=points[0].copy()
    a["times"]=len(points)
    for prop,attrs in (("can_read",["display","value","high","when","origin"]),("can_editor",["by"])):
        chosen=next((p for p in points if p[prop]),None)
        if chosen:
            a[prop]=True
            for k in attrs: a[k]=chosen[k]
    a["url"]=next((p["url"] for p in points if p["url"]),"")
    return a


def topic_stats(rows,keywords):
    if keywords:
        groups={k:[r for r in rows if folded(k) in folded(r["title"])] for k in keywords}
    else:
        groups=defaultdict(list)
        for r in rows:
            for w in phrases(r["title"][:220]): groups[w].append(r)
    result=[]
    seen=set()
    for phrase,items in sorted(groups.items(),key=lambda x:(-len(x[1]),-len(x[0]),x[0])):
        if not keywords and len(items)<2: break
        ids=tuple(r["key"] for r in items)
        if not keywords and ids in seen: continue
        seen.add(ids)
        result.append((phrase,*metrics(items),items[0]["title"] if items else "—"))
        if len(result)==80: break
    return result


def compare(active,previous,first,last):
    if not first or not last:return []
    prior_end=first-timedelta(days=1)
    prior_start=prior_end-(last-first)
    groups=lambda rows:group(rows,lambda r:(r["account"],r["by"]))
    a,b=groups(active),groups(previous)
    result=[]
    for k in sorted(set(a)|set(b)):
        l,r=metrics(a[k]),metrics(b[k])
        result.append((*k,f"{first} 至 {last}",l[0] or "无记录",l[3] if l[0] else None,l[5],
            f"{prior_start} 至 {prior_end}",r[0] or "无记录",r[3] if r[0] else None,r[5],
            l[0]-r[0] if l[0] and r[0] else None,l[5]-r[5] if l[0] and r[0] else None))
    return result

def unknown_articles(items,kind,group_row=None,*,query=""):
    """Resolve a clicked count against the same deduplicated, filtered article set."""
    if kind not in ("阅读未知","达标未知","编辑未识别","编辑未采集"):
        raise ValueError("请选择要查看的未知项。")
    group_row=group_row or {}
    output=[]
    for article in items:
        title,account,editor,read,high,published=article[:6]
        if kind=="阅读未知" and read not in (UNKNOWN,OMITTED): continue
        if kind=="达标未知" and high!=UNKNOWN: continue
        if kind=="编辑未识别" and editor!=UNKNOWN: continue
        if kind=="编辑未采集" and editor!=OMITTED: continue
        if "公众号" in group_row and account!=group_row["公众号"]: continue
        if "编辑" in group_row and editor!=group_row["编辑"]: continue
        if "时段" in group_row and period_name(published)!=group_row["时段"]: continue
        if "短语" in group_row:
            word=group_row["短语"]
            # Auto topics use exact snippets from the first 220 characters.
            if re.search(r"[^,，、;；\s]",query):
                if folded(word) not in folded(title): continue
            elif word not in phrases(title[:220]):
                continue
        output.append(article)
    return output


def scope_text(job_count,account_count,dates):
    if not dates: bounds="发布日期未知"
    elif min(dates)==max(dates): bounds="发布于 "+str(min(dates))
    else: bounds=f"发布于 {min(dates)} 至 {max(dates)}"
    return f"{job_count} 批 · {account_count} 个公众号 · {bounds}"


def tables(history,account="",editor="",query="",start=None,end=None,*,scope=None):
    if bool(start)!=bool(end) or start and start>end:
        raise ValueError("起止日期需要同时选择，且开始不晚于结束。")
    keywords=list(dict.fromkeys(x.strip() for x in re.split(r"[,，、;；]",query) if x.strip()))
    if len(keywords)>80: raise ValueError("一次最多比较 80 个关键词。")
    bykey=group([enrich(x) for x in history],lambda r:r["key"])
    pool=[collapse(points) for points in bykey.values()]
    data=[r for r in pool if (not account or account==r["account"]) and (not editor or folded(editor) in folded(r["by"]))
          and (not keywords or any(folded(k) in folded(r["title"]) for k in keywords))]
    top=end or max((r["day"] for r in data if r["day"]),default=None)
    bottom=start or (top-timedelta(days=6) if top else None)
    dated=lambda a,b:[r for r in data if r["day"] and a<=r["day"]<=b]
    active=dated(bottom,top) if top else []
    previous=dated(bottom-(top-bottom)-timedelta(days=1),bottom-timedelta(days=1)) if top else []
    rows=active if start else data
    rows.sort(key=lambda r:r["published"],reverse=True)
    if scope is not None:
        jobs={p["job"] for r in rows for p in bykey[r["key"]]}
        dates=[r["day"] for r in rows if r["day"]]
        accounts={r["account"] for r in rows if r["account"]!=UNKNOWN}
        scope["description"]=scope_text(len(jobs),len(accounts),dates)
        scope["undated"]=len(rows)-len(dates)
        scope["anonymous"]=sum(r["account"]==UNKNOWN for r in rows)
    items=[article_row(r) for r in rows]
    editors=group(rows,lambda r:(r["account"],r["by"]))
    byline=[]
    for (name,by),entries in sorted(editors.items(),key=lambda x:(-len(x[1]),x[0])):
        m=metrics(entries)
        common=topic_stats(entries,[]) if len(entries)>1 else []
        byline.append((name,by,*m,"、".join(x[0] for x in common[:5]) or "—"))
    periods=group(rows,lambda r:(period_name(r["published"]),r["account"],r["by"]))
    slots=[(*key,*metrics(articles)) for key,articles in sorted(periods.items())]
    edits=[]
    readings=[]
    for r in rows:
        old=bykey[r["key"]]
        for p in old:
            readings.append((p["title"],p["account"],p["by"],p["display"],p["high"],p["when"],
                             p["origin"],p["published"] or UNKNOWN,p["scan_time"],p["folder"]))
        valid=[p for p in old if p["value"]]
        if len(valid)>1:
            current,prior=valid[:2]
            edits.append((r["title"],r["account"],r["by"],prior["when"],prior["display"],current["when"],
                          current["display"],diff(prior,current),len(valid),r["url"] or "未保留"))
    return {
      "文章库":(ARTICLE,items),
      "编辑统计":(("公众号","编辑",*STATS,"常见标题短语"),byline),
      "阅读变化":(("标题","公众号","编辑","上次时间","上次读数","本次时间","本次读数","读数变化","有读数次数","原文链接"),edits),
      "阅读记录":(("标题","公众号","编辑","阅读量","是否10万+","阅读记录时间","阅读量来源","发布日期","入库时间","结果目录"),readings),
      "标题短语":(("短语",*STATS,"示例标题"),topic_stats(rows,keywords)),
      "发布时间":(("时段","公众号","编辑",*STATS),slots),
      "前后期对比":(("公众号","编辑","本期日期","本期篇数","本期达标","本期占比","对比期日期","上期篇数","上期达标","上期占比","篇数变化","占比差"),
                    compare(active,previous,bottom,top)),
      "10万+文章":(ARTICLE,[r for r in items if r[4]=="是"]),
    }


def export_analysis(base,data,summary):
    import xlsxwriter
    out=BytesIO()
    book=xlsxwriter.Workbook(out,{"in_memory":True,"strings_to_formulas":False,"strings_to_urls":False})
    book.set_properties({"title":"拾页 · 本地文章库分析","author":"拾页"})
    def fmt(**kw): return book.add_format({"font_name":"Microsoft YaHei","font_size":10,"valign":"vcenter",**kw})
    title=fmt(bg_color="#075D50",font_color="#FFFFFF",bold=True,font_size=14,indent=1)
    note=fmt(bg_color="#E8F4F0",font_color="#2C5751",text_wrap=True,indent=1)
    head=fmt(bg_color="#D4E9E3",font_color="#16443D",bold=True,indent=1)
    styles={}
    for flag in ("regular","hit","unknown","ratio","count"):
        for parity in (0,1):
            config=dict(bg_color=("#FFFFFF","#F4F8F7")[parity],font_color="#203F3A",indent=1)
            if flag=="ratio": config.update(num_format="0.0%",align="right")
            if flag=="count": config.update(num_format="#,##0",align="right")
            if flag=="hit": config.update(font_color="#007151",bold=True,bg_color="#DAF4E7")
            if flag=="unknown": config.update(font_color="#8F6434")
            styles[(flag,parity)]=fmt(**config)
    for name,(headers,rows) in data.items():
        if len(rows)>1048571: raise ValueError("工作表超出 Excel 行数限制，请缩小时间范围。")
        sheet=book.add_worksheet(name)
        sheet.hide_gridlines(2)
        sheet.set_default_row(23)
        sheet.set_tab_color("#087863" if name in ("编辑统计","文章库") else "#7FB3AA")
        sheet.merge_range(0,0,0,len(headers)-1,"拾页   /   "+name+"     ·     "+str(len(rows))+" 条",title)
        sheet.set_row(0,35)
        sheet.merge_range(1,0,1,len(headers)-1,summary,note)
        sheet.set_row(1,34)
        description=NOTES[name]
        if "确认占比" in headers:
            description+=" 确认占比＝确认10万+篇数 / 本组全部文章数，达标未知时为已确认下限。"
        sheet.merge_range(2,0,2,len(headers)-1,description,note)
        sheet.set_row(2,38)
        sheet.write_row(3,0,headers,head)
        sheet.set_row(3,25)
        sheet.freeze_panes(4,1)
        for j,h in enumerate(headers):
            width=52 if h in ("标题","示例标题","原文链接") else 36 if ("时间" in h or "日期" in h or h in ("结果目录","常见标题短语")) else 23 if h in ("公众号","编辑","阅读量来源","时段","去重依据") else 16
            sheet.set_column(j,j,width)
        if not rows:
            sheet.merge_range(4,0,4,len(headers)-1,"当前范围内暂无可用记录",note)
        for i,values in enumerate(rows,4):
            for j,value in enumerate(values):
                flag=("ratio" if isinstance(value,float) else "count" if isinstance(value,int) else
                      "hit" if value=="是" else "unknown" if value in (UNKNOWN,OMITTED,None,"无记录") else "regular")
                sheet.write(i,j,"—" if value is None else value,styles[flag,i%2])
        if rows: sheet.autofilter(3,0,len(rows)+3,len(headers)-1)
        sheet.set_landscape()
        sheet.fit_to_pages(1,0)
        sheet.repeat_rows(0,3)
    book.close()
    root=Path(base).resolve()
    dest=root/DIRECTORY
    if dest.resolve()!=dest or dest.is_symlink(): raise ValueError("保存位置已变动")
    dest.mkdir(parents=True,exist_ok=True)
    tag=now().strftime("文章库分析_%Y%m%d_%H%M%S")
    for n in range(1,1001):
        name=dest/(tag+("" if n==1 else f"_{n}")+".xlsx")
        try:
            with name.open("xb") as stream: stream.write(out.getbuffer())
            return name
        except FileExistsError: continue
    raise OSError("导出文件名冲突，请稍后重试")
