"""Run the existing collector with a frozen queue and per-item SQLite commits."""
from __future__ import annotations
from collections import Counter
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from articles import ArticleError, account_id, identity, normalize_url, folded
from engine import Job
from previous_results import reader_path
from public_web import Verification
from sources import Stopped, windows_events, web_events, local_events
from taskstore import (Store, short_key, public_key, job_folder, restore_payload,
                       encode, stamp, observation, target_id)
from recovery import key_for

PROBLEMS={"未取到可保存正文","保存失败","部分格式失败","配图不全","正文未取得"}
RESUME_ERRORS=(ValueError,TypeError,KeyError,OSError,AttributeError,RuntimeError)


def run_job(config,emit=lambda _:None,cancel=None):
    """Use persisted settings when continuing. The output root can move as a unit."""
    if config.resume:
        return Job(config,emit,cancel).run()  # old pre-1.4 journals only
    config.validate()
    with Store(config.output) as store:
        if config.task_id:
            rec=store.get(config.task_id)
            action=config.task_action
            if (action=="queue")!=(rec["status"]=="queued"):
                raise ValueError("排队状态已变动，请刷新任务中心。")
            if rec["status"] in ("done","cancelled"):
                raise ValueError("该任务已完成或已移出，不会重复采集。")
            current=config.reopen_current
            config=store.config(config.task_id,action)
            if current:
                config=replace(config,links=(),active=True,reopen_current=True)
            config.validate()
            if action=="retry" and not any(r["state"]=="failed" or
                   (r["state"]=="active" and r["reason"]) for r in store.items(config.task_id,False)):
                raise ValueError("没有已失败的文章。只重试失败不会读取尚未处理的文章。")
            job_id=config.task_id
        else:
            job_id=store.create(config)
        return DurableJob(config,emit,cancel,store,job_id).run()


def input_card(value,cfg,archive=False):
    token=short_key(value)
    if archive:
        return {"token":token,"title":value.split("\n")[1],"archive":True}
    if cfg.mode=="local":
        return {"token":token,"title":Path(value).name,"locator":value}
    return {"token":token,"title":value,"locator":normalize_url(value)}


class DurableJob(Job):
    legacy_recovery=False

    def __init__(self,config,emit,cancel,store,job_id):
        super().__init__(config,emit,cancel)
        self.store=store
        self.key=job_id
        self.rec=store.get(job_id)
        self.retry=config.task_action=="retry"
        self.sealed=bool(self.rec["sealed"])
        self.prior=self.sealed
        self.publisher=self.rec["publisher"]
        self.account=self.rec["account"]
        self.active_token=""
        self.cards=[]
        self.selected=None
        self.attempts=0
        self.skipped_ambiguous=0
        self.held={}
        self.partial_files={}
        self.kept_links=set()
        self.plan_covered=False
        self.is_archive=bool(config.mode=="local" and config.fields and reader_path(config.paths))
        self.blocked=False
        self.work_plan=0
        if self.rec["folder"]:
            self.root=job_folder(config.output,self.rec["folder"])
            if not self.root.is_dir():
                raise ValueError("没有找到原任务的结果目录。请将「拾页记录」和原结果目录一起放在保存位置。")

    def folder(self):
        new=self.root is None
        folder=super().folder()
        if new:
            self.store.update(self.key,folder=folder.name)
        return folder

    def targets(self):
        items=list(self.store.items(self.key,False))
        unique=Counter(key_for(x["card"]["stamp"],x["card"]["title"]) for x in items) if self.config.mode=="account" else {}
        self.tell("正在核对已完成的记录和文件")
        if self.root:
            self.emit(dict(type="folder",path=str(self.root)))
        for item in self.store.items(self.key):
            if self.cancel.is_set(): raise Stopped()
            if item["state"]=="failed" and item["payload"]:
                try:
                    partial=restore_payload(item["payload"],self.root)
                    if partial.state=="部分格式失败" and partial.files:
                        self.partial_files[item["token"]]=partial
                except RESUME_ERRORS:
                    pass
            if item["state"]!="ok": continue
            token=item["token"]
            try:
                row=restore_payload(item["payload"],self.root)
            except RESUME_ERRORS:
                if self.retry:
                    # Do not widen a failure-only retry to a different item.
                    self.store.changed(self.key,token,"已完成文件发生变化，请继续未完成。")
                    self.warn("有已完成文件后来发生变化，本次不会扩大重试范围。请使用继续未完成。",affects_range=False)
                else:
                    self.store.changed(self.key,token,"上一批文件缺失或已变动")
                continue
            self.held[token]=row
            if item["url_key"]: self.kept_links.add(item["url_key"])
            if row.url: self.visited.add(identity(row.url))
        self.recovered=len(self.held)
        selected={}
        original_failures={r["token"] for r in items if r["state"]=="failed"} if self.retry else None
        for item in self.store.items(self.key,False):
            card=item["card"]
            if self.retry and item["token"] not in original_failures: continue
            if item["state"] not in (("failed",) if self.retry else ("pending","failed")):
                continue
            if unique and unique[key_for(card["stamp"],card["title"])]!=1:
                self.skipped_ambiguous+=1
                continue
            selected[item["token"]]=card
        if self.skipped_ambiguous:
            self.warn(f"原列表中有 {self.skipped_ambiguous} 条同日重名，无法可靠区分，已保留原状态。")
        return selected

    def write_files(self,article,row,types):
        """If one format failed, keep the already verified files of this edition."""
        original=self.partial_files.get(self.active_token)
        if (original and row.url and identity(row.url)==identity(original.url)
                and (original.published,original.title,original.body_chars)==(row.published,row.title,row.body_chars)
                and (not original.body or original.body==article.body)
                and (not self.config.images or original.images==original.wanted==row.wanted)):
            from publish import export_story
            row.files.update(original.files)
            remaining=tuple(fmt for fmt in self.config.formats if fmt not in row.files)
            return export_story(article,row,self.folder(),remaining,types) if remaining else []
        return super().write_files(article,row,types)

    def collect(self):
        self.store.start(self.key)
        self.emit({"type":"task","id":self.key,"action":self.config.task_action})
        cfg=self.config
        if self.sealed:
            self.selected=self.targets()
            self.tell(f"核对通过 {self.recovered} 条，本次只处理 {len(self.selected)} 条")
            if not self.selected:
                self.finished=True
                self.covered=bool(self.rec["covered"])
                self.boundary=self.rec["boundary"]
                return
        if cfg.mode=="account":
            if self.selected is None:
                stream=windows_events(cfg,self.cancel)
            else:
                if not cfg.expected_account:
                    raise ArticleError("原任务缺少公众号名称，已停止。")
                stream=windows_events(cfg,self.cancel,targets=tuple(self.selected),publisher=self.publisher)
        elif cfg.mode=="wechat":
            stream=windows_events(cfg,self.cancel)
        elif cfg.mode=="web":
            if self.selected is not None:
                urls=tuple(x["locator"] for x in self.selected.values())
                if not all(normalize_url(u)==u and u for u in urls): raise ArticleError("恢复的公开链接无效。")
                cfg=replace(cfg,links=urls,related=False)
            stream=web_events(cfg,self.cancel)
        else:
            if self.selected is not None and not self.is_archive:
                paths=tuple(Path(x["locator"]) for x in self.selected.values())
                if any(p.suffix.lower() not in {".html",".mhtml",".htm",".mht"} or p.is_symlink()
                       or not any(p.resolve()==a.resolve() or (a.is_dir() and a.resolve() in p.resolve().parents)
                                  for a in cfg.paths) for p in paths):
                    raise ArticleError("存档位置已变动，请核对原来源。")
                cfg=replace(cfg,paths=paths)
            stream=local_events(cfg,self.cancel)
        with closing(stream):
            try:
                discard=False
                for event in stream:
                    if self.cancel.is_set(): raise Stopped()
                    kind=event["type"]
                    if self.is_archive and self.selected is not None:
                        if kind=="progress":
                            discard=self.cards[event["position"]-1]["token"] not in self.selected
                        if discard and kind in ("article","progress","issue","skipped"):
                            continue
                    self.process(event)
            except Verification:
                self.blocked=True
                raise

    def seal(self,cards):
        if len({c["token"] for c in cards})!=len(cards):
            raise ArticleError("列表存在重复定位标记，未开始处理。")
        if self.selected is not None:
            if not self.is_archive and any(c["token"] not in self.selected for c in cards):
                raise ArticleError("返回了原任务之外的条目，已停止。")
            return
        if not cards and not self.plan_covered:
            return
        if self.config.mode=="account" and self.config.fields:
            fields=set(self.config.fields)
            ignored=set()
            if not fields.intersection({"read","high","read_source"}): ignored.add("read")
            if "like_num" not in fields: ignored.add("like")
            if ignored:
                cards=[{k:v for k,v in c.items() if k not in ignored} for c in cards]
        self.store.initialize(self.key,cards,self.plan_covered,self.boundary)
        self.sealed=True

    def note_plan(self,data):
        account=data.get("account","")
        if self.account and account and folded(self.account)!=folded(account):
            raise ArticleError("当前公众号与原任务不一致，未打开列表文章。")
        key=data.get("publisher","")
        if key and self.publisher and self.publisher!=key:
            raise ArticleError("公众号标识与原任务不一致，已停止。")
        self.publisher=key or self.publisher
        self.plan_covered=bool(data.get("complete",True))
        self.work_plan=data["total"]
        if not self.prior:
            self.store.update(self.key,account=account or self.account,publisher=self.publisher,
                              planned=self.work_plan,covered=int(self.plan_covered),boundary=data["boundary"])
        super().process(data)
        if self.config.related and self.rec["account"]:
            self.account=self.rec["account"]
        if "inputs" in data:
            self.cards=[input_card(x,self.config,data.get("archive",False)) for x in data["inputs"]]
            self.seal(self.cards)
        elif self.config.mode=="wechat":
            self.cards=[{"token":"single","title":"微信单篇"}]
            self.seal(self.cards)
            self.start_item("single")
        elif not self.work_plan and not self.config.list_only:
            self.seal([])

    def start_item(self,token):
        if self.active_token:
            raise ArticleError("上一条尚未确认，已暂停任务。")
        if self.selected is not None and token not in self.selected:
            raise ArticleError("超出选定的任务范围，读取已停止。")
        self.store.begin_item(self.key,token)
        self.active_token=token
        self.attempts+=1

    def commit_item(self,status,reason="",row=None):
        if not self.active_token: return
        self.store.commit(self.key,self.active_token,status,reason,row,self.config,self.root)
        self.active_token=""

    def mark(self,row):
        if self.active_token:
            if self.config.mode in ("account","wechat"):
                publisher=account_id(row.url)
                if publisher and self.publisher and self.publisher!=publisher:
                    raise ArticleError("原文公众号与记录不符。")
                if publisher and not self.publisher:
                    self.publisher=publisher
                    self.store.update(self.key,publisher=publisher)
            if row.state=="停止时尚未保存":
                self.store.interrupted(self.key,self.active_token)
                self.active_token=""
            elif row.state in PROBLEMS:
                self.commit_item("failed",row.note or row.state,row)
            else:
                self.commit_item("ok","",row)
        super().mark(row)

    def process(self,data):
        kind=data["type"]
        if kind=="plan":
            self.note_plan(data)
            return
        if kind=="queue":
            super().process(data)
            if len(self.catalog)==self.work_plan:
                self.cards=self.catalog
                self.seal(self.cards)
            return
        if kind=="growth" and data.get("inputs"):
            more=[input_card(x,self.config) for x in data["inputs"]]
            with self.store.db:
                self.store.db.executemany("INSERT INTO items(job,token,seq,card,state) VALUES(?,?,?,?,'pending')",
                    ((self.key,x["token"],n,encode(x)) for n,x in enumerate(more,len(self.cards)+1)))
                self.store.db.execute("UPDATE jobs SET planned=? WHERE id=?",(data["total"],self.key))
            self.cards.extend(more)
        if kind=="progress":
            super().process(data)
            if self.config.mode!="local" or self.is_archive:
                self.start_item(self.cards[data["position"]-1]["token"])
            return
        if kind in ("article","issue","skipped"):
            if data.get("locator") and self.config.mode=="local":
                self.start_item(short_key(data["locator"]))
            if not self.active_token and self.config.mode=="account" and not self.config.list_only:
                if not self.planned and kind=="article":
                    # A seed page alone is not a completed account scan.
                    self.warn("未取得可核对的历史清单，原入口仍可继续使用。")
                    return
                raise ArticleError("未找到当前文章的任务记录。")
            if kind=="article":
                story=data["article"]
                if self.account and self.config.mode in ("account","wechat") and folded(story.account)!=folded(self.account):
                    raise ArticleError("当前文章与原公众号名称不符。")
                if self.publisher and self.config.mode in ("account","wechat") and account_id(story.url) not in ("",self.publisher):
                    raise ArticleError("当前文章与原公众号标识不符。")
                if self.active_token and self.config.mode!="account":
                    if self.config.mode=="wechat" and self.selected is not None:
                        original=self.selected[self.active_token]
                        if original.get("stamp") and (original["stamp"]!=story.published or original["title"]!=story.title):
                            raise ArticleError("这篇微信文章与上次不一致，请重新选中原文章。")
                    self.store.describe(self.key,self.active_token,story.title,story.published)
                if self.config.related:
                    if not self.account:
                        self.account=story.account
                        self.publisher=account_id(story.url)
                        self.store.update(self.key,account=self.account,publisher=self.publisher)
                    elif (folded(self.account)!=folded(story.account) or
                            self.publisher and account_id(story.url) not in ("",self.publisher)):
                        return self.process({"type":"skipped","title":story.title,"text":"公众号不匹配"})
                if self.catalog:
                    card=self.cards[self.started-1]
                    if key_for(card["stamp"],card["title"])!=key_for(story.published,story.title):
                        raise ArticleError("文章日期或标题与原列表不符，未纳入此次结果。")
                if public_key(story.url) in self.kept_links:
                    self.scanned+=1
                    self.repeats+=1
                    self.commit_item("skip","重复链接")
                    self.emit({"type":"skip","text":"已跳过重复链接","title":story.title})
                    return
            before=(self.filtered,self.repeats)
            super().process(data)
            if self.active_token:
                if kind=="issue" and "重复链接" not in data["text"]:
                    self.commit_item("failed",data["text"])
                elif kind=="article" and before==(self.filtered,self.repeats):
                    self.commit_item("failed","缺少正文或发布日期，无法核实筛选条件。")
                else:
                    self.commit_item("skip","重复链接" if self.repeats>before[1] else data.get("text","不符合筛选条件"))
            return
        super().process(data)

    def rebuild(self):
        """Combine cached successes and current work once, never append duplicates."""
        db=self.store
        rec=db.get(self.key)
        self.account=rec["account"] or self.account
        self.catalog=[]
        self.visited=set()
        self.rows=[]
        self.titles=[]
        self.gaps=[]
        self.pending=0
        self.filtered=0
        self.repeats=0
        self.unconfirmed=[]
        self.plan=rec["planned"]
        current_boundary=self.boundary
        self.boundary=rec["boundary"]
        if self.prior and self.selected and current_boundary and current_boundary!=self.boundary and not self.covered:
            self.boundary+="。本次核对："+current_boundary
        self.covered=bool(rec["covered"]) and (not self.selected or self.covered)
        missing=[]
        for item in db.items(self.key):
            token=item["token"]
            state=item["state"]
            card=item["card"]
            row=None
            if item["payload"] and state in ("ok","failed"):
                try:
                    row=self.held.get(token) or restore_payload(item["payload"],self.root,verify=False)
                except RESUME_ERRORS:
                    db.changed(self.key,token,"已完成的文件缺失或发生变动")
                    state="failed"
                    self.warn("部分已保存文件无法核对，请在任务中心继续未完成。")
            if state=="ok" and row:
                if row.account and row.account not in self.titles: self.titles.append(row.account)
                if row.url: self.visited.add(identity(row.url))
                self.rows.append(row)
                continue
            if state=="skip":
                if "重复" in item["reason"]: self.repeats+=1
                else: self.filtered+=1
                continue
            if state=="failed":
                self.gaps.append(token)
                if row:
                    self.rows.append(row)
                    continue
            else:
                self.pending+=1
            if self.config.mode=="account" and card.get("stamp"):
                missing.append((card,state,item["reason"]))
        for card,state,reason in missing:
            if state=="failed":
                self.keep_list_row(card,"正文未取得",reason or "上次未取得正文。")
            else:
                self.keep_list_row(card,"未尝试正文","仅保留本次列表可确认的数据，尚未逐篇处理。")
        self.scanned=max(0,self.plan-self.pending)
        if self.pending or self.gaps:
            self.warn(f"待处理 {self.pending} 条，失败 {len(self.gaps)} 条。可在任务中心继续或只重试失败。")
        if self.unconfirmed:
            self.warnings.append(f"有 {len(self.unconfirmed)} 条尚无法核实筛选条件，未计入导出结果。")
        if self.stopped:
            self.finished=False
        if self.prior and self.selected and not self.covered and not self.pending and not self.gaps:
            self.warn("原清单尚未核全，本次仅处理已确认的任务条目。",affects_range=False)

    def finalize(self):
        if self.active_token:
            if self.stopped or self.blocked or not self.fatal:
                self.store.interrupted(self.key,self.active_token)
                self.active_token=""
            else:
                self.commit_item("failed",self.fatal)
        if self.sealed:
            self.rebuild()
        elif self.config.mode=="account" and not self.config.list_only:
            # No complete list yet. Never manufacture an unfinished title queue.
            self.catalog=[]
        return super().finalize()

    def dispatch_final(self,final):
        db=self.store
        if self.config.list_only and (self.rows or self.finished):
            # The list-only source never opens details. On an interrupted scan
            # rediscover the list instead of treating its parts as failed stories.
            with db.db:
                db.db.execute("DELETE FROM readings WHERE job=?",(self.key,))
                for i,row in enumerate(self.rows):
                    token=str(i)
                    db.db.execute("INSERT INTO readings VALUES(?,?,?,?,?)",
                        (self.key,token,target_id(self.config,self.key,token,row),stamp(),
                         observation(row,self.config,self.root.name)))
        if not self.sealed and not self.config.list_only:
            self.pending=max(0,self.plan-self.scanned)
        actual=self.attempts
        failed=len(self.gaps)
        failed_export=any(w.startswith(("Excel 保存失败","内容分析页生成失败","统计报告.xlsx 保存失败","内容分析.html 保存失败",
                                     "整理结果文件失败","无法写入自选字段")) for w in self.warnings)
        files_ok=not failed_export and bool(not self.rows or (not self.config.excel or self.report) and
                      (not self.config.fields or self.root and (self.root/"内容分析.html").is_file()))
        if self.stopped: status="paused"
        elif self.pending or failed: status="partial"
        elif not files_ok or (self.sealed and not self.finished): status="export"
        elif final["ok"]: status="done"
        else: status="review"
        if self.config.list_only and not self.finished: status="paused"
        if status=="done" and self.root and self.config.task_id:
            memo=self.root/"未完成事项.txt"
            if memo.is_file() and not memo.is_symlink() and memo.resolve().parent==self.root.resolve():
                from publish import atomic
                try:
                    if memo.stat().st_size<=2_000_000:
                        old=memo.read_text("utf-8-sig")
                        if "已检查 " in old and (" 篇，已导出 " in old or " 篇，符合 " in old or " 篇，已保存 " in old):
                            atomic(memo,"此前的未完成事项已处理。请查看同目录中更新的结果文件。\r\n".encode("utf-8-sig"))
                except (UnicodeError,OSError):
                    final["message"]+=" 原未完成事项文件被占用，请以新报告为准。"
        detail=final["fatal"] or (self.warnings[-1] if self.warnings else final["message"])
        db.update(self.key,status=status,message=str(detail)[:700])
        good=db.db.execute("SELECT COUNT(*) FROM items WHERE job=? AND state='ok'",(self.key,)).fetchone()[0]
        if self.stopped: final["status"]="已暂停"
        elif status=="export": final["status"]="待重新导出"
        elif status=="partial": final["status"]="部分完成"
        elif status=="review" and self.sealed: final["status"]="需核对"
        final.update(task_id=self.key,action=self.config.task_action,failed=failed,pending=self.pending,
                     completed_items=good,has_manifest=self.sealed,
                     can_continue=bool(status in ("partial","paused","export") or status=="review" and not self.sealed),
                     attempted=actual,prior_success=len(self.held),task_status=status,
                     queue_stop=bool(self.blocked or self.media_limited or self.stopped or self.fatal or not files_ok))
        if self.prior:
            final["message"]+=f" 本轮处理 {actual} 条，沿用 {self.recovered} 条，仍有 {failed} 条失败、{self.pending} 条待处理。"
        return super().dispatch_final(final)
