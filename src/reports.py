"""Excel report for a single interactive download, without any Office dependency."""
from __future__ import annotations
from io import BytesIO
from datetime import datetime

from articles import now
from bylines import has_body, credit_value, credited_editor
from publish import atomic

FIELDS = (
    ("发布日期", "time", 23), ("文章标题", "title", 48), ("文章 URL", "url", 36),
    ("阅读量", "read_num", 13), ("是否 10万+", "high", 15), ("采集状态", "state", 20),
    ("采集时间", "measured", 24), ("公众号名称", "nickname", 22), ("阅读量来源", "read_source", 16),
    ("点赞", "like_num", 12), ("在看", "old_like_num", 12), ("分享 / 转发", "share_num", 15),
    ("收藏", "collect_num", 12), ("留言数", "comment_count", 12), ("实际阅读量", "real_read_num", 16),
    ("星标", "star_num", 12), ("朋友点赞", "friend_like_num", 13), ("视频播放次数", "video_pv", 17),
    ("视频观看人数", "video_uv", 17), ("AI 摘要人数", "ai_summary_uv", 16), ("图片保存", "pictures", 15),
    ("本地文章", "local", 22), ("采集方式", "source", 21), ("备注", "note", 48),
)
BYLINES=(
    ("编辑署名","editor",20),("责任编辑","responsible_editor",19),("记者","reporter",24),
    ("作者署名","author",24),("校对","proofreader",18),("署名原文","raw",45),
    ("页面作者字段","metadata_author",24),("标注来源","credit_source",21),("首行媒体名（待核）","source_hint",24),
    ("首行短句（待核）","lead_hint",24),("正文字符数","chars",15),
)


def numbers(rows):
    actual = [r for r in rows if r.count]
    n = len(actual)
    known = sum(bool(r.read) for r in actual)
    high = sum(r.high=="是" for r in actual)
    return dict(total=n, known=known, high=high, unknown=n-known,
                unclear=sum(r.high=="未知" for r in actual),
                rate=(high/n if n else None), completeness=(known/n if n else None),
                saved=sum(bool(r.files) for r in actual), images=sum(r.images for r in actual),
                wanted=sum(r.wanted for r in actual))


def as_counter(value):
    if not value:
        return "未知"
    value = str(value)
    clean = value.replace(",","")
    return int(clean) if clean.isdecimal() and len(clean)<15 else value


def export_report(path, title, period, filters, rows, boundary, complete, errors, stopped, analysis=False):
    import xlsxwriter
    output = BytesIO()
    book = xlsxwriter.Workbook(output, {"in_memory":True, "strings_to_formulas":False, "strings_to_urls":False})
    book.set_properties({"title":title+(" · 正文与署名" if analysis else " · 微信文章统计"),"author":"拾页"})
    fields=FIELDS
    if analysis:
        order=["time","title","editor","responsible_editor","read_num","high",
               *[x[1] for x in BYLINES if x[1] not in ("editor","responsible_editor")],
               "state","local","url","nickname","note","measured","source"]
        indexed={x[1]:x for x in (*FIELDS,*BYLINES)}
        fields=[indexed[k] for k in order]+[x for x in FIELDS if x[1] not in order]
    summary = book.add_worksheet("统计汇总")
    details = book.add_worksheet("文章明细")
    for sheet in (summary,details):
        sheet.hide_gridlines(2)
        sheet.set_tab_color("#127563" if sheet==summary else "#4B7896")
        sheet.set_default_row(25)
        sheet.set_margins(0.32,0.32,0.38,0.38)
        sheet.set_paper(9)
    ink, green, slate = "#16373B", "#0B7060", "#526B75"
    def fmt(**kwargs):
        args = {"font_name":"Microsoft YaHei","font_size":10,"font_color":ink,"valign":"vcenter"}
        args.update(kwargs)
        return book.add_format(args)
    banner = fmt(font_size=17,bold=True,bg_color=ink,font_color="#FFFFFF",indent=1)
    cap = fmt(font_size=10,bold=True,bg_color="#DFEEEB",font_color=green,align="center")
    label = fmt(font_color=slate,bg_color="#EEF3F5",bold=True,indent=1)
    value = fmt(text_wrap=True,indent=1,bg_color="#F6F9FA")
    large = fmt(font_size=19,bold=True,bg_color="#F1F8F6",font_color=green,align="center")
    pct = fmt(font_size=19,bold=True,bg_color="#F1F8F6",font_color=green,align="center",num_format="0.0%")
    quiet = fmt(font_size=10,text_wrap=True,indent=1,bg_color="#F4F7F9",font_color=slate)
    warning = fmt(font_size=10,text_wrap=True,indent=1,bg_color="#FFF2D7",font_color="#835214")
    header = fmt(bold=True,bg_color=green,font_color="white",align="center")
    ok = fmt(bold=True,font_color="#096352",bg_color="#DFF3E7",align="center")
    unknown = fmt(font_color="#8B5F1C",bg_color="#FFF6E5",align="center")
    url_style = fmt(underline=1,font_color="#0F695E",indent=1)
    cells = {}
    for n,bg in enumerate(["#FFFFFF","#F0F5F5"]):
        for align in ["left","center","date","number"]:
            style = {"bg_color":bg,"align":"left" if align=="left" else "center","text_wrap":align=="left"}
            if align=="left":
                style["indent"]=1
            elif align=="date":
                style["num_format"]="yyyy-mm-dd hh:mm"
            elif align=="number":
                style["num_format"]="#,##0"
            cells[n,align] = fmt(**style)
    stats = numbers(rows)
    summary.set_column(0,7,14.5)
    summary.set_row(0,45)
    summary.merge_range("A1:H1","正文与公开署名" if analysis else "微信公众号文章统计",banner)
    summary.set_row(1,8)
    def description(i, heading, text, height=29, style=value):
        summary.set_row(i,height)
        summary.merge_range(i,0,i,1,heading,label)
        summary.merge_range(i,2,i,7,text,style)
    description(2,"公众号名称", title)
    description(3,"统计起止日期", period)
    description(4,"筛选条件",filters,35)
    description(5,"统计时间",now().strftime("%Y-%m-%d %H:%M:%S")+"  北京时间")
    summary.set_row(6,10)
    metrics=[("文章总数","total"),("已确认 10万+","high"),("10万+ 占比","rate"),("已保存文章","saved"),
             ("成功读取阅读量","known"),("阅读量未知","unknown"),("数据完整率","completeness"),("已保存配图","images")]
    if analysis:
        written=[r for r in rows if r.count and r.files and has_body(r.body,r.bylines)]
        credit=lambda key:sum(bool(credit_value(r.bylines,key)) for r in written)
        stats.update(texts=len(written),editor=sum(bool(credited_editor(r.bylines)) for r in written),reporter=credit("reporter"),
                     author=credit("author"),chars=sum(r.body_chars for r in written))
        stats.update(noeditor=stats["texts"]-stats["editor"],notext=stats["total"]-stats["texts"])
        metrics=[("纳入明细","total"),("已保存文字正文","texts"),("有编辑署名","editor"),("未识别编辑署名","noeditor"),
                 ("有记者署名","reporter"),("有作者署名","author"),("正文总字符数","chars"),("未纳入语料","notext")]
    for idx,(name,key) in enumerate(metrics):
        r = 7 + (idx//4)*3
        start = (idx%4)*2
        summary.merge_range(r,start,r,start+1,name,cap)
        data = stats[key]
        summary.set_row(r+1,39)
        summary.merge_range(r+1,start,r+1,start+1,data if data is not None else "—",
                            pct if key in ("rate","completeness") else large)
        summary.set_row(r+2,8)
    scope = ("用户已停止" if stopped else "范围已核对" if complete else "范围未核全") + "　" + (boundary or "未确认列表边界")
    description(13,"采集范围",scope,43,quiet if complete else warning)
    caution = []
    from_list=any(r.source=="微信历史列表" for r in rows) or "仅读取公众号列表" in boundary
    missing=sum(r.state=="正文未取得" for r in rows)
    pending=sum(r.state=="未尝试正文" for r in rows)
    mixed=bool(missing or pending)
    if from_list:
        caution.append("阅读量来自列表，可能更新较慢。微信列表未显示原文链接，未按链接去重。")
    if mixed:
        caution.append(f"明细中有 {missing} 篇未取得正文，{pending} 篇未尝试正文。仅按列表补记公开信息，均未计入已保存。")
    if not complete:
        caution.append("本次只统计已核实且符合条件的文章，可能有遗漏。")
    if stats["unclear"] and not analysis:
        caution.append(f'有 {stats["unclear"]} 篇无法确认是否达到 10万+。数量仅含已确认文章，占比为已纳入文章中的下限。')
    if not stats["total"]:
        caution.append("当前没有可纳入的文章，比例留空。")
    if any(r.source=="本地存档" for r in rows):
        caution.append("本地存档只反映保存时的显示值，采集时间未知。")
    if analysis:
        caution.append("仅对已保存的文字正文统计署名。编辑与责任编辑同时出现时仍算一篇。缺失署名标为未知。")
    description(14,"数据说明"," ".join(caution) or "所有纳入文章均有可判定的阅读量。",84 if mixed else 55,warning if mixed or not complete or (caution and not analysis) else quiet)
    unit="按列表中的独立条目统计，同日同名条目分别保留。" if from_list else "按文章去重。"
    if mixed:
        unit="已知链接按原文去重。缺链接时保留独立列表条目，无法按链接去重。"
    description(15,"统计口径",unit+("署名按原文记录，不推断化名对应关系。首行媒体名和短句仅供核对。正文字符数含空格与换行。" if analysis else
                             "10万+ 占比以纳入文章总数为分母。数据完整率为有阅读量的篇数除以纳入文章总数。"),53,quiet)
    description(16,"来源与限制",("署名为自动提取，分析前请对照原文。网页作者字段与正文署名分列。图片中的文字、视频和音频未转写。" if analysis else
                              "只使用公开显示值。实际阅读量等未公开字段标为未知。动态文章、音视频和图片内的文字可能未完整保留。"),48,quiet)
    if errors:
        description(17,"需留意", "　".join(errors)[:185],72,warning)
    summary.set_portrait()
    summary.fit_to_pages(1,1)
    details.set_landscape()
    details.fit_to_pages(3,0)
    details.freeze_panes(1,2)
    details.set_row(0,34)
    details.repeat_rows(0)
    for j,(heading,key,width) in enumerate(fields):
        details.set_column(j,j,width)
        details.write(0,j,heading,header)
        details.write_comment(0,j,"字段名 "+key,{"author":"拾页"})
    content = sorted([r for r in rows if r.count],key=lambda r:r.published,reverse=True)
    if not analysis:
        content.sort(key=lambda r:{"是":0,"否":1,"未知":2}[r.high])
    for i,r in enumerate(content,start=1):
        values = {"time":r.published or "未知","title":r.title,"url":r.url or "未知","read_num":as_counter(r.read),
                  "high":r.high,"state":r.state,"measured":r.measured or "未知","nickname":r.account or "未知",
                  "read_source":r.read_source or ("未显示" if not r.read else r.source),
                  "pictures":f"{r.images} / {r.wanted}" if r.wanted else "—","source":r.source,"note":r.note or "—",
                  "local":"、".join(k.upper() for k in r.files) or "—"}
        if analysis:
            values.update({key:credit_value(r.bylines,"source" if key=="credit_source" else key) or "未知" for _,key,_ in BYLINES})
            values["chars"]=r.body_chars if r.body_chars else "未知"
        height=49 if len(r.title)>23 or len(r.note)>22 else 34
        if analysis:
            height=max(height,min(185,19*(1+values["raw"].count("\n")+len(values["raw"])//24)))
        details.set_row(i,height)
        for j,(_,key,_) in enumerate(fields):
            v = values[key] if key in values else as_counter(r.metrics.get(key))
            style = cells[i%2,"left" if key in ("note","title","nickname","state","raw","reporter","author","editor") else "center"]
            if key=="url" and r.url:
                details.write_url(i,j,r.url,url_style,string=r.url)
                continue
            if key=="local" and r.files:
                dest=(r.files.get("txt") or next(iter(r.files.values()))).replace("/","\\")
                details.write_url(i,j,"external:"+dest,url_style,string=v)
                continue
            if v=="未知":
                style=unknown
            elif key=="high" and v=="是":
                style=ok
            elif key in ("time","measured") and len(v)>10:
                try:
                    v=datetime.fromisoformat(v).replace(tzinfo=None)
                    style=cells[i%2,"date"]
                except ValueError:
                    pass
            elif isinstance(v,int):
                style=cells[i%2,"number"]
            details.write(i,j,v,style)
    details.autofilter(0,0,len(content),len(fields)-1)
    book.close()
    atomic(path,output.getvalue())


def _chunks(value):
    """Keep long text intact, including characters using two UTF-16 units."""
    if len(value) <= 16000 or len(value.encode("utf-16-le")) <= 65000:
        return (value,)
    result=[]
    while value:
        end=min(len(value),32500)
        part=value[:end]
        while len(part.encode("utf-16-le"))>65000:
            end-=max(1,(len(part.encode("utf-16-le"))-65000+3)//4)
            part=value[:end]
        result.append(part)
        value=value[end:]
    return result


def export_fields(path, data, keys, *, complete, supplement=0, listing=False, archived=False):
    """A two-sheet report whose per-article data is already projected."""
    import xlsxwriter
    from columns import SPECS, labels
    output=BytesIO()
    book=xlsxwriter.Workbook(output,{"in_memory":True,"strings_to_formulas":False,"strings_to_urls":False})
    book.set_properties({"title":"拾页 · 自选字段","author":"拾页"})
    summary=book.add_worksheet("统计汇总")
    sheet=book.add_worksheet("文章明细")
    sheet.activate()
    for tab in (summary,sheet):
        tab.hide_gridlines(2)
        tab.set_tab_color("#0A7764")
        tab.set_default_row(27)
        tab.set_paper(9)
        tab.set_margins(.32,.32,.38,.38)
    def fmt(**kwargs):
        return book.add_format(dict({"font_name":"Microsoft YaHei","font_size":10,
            "valign":"vcenter","font_color":"#193939","text_wrap":True,"indent":1},**kwargs))
    banner=fmt(bg_color="#143C38",font_color="white",bold=True,font_size=16)
    head=fmt(bg_color="#0B7060",font_color="white",bold=True)
    desc=fmt(bg_color="#E3F1EC",bold=True,font_color="#0B6559")
    light=fmt(bg_color="#F5F8F7")
    warn=fmt(bg_color="#FFF2D8",font_color="#784A0D")
    missing=fmt(bg_color="#FFF6E4",font_color="#825811")
    valid=fmt(bg_color="#DEF4E9",font_color="#11614D",bold=True)
    hyperlink=fmt(font_color="#096453",underline=1)
    stripes=[fmt(bg_color=c) for c in ("#F1F7F6","#FFFFFF")]
    number=[fmt(bg_color=c,num_format="#,##0",align="right") for c in ("#F1F7F6","#FFFFFF")]
    columns=[]
    for key in keys:
        _,heading,width=SPECS[key]
        parts=max((len(_chunks(row[key])) for row in data if len(row[key])>16000),default=1)
        for n in range(parts):
            columns.append((key,n,heading if n==0 else f"{heading}（续 {n+1}）",width))
    summary.set_column(0,0,22)
    summary.set_column(1,1,77)
    summary.set_row(0,46)
    summary.merge_range(0,0,0,1,"拾页   /   自选字段",banner)
    notes=[
        ("纳入明细",f"{len(data):,} 篇",False),
        ("已选字段",labels(keys),False),
        ("导出时间",now().strftime("%Y-%m-%d %H:%M:%S")+"  北京时间",False),
        ("处理范围","本次所选范围已处理" if complete else "仅包含已取得的条目，范围未核全。",not complete),
        ("正文","已选择正文，未取得的内容标为未知。" if "body" in keys else "本次输出不保存正文。",False),
    ]
    if "editor" in keys:
        n=sum(r["editor"]!="未知" for r in data)
        notes.append(("编辑",f"有署名 {n} 篇，未知 {len(data)-n} 篇。仅有责任编辑时保留角色标记。",False))
    if "read" in keys:
        n=sum(r["read"]=="未知" for r in data)
        notes.append(("阅读量",f"有显示值 {len(data)-n} 篇，未知 {n} 篇。保留微信显示的万和加号，未知不按 0 计算。",bool(n)))
    if supplement:
        notes.append(("列表补记",f"有 {supplement} 条未成功逐篇读取，仅保留列表可确认的信息。",True))
    if listing:
        notes.append(("来源","微信历史列表。数值可能延迟，缺少原文链接，无法按链接去重。",True))
    if archived:
        notes.append(("来源","仅整理本地存档，阅读量为保存时的显示值。本次没有访问微信。",False))
    if len(columns)>len(keys):
        notes.append(("长文本","超出 Excel 单元格长度的文字已分入相邻续列，同篇文章仍在同一行。",False))
    for i,(heading,value,alert) in enumerate(notes,2):
        summary.set_row(i,26+18*(len(value)//33))
        summary.write(i,0,heading,desc)
        summary.write(i,1,value,warn if alert else light)
    summary.fit_to_pages(1,1)
    sheet.freeze_panes(1,1 if len(columns)>1 and columns[0][0]=="title" else 0)
    sheet.set_landscape()
    sheet.fit_to_pages(max(1,(len(columns)+6)//7),0)
    sheet.set_row(0,33)
    sheet.repeat_rows(0)
    for j,(_,_,heading,width) in enumerate(columns):
        sheet.set_column(j,j,width)
        sheet.write(0,j,heading,head)
    for i,row in enumerate(data,1):
        parts={key:_chunks(row[key]) for key in keys}
        lines=1
        for j,(key,n,_,width) in enumerate(columns):
            if n>=len(parts[key]):
                continue
            val=parts[key][n]
            lines=max(lines,min(12,1+val.count("\n")+len(val)//max(1,int(width/2))))
            if key=="url" and val.startswith("https://mp.weixin.qq.com/") and len(val)<2000:
                sheet.write_url(i,j,val,hyperlink,string=val)
            elif key in ("read","like_num","old_like_num","chars") and val.isascii() and val.isdigit() and len(val)<15:
                sheet.write_number(i,j,int(val),number[i%2])
            else:
                style=missing if val=="未知" else valid if key=="high" and val=="是" else stripes[i%2]
                sheet.write_string(i,j,val,style)
        sheet.set_row(i,15+18*min(lines,12))
    if data:
        sheet.autofilter(0,0,len(data),len(columns)-1)
    book.close()
    atomic(path,output.getvalue())
