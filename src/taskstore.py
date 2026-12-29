"""Durable task queue and article ledger in the user's chosen output directory."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import asdict
from datetime import date
from hashlib import sha256
from pathlib import Path

from articles import ArticleError, Criteria, account_id, identity, normalize_url, now
from bylines import body_from_text, has_body
from publish import Entry
from recovery import digest

DIRECTORY="拾页记录"
DATABASE="任务与历史.sqlite3"
STATE={"pending":"待处理","active":"读取中","ok":"已完成","failed":"失败","skip":"已跳过"}
MODES={"account":"整个公众号","web":"公开链接","local":"本地存档","wechat":"微信单篇"}
LABELS={"queued":"排队中","running":"上次中断","partial":"部分完成","paused":"已暂停",
        "done":"已完成","review":"需核对","export":"待导出","cancelled":"已移出"}
SCHEMA="""
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, config TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
    status TEXT NOT NULL, account TEXT DEFAULT '', publisher TEXT DEFAULT '', folder TEXT DEFAULT '',
    planned INTEGER DEFAULT 0, sealed INTEGER DEFAULT 0, covered INTEGER DEFAULT 0,
    boundary TEXT DEFAULT '', message TEXT DEFAULT '', tries INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS items (
    job TEXT NOT NULL REFERENCES jobs(id), token TEXT NOT NULL, seq INTEGER NOT NULL,
    state TEXT NOT NULL, card TEXT NOT NULL, reason TEXT DEFAULT '', attempts INTEGER DEFAULT 0,
    payload TEXT DEFAULT '', url_key TEXT DEFAULT '', stamp TEXT DEFAULT '',
    PRIMARY KEY(job,token), UNIQUE(job,seq)
);
CREATE INDEX IF NOT EXISTS by_state ON items(job,state);
CREATE TABLE IF NOT EXISTS readings (
    job TEXT NOT NULL, token TEXT NOT NULL, url_key TEXT NOT NULL, scan_time TEXT NOT NULL,
    details TEXT NOT NULL, PRIMARY KEY(job,token)
);
CREATE INDEX IF NOT EXISTS editions ON readings(url_key,scan_time);
CREATE TABLE IF NOT EXISTS templates (
    name TEXT PRIMARY KEY, fields TEXT NOT NULL, updated TEXT NOT NULL
);
"""

def stamp():
    return now().strftime("%Y-%m-%d %H:%M:%S")

def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))

def short_key(raw):
    return sha256(raw.encode("utf-8")).hexdigest()

def public_key(url):
    return short_key(identity(url)) if normalize_url(url) else ""

def pack(cfg):
    c=asdict(cfg.criteria)
    for k in ("start","end"):
        c[k]=str(c[k] or "")
    return encode(dict(mode=cfg.mode,criteria=c,active=cfg.active,
        links=[normalize_url(s,allow_album=True) for s in cfg.links],
        paths=[str(Path(p).absolute()) for p in cfg.paths],excel=cfg.excel,
        formats=list(cfg.formats),fields=list(cfg.fields),images=cfg.images,
        background=cfg.background,related=cfg.related,list_only=cfg.list_only,
        expected_account=cfg.expected_account))

def unpack(raw,base):
    from engine import Config
    args=json.loads(raw)
    keys={"mode","criteria","active","links","paths","excel","formats","fields",
          "images","background","related","list_only","expected_account"}
    if set(args)!=keys:
        raise ValueError("任务设置损坏，未执行。")
    c=args.pop("criteria")
    for k in ("start","end"):
        c[k]=date.fromisoformat(c[k]) if c[k] else None
    args["paths"]=tuple(Path(p) for p in args["paths"])
    for k in ("links","formats","fields"):
        args[k]=tuple(args[k])
    return Config(output=Path(base),criteria=Criteria(**c),**args)

def database(base):
    return Path(base)/DIRECTORY/DATABASE


def queue_count(base):
    """Checking the badge must not create an empty library or initialize its schema."""
    path=database(Path(base).resolve())
    if not path.is_file():
        return 0
    if path.resolve()!=path or path.is_symlink():
        raise ValueError("任务数据库的位置已变动。")
    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=0.15)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        return db.execute("SELECT COUNT(*) FROM jobs WHERE status='queued'").fetchone()[0]
    finally:
        db.close()


def job_folder(base,name):
    base=Path(base).resolve()
    if (not name or name in (".","..") or Path(name).name!=name or
            any(ch in name for ch in "/\\:") or name!=name.rstrip(" .")):
        raise ValueError("任务结果目录名称无效。")
    folder=base/name
    if folder.is_symlink() or folder.resolve()!=folder or folder.resolve().parent!=base:
        raise ValueError("任务目录已变动，请检查保存位置。")
    return folder

def output_files(root,row):
    """Fingerprints for all files, including Markdown sidecar images."""
    files={}
    root=Path(root).resolve()
    folder=root/"文章"
    if folder.resolve()!=folder or folder.is_symlink():
        raise ValueError("文章目录已变动")
    for ext,name in row.files.items():
        p=root/name
        if (ext not in {"md","txt","pdf","html"} or ":" in name or p.suffix!="."+ext or
                p.parent!=folder or p.is_symlink() or p.resolve().parent!=folder or not p.is_file()):
            raise ValueError("文章文件已变动")
        files[name]=p
        if ext=="md" and row.images:
            photos=p.parent/(p.stem+"_配图")
            if photos.resolve()!=photos or photos.is_symlink() or not photos.is_dir():
                raise ValueError("配图目录已变动")
            imgs=[x for x in photos.iterdir() if re.fullmatch(r"\d+\.(jpg|jpeg|gif|png|webp|avif|bmp)",x.name)]
            if not imgs or any(not x.is_file() or x.is_symlink() or x.resolve().parent!=photos for x in imgs):
                raise ValueError("配图文件已变动")
            files.update((p.relative_to(root).as_posix(),p) for p in imgs)
    return files

def saved_payload(row,cfg,root):
    names=output_files(root,row)
    doc=asdict(row)
    if not cfg.fields or "body" not in cfg.fields:
        doc.pop("body",None)
    if cfg.fields:
        chosen=set(cfg.fields)
        # The task needs a public list title, a date and an account to locate a
        # card again. Never retain snippets, raw credits or body by default.
        allowed=chosen & {"editor","responsible_editor","author","proofreader","reporter","raw"}
        if "editor" in chosen: allowed.add("responsible_editor")
        if "credit_source" in chosen: allowed.add("source")
        doc["bylines"]={k:v for k,v in doc["bylines"].items() if k in allowed}
        doc["metrics"]={k:v for k,v in doc["metrics"].items() if k in chosen}
        if "url" not in chosen: doc["url"]=""
        if not chosen.intersection(("read","high","read_source")): doc["read"]=""
        if not chosen.intersection(("read","high","read_source")): doc["read_source"]=""
        if "chars" not in chosen and "body" not in chosen: doc["body_chars"]=0
        doc["note"]=""
    return encode({"row":doc,"hashes":{k:digest(v) for k,v in names.items()}})

def restore_payload(payload,root,*,verify=True):
    saved=json.loads(payload)
    entry=Entry(**saved["row"])
    if entry.url and normalize_url(entry.url)!=entry.url:
        raise ValueError("旧记录中的原文地址无效")
    files=output_files(root,entry)
    if verify and (set(files)!=set(saved["hashes"]) or
                   any(digest(f)!=saved["hashes"][k] for k,f in files.items())):
        raise ValueError("文章文件已修改或缺失")
    if "txt" in entry.files:
        entry.body=body_from_text(files[entry.files["txt"]].read_bytes())
        if not has_body(entry.body,entry.bylines) or len(entry.body)!=entry.body_chars:
            raise ValueError("已存 TXT 无法核对")
    return entry

def observation(row,cfg,folder):
    """A point-in-time public article snapshot. Never duplicate article text."""
    fields=set(cfg.fields)
    read_ok=not fields or bool(fields.intersection(("read","high")))
    allowed=not fields or "editor" in fields
    resp=allowed or "responsible_editor" in fields
    from bylines import credit_value
    url=row.url if not fields or "url" in fields else ""
    return encode(dict(account=row.account,title=row.title,published=row.published,url=url,
        read=row.read if read_ok else "",measured=row.measured,source=row.source,read_source=row.read_source if read_ok else "",
        editor=credit_value(row.bylines,"editor") if allowed else "",
        responsible_editor=credit_value(row.bylines,"responsible_editor") if resp else "",
        can_read=read_ok,can_editor=(allowed or resp) and not cfg.list_only,
        folder=folder,files=row.files))

def target_id(cfg,job_id,token,row):
    if row and normalize_url(row.url):
        return public_key(row.url)
    # No link: do not collapse separate posts or assume that identical names
    # identify a single article in different runs.
    return "unlinked:"+short_key(job_id+"\n"+token)

def connect(base):
    base=Path(base).resolve()
    path=database(base)
    if path.parent.resolve()!=path.parent or path.is_symlink() or path.resolve().parent!=path.parent:
        raise ValueError("任务数据库的位置已变动。")
    base.mkdir(parents=True,exist_ok=True)
    path.parent.mkdir(exist_ok=True)
    cx=sqlite3.connect(path,timeout=6)
    cx.row_factory=sqlite3.Row
    try:
        cx.execute("PRAGMA trusted_schema=OFF")
        cx.execute("PRAGMA foreign_keys=ON")
        cx.execute("PRAGMA synchronous=FULL")
        cx.executescript(SCHEMA)
    except Exception:
        cx.close()
        raise
    return cx


class Store:
    def __init__(self,base):
        self.base=Path(base).resolve()
        self.db=connect(self.base)

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.db.close()

    def create(self,cfg,queued=False):
        cfg.validate()
        if queued and cfg.active:
            raise ValueError("排队时请取消「使用微信当前页」，每个公众号分别粘贴一条文章链接，以免后续读到别的页面。")
        if queued and cfg.resume:
            raise ValueError("旧版续传任务请单独启动。")
        when=stamp()
        job=uuid.uuid4().hex
        with self.db:
            self.db.execute("INSERT INTO jobs (id,config,created,updated,status,account,publisher) VALUES (?,?,?,?,?,?,?)",
                (job,pack(cfg),when,when,"queued" if queued else "running",cfg.expected_account,
                 account_id(cfg.links[0]) if cfg.links and cfg.mode in ("wechat","account") else ""))
        return job

    def get(self,job):
        x=self.db.execute("SELECT * FROM jobs WHERE id=?",(job,)).fetchone()
        if not x: raise ValueError("当前保存位置找不到该任务。")
        return dict(x)

    def config(self,job,action="continue"):
        from dataclasses import replace
        rec=self.get(job)
        cfg=unpack(rec["config"],self.base)
        cfg=replace(cfg,task_id=job,task_action=action,expected_account=rec["account"] or cfg.expected_account)
        return cfg

    def update(self,job,**values):
        valid={"folder","status","account","publisher","boundary","covered","sealed","planned","tries","message"}
        if not set(values)<=valid: raise ValueError("未知任务字段")
        values["updated"]=stamp()
        with self.db:
            self.db.execute("UPDATE jobs SET "+",".join(k+"=?" for k in values)+" WHERE id=?",
                            (*values.values(),job))

    def queue(self):
        return [r[0] for r in self.db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY rowid")]

    def remove_queued(self,job):
        with self.db:
            self.db.execute("UPDATE jobs SET status='cancelled',updated=? WHERE id=? AND status='queued'",(stamp(),job))

    def jobs(self):
        return [dict(r) for r in self.db.execute("""
            SELECT j.*, COUNT(i.token) AS number,
              COALESCE(SUM(i.state='ok'),0) AS good,COALESCE(SUM(i.state='skip'),0) AS skipped,
              COALESCE(SUM(i.state='pending' OR (i.state='active' AND i.reason='')),0) AS pending,
              COALESCE(SUM(i.state='failed' OR (i.state='active' AND i.reason<>'')),0) AS failed,
              (SELECT COUNT(*) FROM readings r WHERE r.job=j.id) AS observations
            FROM jobs j LEFT JOIN items i ON i.job=j.id WHERE j.status<>'cancelled'
            GROUP BY j.id ORDER BY j.rowid DESC""")]

    def items(self,job,include_data=True):
        columns="*" if include_data else "token,seq,card,state,reason,attempts,url_key,stamp"
        for r in self.db.execute("SELECT "+columns+" FROM items WHERE job=? ORDER BY seq",(job,)):
            data=dict(r)
            data["card"]=json.loads(data["card"])
            yield data

    def start(self,job):
        rec=self.get(job)
        if rec["status"]=="cancelled": raise ValueError("该任务已移出队列。")
        with self.db:
            self.db.execute("UPDATE items SET state=CASE WHEN reason='' THEN 'pending' ELSE 'failed' END WHERE job=? AND state='active'",(job,))
            self.db.execute("UPDATE jobs SET status='running',tries=tries+1,updated=? WHERE id=?",(stamp(),job))

    def initialize(self,job,cards,covered,boundary):
        with self.db:
            self.db.executemany("""INSERT INTO items(job,token,seq,card,state)
                     VALUES (?,?,?,?,'pending')""",
                     ((job,c["token"],n,encode(c)) for n,c in enumerate(cards,1)))
            self.db.execute("UPDATE jobs SET sealed=1,covered=?,planned=?,boundary=?,updated=? WHERE id=?",
                            (int(covered),len(cards),boundary,stamp(),job))

    def begin_item(self,job,token):
        with self.db:
            result=self.db.execute("""UPDATE items SET state='active',attempts=attempts+1,stamp=?
                WHERE job=? AND token=? AND state IN ('pending','failed')""",(stamp(),job,token))
            if result.rowcount!=1: raise ArticleError("待处理条目与原任务不符，未重复读取。")

    def describe(self,job,token,title,published):
        with self.db:
            record=self.db.execute("SELECT card FROM items WHERE job=? AND token=?",(job,token)).fetchone()
            if not record: raise ValueError("条目不存在")
            card=json.loads(record["card"])
            card.update(title=title,stamp=published)
            self.db.execute("UPDATE items SET card=? WHERE job=? AND token=?",(encode(card),job,token))

    def commit(self,job,token,status,reason="",row=None,cfg=None,root=None):
        if status not in ("ok","failed","skip") or status=="ok" and not row:
            raise ValueError("无效的文章保存状态。")
        payload=saved_payload(row,cfg,root) if row else ""
        key=target_id(cfg,job,token,row) if row else ""
        when=stamp()
        with self.db:
            result=self.db.execute("""UPDATE items SET state=?,reason=?,payload=?,url_key=?,stamp=?
                WHERE job=? AND token=? AND state='active'""",(status,reason[:700],payload,key,when,job,token))
            if result.rowcount!=1: raise ArticleError("无法核对需要保存的任务条目。")
            if status=="ok" and row:
                self.db.execute("INSERT OR REPLACE INTO readings VALUES (?,?,?,?,?)",
                                (job,token,key,when,observation(row,cfg,root.name)))
            self.db.execute("UPDATE jobs SET updated=? WHERE id=?",(when,job))

    def interrupted(self,job,token):
        with self.db:
            self.db.execute("""UPDATE items SET state=CASE WHEN reason='' THEN 'pending' ELSE 'failed' END
                            WHERE job=? AND token=? AND state='active'""",(job,token))

    def changed(self,job,token,reason):
        with self.db:
            self.db.execute("UPDATE items SET state='failed',reason=?,payload='' WHERE job=? AND token=?",(reason,job,token))

    def templates(self):
        from columns import validate_fields
        results={}
        for r in self.db.execute("SELECT name,fields FROM templates ORDER BY updated DESC,name"):
            try: results[r["name"]]=validate_fields(tuple(json.loads(r["fields"])))
            except (ValueError,TypeError): continue
        return results

    def save_template(self,name,keys):
        from columns import validate_fields
        name=name.strip()
        if not name or len(name)>30: raise ValueError("模板名称请填写 1 到 30 个字。")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO templates VALUES (?,?,?)",(name,encode(validate_fields(keys)),stamp()))

    def remove_template(self,name):
        with self.db:
            self.db.execute("DELETE FROM templates WHERE name=?",(name,))

    def history(self):
        return [dict(json.loads(r["details"]),job=r["job"],key=r["url_key"],scan_time=r["scan_time"])
                for r in self.db.execute("SELECT * FROM readings ORDER BY scan_time DESC,rowid DESC")]
