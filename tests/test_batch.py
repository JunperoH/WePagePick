"""Offline contract for the frozen queue. All sources and documents are synthetic."""
import os
import sys
import tempfile
import subprocess
from dataclasses import replace
from datetime import date
from pathlib import Path
from shutil import copytree
from unittest import TestCase
from unittest.mock import patch

from articles import Article, Part, ArticleError, Criteria
from batch import run_job
from columns import TRIO
from engine import Config
from public_web import Verification
from sources import Stopped
from taskstore import Store, database

SEED="https://mp.weixin.qq.com/s/SimulatedSeed"
ACCOUNT="示例周刊"
def post(i,read=None,title=None,day="2026-12-20",url=None):
    return Article(title or "离线样本"+str(i),ACCOUNT,url or "https://mp.weixin.qq.com/s/Testing"+str(i),
        day+" 08:00",[Part("text","专用测试段落，用于验证数据能否原样保留。"),Part("text","编辑：示例甲")],
        read=str(i+1) if read is None else read,measured="2026-12-21 21:00")

def card(i,title=None):
    return dict(title=title or post(i).title,token=str(i),stamp="2026-12-20",read=str(i+1),like="")

def source(calls,*,failure=1,pause=3,crash=None,trouble=None,account=ACCOUNT,
           count=6,duplicate=False,article=post,missing=None):
    def fake(cfg,cancel,targets=None,publisher=""):
        ids=list(range(count)) if targets is None else [int(x) for x in targets]
        ids=[x for x in ids if x!=missing]
        cards=[card(i,post(1).title if duplicate and i==2 else None) for i in ids]
        yield dict(type="plan",account=account,total=len(ids),boundary="已核对",complete=missing is None)
        if ids: yield dict(type="queue",account=account,items=cards,measured="2026-12-21 21:00")
        for n,i in enumerate(ids):
            yield dict(type="progress",position=n+1,account=account,title=cards[n]["title"])
            calls.append(i)
            if i==crash:
                # Only within the subprocess that owns the isolated test run.
                if __name__!="__main__" or sys.argv[1]!="--abrupt-child": raise AssertionError()
                os._exit(73)
            if i==failure:
                if trouble: raise trouble
                yield dict(type="issue",title=cards[n]["title"],account=account,stamp="2026-12-20",text="模拟读取失败")
            elif i==pause:
                raise Stopped()
            else: yield dict(type="article",article=article(i))
        yield dict(type="done",boundary="已核对",complete=missing is None)
    return fake

def base_cfg(folder,fields=()):
    return Config("account",folder,links=(SEED,),criteria=Criteria(date(2026,12,16),date(2026,12,22)),
                  formats=() if fields else ("txt","md"),images=False,fields=fields)

class DurableTests(TestCase):
    def setUp(self):
        ctx=tempfile.TemporaryDirectory()
        self.addCleanup(ctx.cleanup)
        self.base=Path(ctx.name)/"原目录"
        self.calls=[]
    def run_fake(self,cfg,**kw):
        self.calls.clear()
        with patch("batch.windows_events",source(self.calls,**kw)):
            return run_job(cfg)
    def previous(self,action="continue"):
        with Store(self.base) as store: return store.config(store.jobs()[0]["id"],action)
    def latest(self):
        with Store(self.base) as store: return store.jobs()[0]
    def finish(self,action="continue",**kw):
        return self.run_fake(self.previous(action),failure=None,pause=None,**kw)

    def test_fail_only_and_pending_files(self):
        a=self.run_fake(base_cfg(self.base))
        self.assertEqual((a["task_status"],a["failed"],a["pending"]),("paused",1,3))
        folder=Path(a["root"])
        saved={f:(f.read_bytes(),f.stat().st_mtime_ns) for f in (folder/"文章").iterdir()}
        self.assertEqual(len(saved),4)
        b=self.finish("retry")
        self.assertEqual(self.calls,[1])
        self.assertEqual((b["pending"],b["failed"],b["prior_success"]),(3,0,2))
        with self.assertRaisesRegex(ValueError,"没有已失败"):
            self.finish("retry")
        c=self.finish()
        self.assertEqual(self.calls,[3,4,5])
        self.assertEqual(c["root"],a["root"])
        self.assertTrue(c["ok"],c)
        self.assertEqual(c["saved"],6)
        self.assertEqual(len(list((folder/"文章").iterdir())),12)
        for f,original in saved.items():
            self.assertEqual((f.read_bytes(),f.stat().st_mtime_ns),original)
        with Store(self.base) as s: self.assertEqual(len(s.history()),6)
        with self.assertRaises(ValueError): self.finish()

    def test_fields_migration_preserves_frozen_dates_and_excludes_body(self):
        a=self.run_fake(base_cfg(self.base,TRIO))
        new=self.base.parent/"迁移后"
        copytree(self.base,new)
        self.base=new
        cfg=self.previous("retry")
        self.assertEqual(cfg.criteria.start,date(2026,12,16))
        self.assertEqual(cfg.fields,TRIO)
        b=self.finish("retry")
        self.assertEqual(self.calls,[1])
        c=self.finish()
        self.assertEqual(self.calls,[3,4,5])
        self.assertTrue(c["ok"],c)
        self.assertEqual(c["exported"],6)
        self.assertEqual(c["task_id"],a["task_id"])
        output=Path(c["root"])
        self.assertEqual(output.parent,new)
        self.assertFalse((output/"文章").exists())
        self.assertNotIn("专用测试段落".encode(),database(new).read_bytes())
        self.assertNotIn("专用测试段落",(output/"内容分析.html").read_text("utf-8"))
        with Store(self.base) as s:
            self.assertEqual([r["attempts"] for r in s.items(a["task_id"])],[1,2,1,2,1,1])

    def test_abrupt_process_exit(self):
        child=subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--abrupt-child",str(self.base)],
                             capture_output=True,timeout=40)
        self.assertEqual(child.returncode,73,child.stderr)
        j=self.latest()
        self.assertEqual((j["status"],j["good"],j["failed"],j["pending"]),("running",2,1,3))
        self.assertEqual(self.finish("retry")["failed"],0)
        self.assertEqual(self.calls,[1])
        c=self.finish()
        self.assertTrue(c["ok"],c)
        self.assertEqual(self.calls,[3,4,5])
        self.assertEqual((c["total"],c["saved"]),(6,6))

    def test_verification_aborts_queue_and_preserves_pending(self):
        a=self.run_fake(base_cfg(self.base),trouble=Verification("公开页面出现验证"))
        self.assertTrue(a["queue_stop"])
        self.assertEqual((a["failed"],a["pending"]),(0,5))
        with self.assertRaises(ValueError): self.finish("retry")
        self.assertTrue(self.finish()["ok"])
        self.assertEqual(self.calls,[1,2,3,4,5])

    def test_wrong_publisher_and_missing_candidates(self):
        self.run_fake(base_cfg(self.base))
        result=self.finish("retry",account="其他周刊")
        self.assertTrue(result["fatal"])
        self.assertEqual(self.calls,[])
        self.assertEqual(self.latest()["failed"],1)
        result=self.finish("retry",missing=1)
        self.assertEqual(result["failed"],1)
        self.assertFalse(result["ok"])
        self.assertEqual(self.calls,[])
        self.assertTrue(self.finish()["ok"])

    def test_similar_titles_never_selected_by_ordinal(self):
        self.run_fake(base_cfg(self.base),duplicate=True,pause=2)
        b=self.finish("retry")
        self.assertEqual(self.calls,[])
        self.assertEqual(b["failed"],1)
        self.assertIn("重名","".join(b["warnings"]))

    def test_unknown_read_is_success(self):
        first=self.run_fake(base_cfg(self.base,TRIO),count=3,failure=None,article=lambda i:post(i,read=""))
        self.assertTrue(first["ok"],first)
        self.assertEqual(first["unknown"],3)
        self.assertEqual(first["high"],0)
        self.assertEqual(self.latest()["failed"],0)

    def test_templates_and_queue_fifo(self):
        cfg=base_cfg(self.base,TRIO)
        with Store(self.base) as s:
            a=s.create(cfg,queued=True)
            b=s.create(replace(cfg,links=(SEED+"B",)),queued=True)
            c=s.create(replace(cfg,links=(SEED+"C",)),queued=True)
            with self.assertRaisesRegex(ValueError,"当前页"):
                s.create(replace(cfg,active=True,links=()),queued=True)
            s.remove_queued(b)
            s.save_template("编辑周报",TRIO)
            s.save_template("阅读量",("title","read"))
        with Store(self.base) as s:
            self.assertEqual(s.queue(),[a,c])
            self.assertEqual(s.templates()["编辑周报"],TRIO)
            s.remove_template("编辑周报")
            self.assertEqual(len(s.templates()),1)
            chosen=s.config(a,"queue")
        self.assertTrue(self.run_fake(chosen,failure=None,pause=None)["ok"])
        with Store(self.base) as s: self.assertEqual(s.queue(),[c])

    def test_only_retry_does_not_include_a_later_missing_file(self):
        a=self.run_fake(base_cfg(self.base))
        changed=next((Path(a["root"])/"文章").glob("*0.txt"))
        changed.write_text("此文件已被用户另存",encoding="utf-8")
        b=self.finish("retry")
        self.assertEqual(self.calls,[1])
        self.assertEqual(b["failed"],1)
        c=self.finish()
        self.assertTrue(c["ok"],c)
        self.assertEqual(self.calls,[0,3,4,5])
        self.assertEqual(changed.read_text("utf-8"),"此文件已被用户另存")

    def test_duplicate_success_url_across_attempts(self):
        a=self.run_fake(base_cfg(self.base))
        b=self.finish("retry",article=lambda i:post(i,url=post(0).url))
        self.assertEqual(self.calls,[1])
        self.assertEqual(b["repeats"],1)
        self.assertEqual(self.latest()["skipped"],1)
        c=self.finish()
        self.assertEqual(c["total"],5)
        self.assertTrue(c["ok"],c)
        self.assertEqual(self.calls,[3,4,5])

    def test_retry_twice_and_verification_during_retry(self):
        self.run_fake(base_cfg(self.base))
        blocked=self.run_fake(self.previous("retry"),trouble=Verification("需要人工验证"))
        self.assertEqual(self.calls,[1])
        self.assertEqual(blocked["pending"],3)
        self.assertEqual(blocked["failed"],1)
        again=self.run_fake(self.previous("retry"))
        self.assertEqual((again["failed"],again["pending"]),(1,3))
        self.assertEqual(self.calls,[1])
        self.finish("retry")
        self.assertEqual(self.calls,[1])

    def test_excel_busy_can_reexport_without_source(self):
        with patch("reports.export_fields",side_effect=PermissionError("Excel 文件被占用")):
            a=self.run_fake(base_cfg(self.base,TRIO),pause=None,failure=None)
        self.assertEqual(a["task_status"],"export")
        self.assertEqual(self.latest()["good"],6)
        b=self.finish()
        self.assertEqual(self.calls,[])
        self.assertEqual((b["exported"],b["attempted"]),(6,0))
        self.assertTrue(Path(b["report"]).is_file())
        self.assertTrue(b["ok"],b)

    def test_restore_current_page_as_an_option_only_in_confirmed_account(self):
        self.run_fake(base_cfg(self.base))
        cfg=replace(self.previous("retry"),reopen_current=True)
        seen=[]
        def current(c,cancel,**kw):
            seen.append((c.expected_account,c.active,c.links,kw["targets"]))
            yield from source([],failure=None,pause=None)(c,cancel,**kw)
        with patch("batch.windows_events",current):
            run_job(cfg)
        self.assertEqual(seen,[(ACCOUNT,True,(),("1",))])
        self.assertEqual(self.previous().links,(SEED,))

    def test_partial_queue_before_card_list_is_not_a_finished_scan(self):
        def broken(cfg,cancel):
            yield dict(type="plan",account=ACCOUNT,total=8,complete=True,boundary="测试")
            yield dict(type="queue",account=ACCOUNT,items=[card(0),card(1)],measured="2026-12-21 09:00")
            raise Stopped()
        with patch("batch.windows_events",broken):
            a=run_job(base_cfg(self.base))
        self.assertFalse(a["ok"])
        self.assertFalse(self.latest()["sealed"])
        self.assertEqual(self.latest()["number"],0)
        self.assertTrue(self.finish()["ok"])
        self.assertEqual(self.calls,list(range(6)))

    def test_incomplete_range_does_not_silently_become_complete(self):
        self.run_fake(base_cfg(self.base),missing=5)
        result=self.finish()
        self.assertFalse(result["complete"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["task_status"],"review")
        self.assertFalse(result.get("can_continue"))

    def test_zero_selection_does_not_open_articles(self):
        a=self.run_fake(base_cfg(self.base),count=0)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.latest()["good"],0)
        self.assertTrue(a["ok"],a)
        with self.assertRaises(ValueError): self.finish("retry")

    def test_just_the_list(self):
        def source_list(config,cancel):
            yield dict(type="plan",account=ACCOUNT,total=2,boundary="仅列表",complete=True)
            yield dict(type="listing",account=ACCOUNT,items=[card(0),card(1)],measured="2026-12-20 10:00")
            yield dict(type="done",complete=True,boundary="仅列表")
        with patch("batch.windows_events",source_list):
            cfg=replace(base_cfg(self.base,("title","read")),list_only=True)
            a=run_job(cfg)
        self.assertTrue(a["ok"],a)
        self.assertFalse(a["can_continue"])
        with Store(self.base) as db:
            self.assertEqual(len(db.history()),2)
            self.assertTrue(all(x["key"].startswith("unlinked:") for x in db.history()))

    def test_single_format_failure_does_not_duplicate_successful_txt(self):
        import publish
        write=publish.atomic
        def locked_md(p,content):
            if p.suffix==".md": raise PermissionError("临时占用")
            write(p,content)
        with patch("publish.atomic",locked_md):
            a=self.run_fake(base_cfg(self.base),count=1)
        self.assertEqual(a["failed"],1)
        dest=Path(a["root"])/"文章"
        text=next(dest.glob("*.txt"))
        mtime=text.stat().st_mtime_ns
        b=self.finish("retry")
        self.assertTrue(b["ok"],b)
        self.assertEqual(self.calls,[0])
        self.assertEqual(len(list(dest.iterdir())),2)
        self.assertEqual(text.stat().st_mtime_ns,mtime)

    def test_archive_reader_keeps_unique_rows_and_display_values(self):
        a=self.run_fake(base_cfg(self.base),count=4,failure=None,pause=None)
        cfg=Config("local",self.base,paths=(Path(a["root"]),),fields=TRIO,formats=(),images=False)
        b=run_job(cfg)
        self.assertTrue(b["ok"],b)
        self.assertEqual(b["exported"],4)
        with Store(self.base) as db:
            rows=db.history()
            self.assertEqual(len(rows),8)
            self.assertEqual(len(set(r["key"] for r in rows)),4)
            self.assertEqual({r["read"] for r in rows},{"1","2","3","4"})

    def test_custom_body_requires_body_and_retains_it_for_reexport(self):
        cfg=base_cfg(self.base,("title","body"))
        a=self.run_fake(cfg,count=3,pause=2)
        self.assertEqual(a["failed"],1)
        b=self.finish()
        self.assertTrue(b["ok"],b)
        self.assertEqual((b["texts"],b["exported"]),(3,3))
        self.assertIn("专用测试段落".encode(),database(self.base).read_bytes())
        with Store(self.base) as db:
            self.assertTrue(all(not x["can_read"] and not x["can_editor"] for x in db.history()))
            self.assertTrue(all("read" not in x["card"] for x in db.items(a["task_id"])))

    def test_web_failure_retries_only_source_url(self):
        links=tuple(post(i).url for i in range(4))
        cfg=replace(base_cfg(self.base,TRIO),mode="web",links=links)
        calls=[]
        def load(url):
            calls.append(url)
            i=links.index(url)
            if i==1 and calls.count(url)==1: raise ArticleError("临时读取失败")
            if i==2 and calls.count(url)==1: raise Stopped()
            return post(i)
        with patch("sources.public_page",load),patch("threading.Event.wait",return_value=False):
            a=run_job(cfg)
            self.assertEqual((a["failed"],a["pending"]),(1,2))
            b=run_job(self.previous("retry"))
            self.assertEqual(calls,[*links[:3],links[1]])
            self.assertEqual((b["failed"],b["pending"]),(0,2))
            c=run_job(self.previous())
            self.assertTrue(c["ok"],c)
            self.assertEqual(calls,[*links[:3],links[1],*links[2:]])

    def test_repair_local_page_and_continue(self):
        from publish import html_article
        sources=self.base.parent/"输入"
        sources.mkdir()
        files=[sources/(str(i)+".html") for i in range(3)]
        for n,p in enumerate(files):
            p.write_bytes(html_article(post(n),{},"") if n!=1 else b"<html>broken</html>")
        cfg=replace(base_cfg(self.base,TRIO),mode="local",links=(),paths=(sources,))
        a=run_job(cfg)
        self.assertEqual((a["failed"],a["pending"]),(1,0),a)
        files[1].write_bytes(html_article(post(1),{},""))
        (sources/"new.html").write_bytes(html_article(post(4),{},""))
        import sources as origin
        with patch("sources.saved_page",wraps=origin.saved_page) as saved:
            b=run_job(self.previous("retry"))
            self.assertTrue(b["ok"],b)
            self.assertEqual(b["exported"],3)
            self.assertEqual([c.args[0] for c in saved.call_args_list],[files[1]])

if __name__=="__main__" and sys.argv[1:2]==["--abrupt-child"]:
    with patch("batch.windows_events",source([],crash=3)):
        run_job(base_cfg(Path(sys.argv[2])))
