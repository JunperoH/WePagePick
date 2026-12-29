"""Task lifecycle, filtering, cancellation, local output and run accounting."""
from __future__ import annotations

from contextlib import closing
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

from articles import (Article, ArticleError, Criteria, identity, image_url, normalize_url, now, read_value, tidy)
from bylines import has_body, credited_editor
from columns import editor_label
import recovery
from public_web import get, check_image, Verification
from publish import Entry, atomic, entry_for, export_story, index_file, new_folder, safe_name
from reports import export_report, numbers
from sources import Stopped, windows_events, web_events, local_events


@dataclass(frozen=True)
class Config:
    mode: str
    output: Path
    criteria: Criteria = field(default_factory=Criteria)
    links: tuple = ()
    paths: tuple = ()
    active: bool = False
    formats: tuple = ("html",)
    excel: bool = True
    images: bool = True
    background: bool = True
    selected_window: int = 0
    resume: bool = False
    expected_account: str = ""
    list_only: bool = False
    related: bool = False
    fields: tuple = ()
    task_id: str = ""
    task_action: str = ""
    reopen_current: bool = False

    def validate(self):
        if self.task_action not in ("","queue","continue","retry") or bool(self.task_id)!=bool(self.task_action):
            raise ValueError("请选择要继续或重试的原任务。")
        if self.task_id and (self.resume or not re.fullmatch(r"[a-f0-9]{32}",self.task_id)):
            raise ValueError("任务编号无效，不能与旧版续传同时使用。")
        if self.reopen_current and (not self.task_id or self.task_action not in ("retry","continue") or
                                    self.mode!="account" or not self.expected_account):
            raise ValueError("仅已确认公众号身份的原任务能切换到微信当前页。")
        if self.fields:
            from columns import LIST_FIELDS, validate_fields
            validate_fields(self.fields)
            if self.formats or self.resume or not self.excel:
                raise ValueError("自选字段将生成 Excel 和离线表格，不能同时下载单篇文件或使用旧版续传。")
            if self.list_only and not set(self.fields)<=LIST_FIELDS:
                raise ValueError("所选字段需要逐篇读取，无法仅从列表取得。")
        if self.selected_window and (not self.active or self.mode not in ("account","wechat") or not self.expected_account
                                     or not 0<self.selected_window<=2147483647):
            raise ValueError("指定阅读窗口时须使用微信当前页，并同时指定公众号全名。")
        if self.list_only and (self.mode!="account" or self.formats or not self.excel or self.resume):
            raise ValueError("只读列表适用于整个公众号，只能导出统计表，无法下载正文或续传。")
        if self.related and (self.mode!="web" or len(self.links)!=1 or not normalize_url(self.links[0])):
            raise ValueError("提取文内同号链接时，请只输入一篇公开文章链接。批量粘贴和合集请取消勾选。")
        if self.criteria.signature_only and (self.criteria.title_only or self.list_only):
            raise ValueError("署名筛选需要正文，无法与只查标题或只读列表同时使用。")
        if self.list_only and self.criteria.keywords and not self.criteria.title_only:
            raise ValueError("只读列表只能按标题搜索。")
        if self.mode not in ("account","wechat","web","local"):
            raise ValueError("请选择文章来源。")
        if self.mode=="local":
            if not self.paths or (self.task_action not in ("continue","retry") and any(not Path(p).exists() for p in self.paths)):
                raise ValueError("请选择本地网页文件或存档文件夹。")
        elif self.mode in ("account","wechat"):
            if self.active and self.links:
                raise ValueError("请选择链接或当前页面中的一种。")
            if not self.active and (len(self.links)!=1 or not normalize_url(self.links[0])):
                raise ValueError("请输入一条微信文章链接，或选择使用微信当前页面。")
        elif not self.links or any(not normalize_url(s,allow_album=True) for s in self.links):
            raise ValueError("请输入微信公开文章链接，支持每行一条。")
        if not (self.formats or self.excel):
            raise ValueError("请至少选择一种文章格式或 Excel 统计。")
        if any(x not in {"md","html","pdf","txt"} for x in self.formats):
            raise ValueError("未识别的文章格式。")
        if self.criteria.start and self.criteria.end and self.criteria.start>self.criteria.end:
            raise ValueError("起始日不能晚于结束日。")
        if self.output.exists() and not self.output.is_dir():
            raise ValueError("请选择一个保存文件夹。")

    @property
    def scope(self):
        c=self.criteria
        if not c.start and not c.end:
            return "全部时间"
        return f"{c.start or '最早'} 至 {c.end or '今天'}（含首尾）"

    @property
    def words(self):
        c=self.criteria
        prefix="仅读取列表，无原文链接。 " if self.list_only else ""
        if not tidy(c.keywords):
            return prefix+"不限关键词"
        return prefix+("只查标题" if c.title_only else "只查公开署名" if c.signature_only else "标题、署名及正文") + ("，全部包含" if c.require_all else "，包含任一") + "　" + c.keywords


class Job:
    legacy_recovery=True

    def __init__(self, config: Config, emit=lambda data: None, cancel=None):
        self.config=config
        self.emit=emit
        self.cancel=cancel or threading.Event()
        self.root=None
        self.rows=[]
        self.visited=set()
        self.titles=[]
        self.account=""
        self.plan=0
        self.scanned=0
        self.filtered=0
        self.repeats=0
        self.incomplete=0
        self.warnings=[]
        self.boundary=""
        self.planned=False
        self.finished=False
        self.covered=False
        self.stopped=False
        self.fatal=""
        self.media_limited=False
        self.image_cache=OrderedDict()
        self.image_bytes=0
        self.report=None
        self.kept={}
        self.recovered=0
        self.focus_returns=0
        self.journal_error=False
        self.list_high=0
        self.list_unknown=0
        self.drafts=[]
        self.catalog=[]
        self.catalog_tokens=set()
        self.started=0
        self.gaps=[]
        self.pending=0
        self.unconfirmed=[]

    def tell(self, message):
        self.emit({"type":"status","text":message})

    def folder(self):
        if self.root is None:
            name=self.account or ("本地存档" if self.config.mode=="local" else "微信文章")
            suffix=now().strftime("%Y%m%d_%H%M%S")
            self.root=new_folder(self.config.output,safe_name(name,32)+"_"+suffix)
            self.emit({"type":"folder","path":str(self.root)})
        return self.root

    def warn(self, text, *, affects_range=True, checked=False, item=None, reason=""):
        if text and text not in self.warnings:
            self.warnings.append(text)
        if affects_range:
            self.incomplete+=1
        event={"type":"warning","text":text,"checked":checked}
        if item:
            event.update(title=item["title"],published=item["stamp"],note=reason,state="未取得正文")
        self.emit(event)

    def mark(self, row):
        self.rows.append(row)
        if self.legacy_recovery and self.config.mode=="account" and row.files and not self.journal_error:
            try:
                recovery.record(self.folder(),row,self.config)
            except recovery.ERRORS:
                self.journal_error=True
                self.warn("本次无法写入续传记录，已下载的文章不受影响。",affects_range=False)
        self.emit({"type":"result","title":row.title,"published":row.published,"read":row.read or "未知",
                   "has_text":bool(row.files and has_body(row.body,row.bylines)),"editor":editor_label(row.bylines),
                   "state":row.state,"note":row.note,"files":row.files,"saved":bool(row.files),
                   "matched":len(self.rows),"images":row.images,"wanted":row.wanted})

    def media(self, article, row):
        types={}
        urls=[p.value for p in article.parts if p.kind=="image"]
        row.wanted=len(urls)+article.missing_images
        if not self.config.images or not any(k!="txt" for k in self.config.formats):
            if row.wanted:
                row.note="已按选择仅保存文字"
            return types
        unique=list(dict.fromkeys(urls))
        total_size=0
        for i,url in enumerate(unique,1):
            if self.cancel.is_set():
                raise Stopped()
            if not image_url(url):
                continue
            data=article.media.get(url)
            if not data and self.config.mode!="local" and url in self.image_cache:
                data=self.image_cache[url]
                self.image_cache.move_to_end(url)
            if not data and (self.config.mode=="local" or self.media_limited):
                continue
            if total_size>=155*1024*1024:
                break
            try:
                if not data:
                    if i==1 or i%4==0 or i==len(unique):
                        self.tell(f"正在保存配图 {i} / {len(unique)}　{article.title}")
                    if i>1 and self.cancel.wait(.30):
                        raise Stopped()
                    data=get(url,media=True)
                kind=check_image(data)
                if self.config.mode!="local" and url not in self.image_cache and len(data)<=4*1024*1024:
                    # Reuse identical public artwork during this job only.
                    while self.image_cache and self.image_bytes+len(data)>24*1024*1024:
                        self.image_bytes-=len(self.image_cache.popitem(last=False)[1])
                    self.image_cache[url]=data
                    self.image_bytes+=len(data)
                article.media[url]=data
                total_size+=len(data)
                types[url]=kind
            except Verification:
                self.media_limited=True
                self.warn("配图来源限制访问，已停止请求图片。",affects_range=False)
            except ArticleError:
                continue
        row.images=sum(u in types for u in urls)
        if row.images<row.wanted:
            row.note=f"配图仅保存 {row.images} / {row.wanted} 处"
        return types

    def write_files(self,article,row,types):
        return export_story(article,row,self.folder(),self.config.formats,types)

    def save(self, article, *, credits=None, archive_position=None):
        self.scanned+=1
        token=article.key if article.url or not archive_position else ("archive",archive_position)
        if token in self.visited:
            self.repeats+=1
            self.emit({"type":"skip","text":"已跳过重复链接","title":article.title})
            return
        self.visited.add(token)
        if not self.account and article.account and self.config.mode not in ("web","local"):
            self.account=article.account
        if article.account and article.account not in self.titles:
            self.titles.append(article.account)
        reason=self.config.criteria.reason(article,bylines=credits)
        if reason:
            if reason=="发布日期未知":
                self.warn(f"《{article.title}》的发布日期未知，未纳入日期筛选。")
            elif reason=="关键词不符" and not self.config.criteria.title_only and not has_body(article.body,entry_for(article).bylines):
                self.warn(f"《{article.title}》没有可检索的正文，无法确认关键词。")
            else:
                self.filtered+=1
            self.emit({"type":"skip","text":reason,"title":article.title})
            return
        self.tell("正在整理　"+article.title)
        if re.search(r"《\s*》",article.body):
            article.notes.append("正文有空书名号，文内链接标题可能缺失，请核对原文。")
        row=entry_for(article,credits=credits)
        if "txt" in self.config.formats or "body" in self.config.fields:
            row.body=article.body
        if self.config.fields:
            row.state="已整理"
            if "body" in self.config.fields and not has_body(row.body,row.bylines):
                row.state="正文未取得"
                self.warn("有条目未提取到可保存的文字正文。",affects_range=False)
        elif not self.config.formats:
            row.state="已统计" if row.read else "已统计 · 阅读量未知"
            row.note=" · ".join(article.notes)
        else:
            try:
                types=self.media(article,row)
                row.note=" · ".join(x for x in [*article.notes,row.note] if x)
                if self.cancel.is_set():
                    raise Stopped()
                if not types and (not article.body or ("txt" in self.config.formats and not has_body(row.body,row.bylines))):
                    row.state="未取到可保存正文"
                    row.note=" · ".join(x for x in (row.note,"没有可分析的文字正文，已排除空白、占位及单独署名") if x)
                    self.warn(f"《{article.title}》未取得可保存的正文，已保留目录记录。",affects_range=False)
                else:
                    self.tell("正在生成文件　"+article.title)
                    errors=self.write_files(article,row,types)
                    if errors:
                        self.warn(f"《{article.title}》"+"、".join(errors),affects_range=False)
                        row.note=" · ".join(x for x in (row.note,*errors) if x)
                    row.state=("保存失败" if not row.files else "部分格式失败" if errors else
                               "配图不全" if self.config.images and row.images<row.wanted else "已保存")
            except Stopped:
                row.state="停止时尚未保存"
                self.mark(row)
                raise
        if not row.read and self.config.formats:
            row.note=" · ".join(x for x in (row.note,"阅读量未知") if x)
        self.mark(row)

    def listing(self,data,partial=False):
        if not self.config.list_only or not self.account or self.account!=data.get("account"):
            raise ArticleError("列表所属公众号与任务不符，已停止。")
        last=None
        for item in data["items"]:
            if not partial and self.cancel.is_set():
                raise Stopped()
            self.scanned+=1
            token=item["token"]
            if token in self.visited:
                self.repeats+=1
                continue
            self.visited.add(token)
            title,day=tidy(item["title"]),item["stamp"]
            story=Article(title,self.account,"",day,[],read=read_value(item.get("read")),
                          source="微信历史列表",read_source="公众号列表",measured=data["measured"])
            if self.config.criteria.reason(story):
                self.filtered+=1
                continue
            likes=read_value(item.get("like"))
            if likes:
                story.metrics["like_num"]=likes
            last=entry_for(story)
            last.state="列表统计" if last.read else "列表统计 · 阅读量未知"
            last.note="列表未提供原文链接，未核对正文"
            self.rows.append(last)
            self.list_high+=int(last.high=="是")
            self.list_unknown+=int(not last.read)
        if partial:
            return
        self.emit(dict(type="list_progress",scanned=self.scanned,matched=len(self.rows),high=self.list_high,
                       unknown=self.list_unknown,filtered=self.filtered,
                       title=last.title if last else "",read=(last.read or "未知") if last else "未知",
                       published=last.published if last else "",state="列表统计",saved=False,files={}))

    def remember_list(self,data):
        """Keep this run's confirmed list in memory, never in the resume journal."""
        if (self.config.mode!="account" or self.config.list_only or not self.planned
                or not self.account or self.account!=data.get("account") or self.started):
            raise ArticleError("待下载列表与当前公众号任务不符，已停止。")
        for item in data["items"]:
            token=item.get("token")
            if (not token or token in self.catalog_tokens or len(self.catalog)>=self.plan or
                    not tidy(item.get("title")) or not item.get("stamp")):
                raise ArticleError("待下载列表包含无法核对的条目，已停止。")
            self.catalog_tokens.add(token)
            self.catalog.append(dict(item,measured=data["measured"]))

    def keep_list_row(self,item,state,note,url=""):
        # Do not count a title as a saved file, fabricate a URL, or infer a
        # negative keyword match from a body the reader could not inspect.
        read=read_value(item.get("read"))
        story=Article(tidy(item["title"]),self.account,normalize_url(url) if url else "",
                      item["stamp"],[],read=read,source="公众号列表补记",
                      read_source="公众号列表" if read else "未显示",measured=item["measured"])
        if story.url and story.key in self.visited:
            self.repeats+=1
            return
        reason=self.config.criteria.reason(story)
        if reason:
            if (reason=="关键词不符" and not self.config.criteria.title_only) or reason=="发布日期未知":
                self.unconfirmed.append(story.published+" 《"+story.title+"》")
            elif state=="正文未取得":
                self.filtered+=1
            return
        if story.url:
            self.visited.add(story.key)
        likes=read_value(item.get("like"))
        if likes:
            story.metrics["like_num"]=likes
        row=entry_for(story)
        row.state=state
        row.note=note
        self.rows.append(row)

    def finish_list(self):
        if not self.catalog:
            return
        if self.started>self.scanned and self.started<=len(self.catalog):
            self.scanned+=1
            self.gaps.append((self.catalog[self.started-1],self.fatal or "读取中途停止。",""))
        for item,note,url in self.gaps:
            self.keep_list_row(item,"正文未取得",note,url)
        self.pending=max(0,len(self.catalog)-self.scanned)
        for item in self.catalog[self.scanned:]:
            self.keep_list_row(item,"未尝试正文","任务已停止，仅保留本次公众号列表显示的信息。")
        if self.unconfirmed:
            self.warnings.append(f"有 {len(self.unconfirmed)} 篇缺少正文或日期，无法确认筛选条件，未纳入统计。")
        if self.pending:
            self.warnings.append(f"还有 {self.pending} 篇未逐篇处理，列表中已能确认符合条件的条目已注明来源。")

    def process(self, data):
        kind=data["type"]
        if kind=="draft_list":
            if not self.config.list_only or not data.get("account") or (self.drafts and self.drafts[0]["account"]!=data["account"]):
                raise ArticleError("临时列表的公众号名称发生变化。")
            self.drafts.append(data)
        elif kind=="plan":
            self.account=data.get("account","")
            self.plan=data["total"]
            self.planned=True
            self.boundary=data["boundary"]
            self.folder()
            self.emit(data)
        elif kind=="queue":
            self.remember_list(data)
        elif kind=="growth":
            self.plan=max(self.plan,data["total"])
            self.emit(data)
        elif kind=="listing":
            self.drafts.clear()
            self.listing(data)
        elif kind=="progress":
            if self.catalog:
                i=data["position"]
                if (len(self.catalog)!=self.plan or i!=self.scanned+1 or not 1<=i<=self.plan
                        or self.account!=data.get("account") or data["title"]!=self.catalog[i-1]["title"]):
                    raise ArticleError("文章顺序或所属公众号发生变化，已停止。")
                self.started=i
            self.emit(data)
        elif kind=="status":
            self.emit(data)
        elif kind=="skipped":
            self.scanned+=1
            self.filtered+=1
            self.emit({"type":"skip","title":data.get("title",""),"text":data.get("text") or "标题未命中"})
        elif kind=="issue":
            self.scanned+=1
            if "重复链接" in data["text"]:
                self.repeats+=1
                self.emit({"type":"skip","title":data.get("title",""),"text":"已去重"})
            else:
                if self.catalog and self.started==self.scanned:
                    item=self.catalog[self.scanned-1]
                    if (data.get("title")!=item["title"] or data.get("stamp")!=item["stamp"]
                            or self.account!=data.get("account")):
                        raise ArticleError("未取得正文的文章与本次列表不符，已停止。")
                    self.gaps.append((item,data["text"],data.get("url","")))
                self.warn(f'{data.get("stamp","")} 《{data.get("title","未识别文章")}》　{data["text"]}'.strip(),
                          checked=True,item=data if self.catalog else None,reason=data["text"])
        elif kind=="retained":
            self.scanned+=1
            key=(data["publisher"],data["account"],recovery.key_for(data["stamp"],data["title"]))
            kept=self.kept.get(key)
            if not kept or self.account!=data["account"]:
                self.warn("未能核对续传记录，请重新下载《"+data["title"]+"》。")
                if self.catalog:
                    self.gaps.append((self.catalog[self.scanned-1],"续传记录失效，未纳入正文分析。",""))
                return
            found=identity(kept.row.url)
            if found in self.visited:
                self.repeats+=1
                self.emit({"type":"skip","title":data["title"],"text":"已去重"})
                return
            self.tell("正在核对已保存文件　"+data["title"])
            try:
                row=kept.restore(self.folder(),self.config)
            except recovery.ERRORS:
                self.warn("续传文件发生变化，未能保留《"+data["title"]+"》。")
                if self.catalog:
                    self.gaps.append((self.catalog[self.scanned-1],"续传文件发生变化，未保存正文。",""))
                return
            self.visited.add(found)
            self.recovered+=1
            self.mark(row)
        elif kind=="article":
            self.save(data["article"],credits=data.get("credits"),archive_position=data.get("archive_position"))
        elif kind=="background":
            self.focus_returns=data.get("returned",0)
            if self.focus_returns:
                self.tell(f"微信曾请求前台，阅读窗已让出焦点 {self.focus_returns} 次")
        elif kind=="done":
            self.finished=True
            self.covered=data["complete"]
            self.boundary=data["boundary"]

    def collect(self):
        fn={"account":windows_events,"wechat":windows_events,"web":web_events,"local":local_events}[self.config.mode]
        if self.config.resume and self.config.mode=="account" and self.config.formats:
            self.tell("正在检查上次中断的任务及保存文件")
            try:
                self.kept=recovery.previous(self.config,self.cancel)
            except recovery.ERRORS:
                self.kept={}
            if not self.kept:
                self.tell("未找到符合条件的续传记录，开始正常下载")
        with closing(fn(self.config,self.cancel,self.kept) if self.kept else fn(self.config,self.cancel)) as events:
            for data in events:
                if self.cancel.is_set():
                    raise Stopped()
                self.process(data)

    def run(self):
        self.config.validate()
        try:
            self.config.output.mkdir(parents=True,exist_ok=True)
            self.collect()
        except Stopped:
            self.stopped=True
            self.warn("任务已停止，仅整理本次已取得的字段。" if self.config.fields else "已停止下载，已完成的文件仍保留。")
        except ArticleError as exc:
            self.fatal=str(exc)
            if self.scanned<self.started<=len(self.catalog):
                item=self.catalog[self.started-1]
                self.warn(f'{item["stamp"]} 《{item["title"]}》　{self.fatal}',checked=True,item=item,reason=self.fatal)
            else:
                self.warn(self.fatal)
        except PermissionError:
            self.fatal="没有权限写入所选文件夹，请选择其他保存位置。"
            self.warn(self.fatal)
        except OSError as exc:
            self.fatal="无法读写文件，检查磁盘空间和目录权限。系统错误 "+str(exc.errno)
            self.warn(self.fatal)
        except Exception as exc:
            self.fatal="任务意外停止，诊断类型 "+type(exc).__name__
            self.warn(self.fatal)
        return self.finalize()

    def finalize(self):
        if self.config.list_only and self.drafts and not self.finished and not self.rows:
            self.account=self.drafts[0]["account"]
            self.boundary="列表中途停止，已读到 "+self.drafts[-1].get("edge","")+"。仅保留已展开条目，未核对原文链接"
            for pending in self.drafts:
                self.listing(pending,partial=True)
            self.plan=max(self.plan,self.scanned)
        self.drafts.clear()
        self.finish_list()
        stats=numbers(self.rows)
        list_supplement=sum(row.count and row.source=="公众号列表补记" for row in self.rows)
        complete=bool(self.finished and self.covered and not self.incomplete and not self.stopped and self.scanned>=self.plan)
        title=self.account or ("、".join(self.titles[:3])+(" 等" if len(self.titles)>3 else "")) or "微信文章"
        if self.config.fields:
            return self.finalize_fields(stats,list_supplement,complete,title)
        notes=[self.config.scope,self.config.words]
        if self.boundary:
            notes.append(self.boundary)
        if list_supplement:
            notes.append(f"候选 {self.plan} 篇，已检查 {self.scanned} 篇，已保存 {stats['saved']} 篇")
            notes.append(f"符合条件 {stats['total']} 篇，其中列表补记 {list_supplement} 篇")
        else:
            notes.append(f"已检查 {self.scanned} 篇，符合 {stats['total']} 篇，已保存 {stats['saved']} 篇")
        if self.gaps or self.pending:
            notes.append(f"正文未取得 {len(self.gaps)} 篇，未逐篇处理 {self.pending} 篇。列表补记不计入已保存")
        if self.filtered or self.repeats:
            notes.append(f"筛去 {self.filtered} 篇，重复 {self.repeats} 篇")
        if self.recovered:
            notes.append(f"已续传 {self.recovered} 篇，沿用原采集时间和阅读量")
        if self.focus_returns:
            notes.append(f"微信阅读窗曾短暂请求前台，已让出焦点 {self.focus_returns} 次")
        if not complete:
            notes.append("范围未核全，仅显示已取得的结果")
        analysis="txt" in self.config.formats
        written=[row for row in self.rows if row.count and row.files and has_body(row.body,row.bylines)]
        texts=len(written)
        editors=sum(bool(credited_editor(row.bylines)) for row in written)
        if analysis:
            notes.append(f"可检索正文 {texts} 篇，其中有编辑或责任编辑署名 {editors} 篇")
        if not analysis and stats["unclear"]:
            notes.append(f"有 {stats['unclear']} 篇无法确认是否达到 10 万")
        if not analysis and stats["total"]:
            notes.append(f"已确认 10万+ 共 {stats['high']} 篇")
        note=" · ".join(notes)
        if self.root or self.rows:
            try:
                root=self.folder()
                if analysis and texts:
                    self.tell("正在生成离线正文与署名检索页")
                    try:
                        from corpus import export_corpus
                        export_corpus(root,title,self.rows,complete and not self.warnings)
                    except Exception as exc:
                        self.warn("内容分析页生成失败，已保存的单篇文件仍保留。诊断类型 "+type(exc).__name__,affects_range=False)
                if self.config.excel and (self.rows or complete):
                    self.tell("正在生成 Excel 统计表")
                    try:
                        self.report=root/"统计报告.xlsx"
                        export_report(self.report,title,self.config.scope,self.config.words,self.rows,
                                      self.boundary,complete,self.warnings,self.stopped,analysis)
                    except Exception as exc:
                        self.report=None
                        self.warn("Excel 保存失败，诊断类型 "+type(exc).__name__,affects_range=False)
                index_file(root,title,note,self.rows,self.warnings,self.report)
                if self.warnings:
                    extra=["","无法确认筛选条件的文章",*self.unconfirmed] if self.unconfirmed else []
                    atomic(root/"未完成事项.txt",("\r\n".join([title,note,"",*self.warnings,*extra])+"\r\n").encode("utf-8-sig"))
            except OSError as exc:
                self.warn("整理结果文件失败，请检查输出文件夹。系统错误 "+str(exc.errno),affects_range=False)
        issue=bool(self.fatal or self.warnings or not complete or
                   (self.config.images and any(f!="txt" for f in self.config.formats) and stats["wanted"]>stats["images"]))
        if self.legacy_recovery and not issue and self.root and self.config.mode=="account":
            try:
                (self.root/recovery.NAME).unlink(missing_ok=True)
            except OSError:
                pass
        no_download=bool(self.config.formats and not stats["saved"] and (self.fatal or list_supplement))
        status=("已停止" if self.stopped else "未完成" if issue and (not stats["total"] or no_download) else
                "部分完成" if issue else "没有匹配文章" if stats["total"]==0 else "已完成")
        final=dict(type="end",status=status,ok=not issue,account=title,scanned=self.scanned,planned=self.plan,list_only=self.config.list_only,
                   complete=complete,root=str(self.root or ""),report=str(self.report or ""),
                   message=note,fatal=self.fatal,warnings=self.warnings,filtered=self.filtered,
                   gaps=len(self.gaps),pending=self.pending,list_supplement=list_supplement,
                   unconfirmed=len(self.unconfirmed),texts=texts,editors=editors,
                   repeats=self.repeats,recovered=self.recovered,focus_returns=self.focus_returns,boundary=self.boundary,**stats)
        return self.dispatch_final(final)

    def dispatch_final(self,final):
        self.emit(final)
        return final

    def finalize_fields(self,stats,supplement,complete,title):
        """Never call the article, recovery or full-corpus writers in field mode."""
        from columns import records
        from reports import export_fields
        from fieldview import export_table
        keys=self.config.fields
        data=records(self.rows,keys)
        exported=0
        archived=self.config.mode=="local"
        context=dict(complete=complete and not self.warnings,supplement=supplement,
                     listing=self.config.list_only,archived=archived)
        if self.root or data:
            try:
                root=self.folder()
                self.tell("正在导出自选字段")
                for target,writer in (("统计报告.xlsx",export_fields),("内容分析.html",export_table)):
                    try:
                        writer(root/target,data,keys,**context)
                        if target.endswith(".xlsx"):
                            self.report=root/target
                        exported=len(data)
                    except Exception as exc:
                        self.warn(f"{target} 保存失败（{type(exc).__name__}）。",affects_range=False)
                if self.warnings:
                    # Keep diagnostics separate from the selected columns. In
                    # particular do not serialize per-article warnings or text.
                    info=[f"已检查 {self.scanned} 篇，已导出 {exported} 条，列表补记 {supplement} 条。",
                          f"读取失败 {len(self.gaps)} 篇，未逐篇处理 {self.pending} 篇。",
                          self.fatal or ("任务已停止。" if self.stopped else "部分条目或文件未能完整处理，请核对下载清单。")]
                    atomic(root/"未完成事项.txt",("\r\n".join(info)+"\r\n").encode("utf-8-sig"))
            except OSError:
                self.warn("无法写入自选字段，请检查保存位置。",affects_range=False)
        issue=bool(not complete or self.warnings or self.fatal)
        status=("已停止" if self.stopped else "部分完成" if issue and exported else "未完成" if issue
                else "没有匹配文章" if not exported else "已完成")
        editors=sum(r.count and bool(credited_editor(r.bylines)) for r in self.rows)
        texts=sum(r.count and has_body(r.body,r.bylines) for r in self.rows)
        note=f"已检查 {self.scanned} 篇，导出 {exported} 条，共 {len(keys)} 列。"
        if "body" not in keys:
            note+="本次不保存正文。"
        if supplement:
            note+=f"含 {supplement} 条列表补记。"
        if self.boundary:
            note+=" "+self.boundary
        final=dict(type="end",status=status,ok=not issue,account=title,scanned=self.scanned,
                   planned=self.plan,list_only=self.config.list_only,fields=keys,exported=exported,
                   complete=complete,root=str(self.root or ""),report=str(self.report or ""),
                   message=note,fatal=self.fatal,warnings=self.warnings,filtered=self.filtered,
                   gaps=len(self.gaps),pending=self.pending,list_supplement=supplement,
                   unconfirmed=len(self.unconfirmed),texts=texts,editors=editors,repeats=self.repeats,
                   recovered=self.recovered,focus_returns=self.focus_returns,boundary=self.boundary,**stats)
        return self.dispatch_final(final)
