"""Source adapters for the Windows reader and public links. No persistent private state."""
from __future__ import annotations
from pathlib import Path
import queue
import threading
import json
import os
import re
import sys
import subprocess
import time
from urllib.parse import urlsplit

from articles import (Article, ArticleError, Part, read_value, published_at, tidy, normalize_url, identity, folded, account_id,
                      archive_files, saved_page, image_url, METRICS)
from public_web import Verification, public_page, album_links


class Stopped(Exception):
    pass


def reader_executable():
    folder = Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parents[1]/".build-env"))
    return folder/"WechatReader.exe"


def unpack(data):
    url=normalize_url(data.get("url",""))
    if not url or not tidy(data.get("title")):
        raise ArticleError("文章地址或标题无效，已停止以免混入错误页面。")
    parts=[]
    missing = int(data.get("missing",0))
    for item in data["parts"]:
        if item["kind"]=="image":
            src=image_url(item["value"])
            if src:
                parts.append(Part("image",src))
            else:
                missing += 1
        elif item["kind"]=="text" and tidy(item["value"]):
            parts.append(Part("text",tidy(item["value"])))
    metrics={key:read_value(v) for key,v in data.get("metrics",{}).items() if key in METRICS and read_value(v)}
    notes=[]
    if data.get("gallery"):
        notes.append("图片动态，仅保留微信提供的可见内容")
    if data.get("listDate"):
        notes.append("日期取自公众号列表")
    if data.get("bodyNote"):
        notes.append(tidy(data["bodyNote"]))
    byline="\n".join(tidy(p) for p in str(data.get("bylineRaw") or "").splitlines() if tidy(p))
    if folded(byline)==folded(data.get("account")):
        byline=""
    return Article(tidy(data["title"]),tidy(data["account"]),url,published_at(data.get("published","")),parts,
                   read_value(data.get("read","")),metrics,"电脑微信",data.get("measured",""),
                   read_source=data.get("readSource",""),missing_images=missing,notes=notes,byline_raw=byline)


def share_foreground(pid):
    """Only delegate a hand-off our own foreground app can already make."""
    if os.name!="nt" or type(pid) is not int or not 0<pid<2**31:
        return False
    import ctypes
    from ctypes import wintypes
    ui=ctypes.WinDLL("user32")
    ui.GetForegroundWindow.restype=wintypes.HWND
    ui.GetWindowThreadProcessId.argtypes=(wintypes.HWND,ctypes.POINTER(wintypes.DWORD))
    owner=wintypes.DWORD()
    ui.GetWindowThreadProcessId(ui.GetForegroundWindow(),ctypes.byref(owner))
    return bool(owner.value==os.getpid() and ui.AllowSetForegroundWindow(pid))


def windows_events(config, cancel, retained=None, *, targets=None, publisher=""):
    exe=reader_executable()
    if not exe.is_file():
        raise ArticleError("微信读取组件缺失。请从完整的拾页程序启动。")
    if cancel.is_set():
        raise Stopped()
    request=dict(client=os.getpid(),selectedWindow=config.selected_window if config.active else 0,
                 url=config.links[0] if config.links else "", whole=config.mode=="account",
                 expectedAccount=config.expected_account, listOnly=config.list_only,
                 start=str(config.criteria.start or ""),end=str(config.criteria.end or ""),
                 background=config.background,images=config.images and bool(config.formats))
    if retained:
        request["retained"]=["\n".join(k) for k in retained]
    if targets is not None:
        if not config.expected_account or config.mode!="account" or config.list_only or retained:
            raise ArticleError("无法确认原任务的公众号或待处理范围。")
        request.update(targets=list(targets),expectedPublisher=publisher)
    if config.criteria.title_only:
        request["titleWords"]=[folded(s) for s in re.split(r"[,，;；\n]+",config.criteria.keywords) if tidy(s)]
        request["allWords"]=config.criteria.require_all
    try:
        child=subprocess.Popen([str(exe)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
    except OSError as exc:
        raise ArticleError("无法启动电脑微信读取组件。请检查 Windows 权限或安全软件的提示。") from exc
    guard_pid=0
    pipe = queue.Queue(maxsize=8)
    ended = threading.Event()
    def read_output():
        try:
            for line in child.stdout:
                while not ended.is_set():
                    try:
                        pipe.put(line,timeout=0.35)
                        break
                    except queue.Full:
                        pass
                if ended.is_set():
                    return
        finally:
            ended.set()
    thread=threading.Thread(target=read_output,daemon=True)
    try:
        child.stdin.write((json.dumps(request,ensure_ascii=False)+"\n").encode("utf-8"))
        child.stdin.flush()
        thread.start()
        while True:
            before=time.monotonic()
            while True:
                if cancel.is_set():
                    raise Stopped()
                try:
                    raw=pipe.get(timeout=0.25)
                    break
                except queue.Empty:
                    if ended.is_set() and pipe.empty():
                        raise ArticleError("微信读取进程已退出，未收到完成标志。")
                    if time.monotonic()-before>160:
                        raise ArticleError("长时间没有收到微信页面响应，已停止本次读取。")
            try:
                data=json.loads(raw)
            except (ValueError,UnicodeError) as exc:
                raise ArticleError("微信窗口返回了无法识别的数据。") from exc
            event=data["type"]
            if event=="readerReady" and config.mode=="account" and config.background:
                guard_pid=data["helper"]
                share_foreground(guard_pid)
                continue
            if event=="progress" and guard_pid:
                share_foreground(guard_pid)
            if event=="error":
                if data.get("limit"):
                    raise Verification(data["text"])
                raise ArticleError(data["text"])
            if event=="article":
                yield {"type":"article","article":unpack(data)}
            else:
                yield data
            if event=="done":
                return
    finally:
        ended.set()
        if child.poll() is None:
            if not child.stdin.closed:
                try:
                    if cancel.is_set():
                        child.stdin.write(b"stop\n")
                    child.stdin.close()
                except OSError:
                    pass
            try:
                child.wait(timeout=3.5)
            except subprocess.TimeoutExpired:
                # Our separate placement helper sees this process's pipe close and
                # restores the reader even when a UI Automation provider is hung.
                child.terminate()
                child.wait(timeout=5)
        if thread.is_alive():
            thread.join(.7)
        child.stdout.close()
        if not child.stdin.closed:
            child.stdin.close()


def related_events(config,cancel):
    """Follow only published links, never a private history feed or hidden endpoint."""
    seed=normalize_url(config.links[0])
    queue=[seed]
    scheduled={identity(seed)}
    visited=set()
    first_name=""
    publisher=account_id(seed)
    max_pages=100
    examined=0
    truncated=False
    boundary="只覆盖入口文章与正文中可核对的同号公开链接，不代表公众号完整历史"
    yield dict(type="plan",account="",total=1,complete=True,boundary=boundary,inputs=[seed])
    while examined<len(queue):
        if cancel.is_set() or (examined and cancel.wait(2.0)):
            raise Stopped()
        url=queue[examined]
        examined+=1
        yield dict(type="progress",position=examined,total=len(queue),title="读取公开链接并核对公众号")
        if identity(url) in visited:
            yield dict(type="issue",title=url,text="重复链接，已去重")
            continue
        try:
            story=public_page(url)
        except Verification:
            raise
        except ArticleError as exc:
            yield dict(type="issue",title=url,text=str(exc))
            continue
        name=folded(story.account)
        key=account_id(story.url)
        if examined==1:
            if publisher and key and publisher!=key:
                raise ArticleError("入口文章与原文链接所属公众号不一致。")
            first_name=name
            publisher=key or publisher
        elif not name or name!=first_name or (publisher and key and key!=publisher):
            yield dict(type="skipped",title=story.title,text="非同一公众号或无法核实，未保存")
            continue
        if story.key in visited:
            yield dict(type="issue",title=story.title,text="重复链接，已去重")
            continue
        visited.update((identity(url),story.key))
        yield dict(type="article",article=story)
        if not first_name:
            boundary="入口页未显示可确认的公众号名称，未扩展其他链接"
            break
        n=len(queue)
        for ref in story.references:
            ref=normalize_url(ref)
            if not ref or identity(ref) in scheduled or identity(ref) in visited:
                continue
            if publisher and account_id(ref) and account_id(ref)!=publisher:
                continue
            if len(queue)>=max_pages:
                truncated=True
                break
            queue.append(ref)
            scheduled.add(identity(ref))
        if len(queue)>n:
            yield dict(type="growth",total=len(queue),text=f"从文章中发现 {len(queue)-n} 个待核对的公开链接",inputs=list(queue[n:]))
    if truncated:
        boundary+="。已达到本次 100 条上限"
    yield dict(type="done",complete=not truncated and bool(first_name),boundary=boundary)


def web_events(config, cancel):
    if config.related:
        yield from related_events(config,cancel)
        return
    links={}
    album=False
    for url in config.links:
        if cancel.is_set():
            raise Stopped()
        if urlsplit(url).path=="/mp/appmsgalbum":
            album=True
            yield {"type":"status","text":"正在读取公开合集页面中的文章链接"}
            for link in album_links(url):
                links[identity(link)]=link
        else:
            links[identity(url)]=url
    boundary="只覆盖合集页面实际列出的链接" if album else "输入的公开文章链接"
    yield {"type":"plan","account":"","total":len(links),"complete":not album,"boundary":boundary,"inputs":list(links.values())}
    for i,url in enumerate(links.values(),1):
        if cancel.is_set() or (i>1 and cancel.wait(1.35)):
            raise Stopped()
        yield {"type":"progress","position":i,"total":len(links),"title":"读取公开文章"}
        try:
            article=public_page(url)
        except Verification:
            raise
        except ArticleError as exc:
            yield {"type":"issue","title":url,"text":str(exc)}
        else:
            yield {"type":"article","article":article}
    yield {"type":"done","complete":not album,"boundary":boundary}


def local_events(config,cancel):
    from bylines import extract,has_body
    if config.fields:
        from previous_results import reader_path, events
        reader=reader_path(config.paths)
        if reader:
            yield from events(reader,cancel)
            return
    paths=archive_files(list(config.paths))
    if not paths:
        raise ArticleError("该位置没有找到微信网页。支持 HTML、HTM、MHTML 或 MHT。")
    boundary="本次选中的本地网页，未访问微信"
    yield {"type":"plan","account":"","total":len(paths),"boundary":boundary,"complete":True,
           "inputs":[str(p.absolute()) for p in paths]}
    incomplete=[]
    for i,path in enumerate(paths,1):
        if cancel.is_set():
            raise Stopped()
        yield {"type":"progress","position":i,"total":len(paths),"title":path.name}
        try:
            article=saved_page(path)
        except (ArticleError,OSError,ValueError,RecursionError) as exc:
            yield {"type":"issue","title":path.name,"locator":str(path.absolute()),"text":str(exc) if isinstance(exc,ArticleError) else "网页存档读取失败"}
            continue
        if article.read:
            article.read_source="存档时显示值"
        if ("txt" in config.formats or "body" in config.fields) and not has_body(article.body,extract(article)):
            # Do not let an empty archive reserve its URL ahead of a good
            # copy. Reload deferred files on demand to bound image memory.
            incomplete.append((path,article.key))
            continue
        yield {"type":"article","article":article,"locator":str(path.absolute())}
    for path,key in incomplete:
        if cancel.is_set():
            raise Stopped()
        try:
            article=saved_page(path)
            if article.key!=key:
                raise ArticleError("存档文件已变动")
            if article.read:
                article.read_source="存档时显示值"
        except (ArticleError,OSError,ValueError,RecursionError):
            yield {"type":"issue","title":path.name,"locator":str(path.absolute()),"text":"复核时网页存档发生变化，已跳过"}
            continue
        yield {"type":"article","article":article,"locator":str(path.absolute())}
    yield {"type":"done","complete":True,"boundary":boundary}
