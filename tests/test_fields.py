"""End-to-end, network-free checks for selected columns and 1.2.1 snapshots."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from bs4 import BeautifulSoup

from articles import Article, Part, Criteria
from columns import TRIO, SPECS, BRIEF, records
from engine import Config, Job
from previous_results import unavailable_fields
from publish import Entry, index_file
from reports import _chunks

SECRET="仅用于测试的虚构正文段落"
URL="https://mp.weixin.qq.com/s/DemoArticle"
STAMP="2026-05-07 12:00"


def article(i,read,credit="",title="同名文章"):
    return Article(title,"模拟报刊",URL+str(i),STAMP,[Part("text",SECRET),Part("text",credit)],
                   read=read,source="电脑微信",read_source="文章页" if read else "",
                   measured="2026-05-07 12:12",metrics={"like_num":"10万+"})


def detail(file):
    with ZipFile(file) as z:
        assert z.testzip() is None
        xml=lambda path: ET.fromstring(z.read("xl/"+path+".xml"))
        assert [s.get("name") for s in xml("workbook").findall(".//{*}sheet")]==["统计汇总","文章明细"]
        names=["".join(e.itertext()) for e in xml("sharedStrings").findall("{*}si")]
        sheet=xml("worksheets/sheet2")
        assert not sheet.findall(".//{*}f")
        def value(cell):
            v=cell.findtext("{*}v")
            return names[int(v)] if cell.get("t")=="s" else v
        return [[value(cell) for cell in line.findall("{*}c")] for line in sheet.findall(".//{*}row")]


def payload(root):
    page=BeautifulSoup((root/"内容分析.html").read_text(encoding="utf-8"),"html.parser")
    return json.loads(page.select_one("#fieldData").string)


class FieldTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.cfg=Config("account",self.folder,active=True,formats=(),images=False,fields=TRIO)

    def collect(self,items,**opts):
        def fake(cfg,cancel):
            yield dict(type="plan",account="模拟报刊",total=len(items),boundary="测试")
            for item in items:
                yield dict(type="article",article=item)
            yield dict(type="done",complete=True,boundary="测试")
        with patch("engine.windows_events",fake),patch("engine.get",side_effect=AssertionError()), \
                patch("recovery.record") as journal:
            job=Job(replace(self.cfg,**opts))
            out=job.run()
            if job.config.fields:
                journal.assert_not_called()
            elif job.config.formats:
                journal.assert_called()
        self.assertTrue(out["ok"],out)
        return job,out,Path(out["root"])

    def test_trio_is_positive_allowlist_and_retains_unknown_and_zero(self):
        items=[article(1,"10万+","本期编辑：夏月"),article(2,"","记者：江岸"),
               article(3,"0","责任编辑：小海"),article(4,"1.3万","编辑：小树","=1+1")]
        job,out,root=self.collect(items+[items[0]])
        self.assertEqual((out["total"],out["exported"],out["saved"],out["unknown"],out["repeats"]),(4,4,0,1,1))
        self.assertFalse(any(r.body or r.files for r in job.rows))
        self.assertEqual({p.name for p in root.iterdir()},{"统计报告.xlsx","内容分析.html"})
        parsed=payload(root)
        wanted=[["标题","编辑","阅读量"],["同名文章","夏月","10万+"],["同名文章","未知","未知"],
                ["同名文章","小海（责任编辑）","0"],["=1+1","小树","1.3万"]]
        self.assertEqual(detail(out["report"]),wanted)
        self.assertEqual([list(r.values()) for r in parsed["rows"]],wanted[1:])
        with ZipFile(out["report"]) as z:
            raw=b"".join(z.read(name) for name in z.namelist())+(root/"内容分析.html").read_bytes()
        for text in (SECRET,"记者：江岸","模拟报刊","DemoArticle","2026-05-07 12:12"):
            self.assertNotIn(text.encode(),raw)

    def test_single_column_and_every_supported_field(self):
        src=article(1,"42","编辑：小青")
        for key in SPECS:
            with self.subTest(key=key):
                job,out,root=self.collect([src],fields=(key,))
                data=payload(root)["rows"][0]
                self.assertEqual(list(data),[key])
                self.assertEqual(detail(out["report"]),[[SPECS[key][1]],[data[key]]])
                self.assertEqual(bool(job.rows[0].body),key=="body")
        self.assertEqual(records([Entry("测试",read="0",metrics={"like_num":"109"})],("read","like_num")),
                         [{"read":"0","like_num":"109"}])

    def test_selected_body_and_long_unicode_text(self):
        story=article(2,"234","本期编辑：阿青")
        story.parts.insert(0,Part("text","甲🙂乙"*19500))
        _,out,root=self.collect([story],fields=("editor","body"))
        table=detail(out["report"])
        self.assertTrue(table[0][2].startswith("正文（续"))
        self.assertEqual("".join(table[1][1:]),story.body)
        self.assertEqual(payload(root)["rows"][0]["body"],story.body)
        self.assertTrue(all(len(s.encode("utf-16-le"))<=65000 for s in _chunks(story.body)))
        self.assertFalse((root/"文章").exists())

    def test_list_only_does_not_collect_articles(self):
        def fake(cfg,cancel):
            self.assertTrue(cfg.list_only)
            yield dict(type="plan",account="示例",total=2,boundary="列表")
            yield dict(type="listing",account="示例",measured=STAMP,items=[
                dict(token=str(i),title="同名标题",stamp=STAMP,read=v,like="121") for i,v in enumerate(("10万+",""))])
            yield dict(type="done",complete=True,boundary="列表")
        with patch("engine.windows_events",fake),patch("engine.export_story",side_effect=AssertionError()):
            out=Job(replace(self.cfg,fields=BRIEF,list_only=True)).run()
        self.assertTrue(out["ok"],out)
        self.assertEqual((out["total"],out["high"],out["unknown"]),(2,1,1))
        self.assertEqual([x["read"] for x in payload(Path(out["root"]))["rows"]],["10万+","未知"])

    def test_invalid_settings(self):
        for kw in (dict(list_only=True),dict(fields=("invalid",)),dict(fields=("editor","editor")),
                   dict(formats=("html",)),dict(excel=False),dict(resume=True)):
            with self.assertRaises(ValueError):
                replace(self.cfg,**kw).validate()

    def test_signed_filter_without_saving_body(self):
        _,out,root=self.collect([article(1,"105","编辑：青松"),article(2,"34","记者：小蓝")],
                                criteria=Criteria(keywords="青松",signature_only=True))
        self.assertEqual(out["total"],1)
        self.assertEqual(payload(root)["rows"][0]["editor"],"青松")

    def test_complete_reader_includes_reading_and_table(self):
        _,out,root=self.collect([article(1,"2.9万","编辑：小熙")],formats=("txt",),fields=())
        page=BeautifulSoup((root/"内容分析.html").read_text(encoding="utf-8"),"html.parser")
        data=json.loads(page.select_one("#corpus").string)
        self.assertEqual(data["rows"][0]["read"],"2.9万")
        self.assertIsNotNone(page.select_one("#viewTable"))
        self.assertIn("阅读量\t2.9万",(root/"合并正文.txt").read_text(encoding="utf-8"))
        self.assertIn("编辑 小熙",(root/"文章目录.html").read_text(encoding="utf-8"))
        self.assertIn("阅读量",detail(out["report"])[0][:5])
        self.assertFalse(unavailable_fields(root/"内容分析.html"))

    def old_files(self):
        old=self.folder/"旧结果"
        old.mkdir()
        rows=[dict(title="同名文章",url=URL+str(i),published=STAMP,account="样例",
                   body=SECRET,bylines={"editor":v}) for i,v in enumerate(("编辑甲","编辑乙","编辑丙"))]
        (old/"内容分析.html").write_text('<script id="corpus" type="application/json">'+
            json.dumps({"rows":rows,"warning":""},ensure_ascii=False)+'</script>',encoding="utf-8")
        index_file(old,"旧版","",[Entry("同名文章",url=URL+"1",read="1.3万"),
            Entry("同名文章",url=URL+"0",read="133"),Entry("另一个标题",url=URL+"2",read="10万+")],[],None)
        return old

    def test_old_export_pairs_by_link_and_title_not_order(self):
        old=self.old_files()
        snaps={p:sha256(p.read_bytes()).digest() for p in old.iterdir()}
        cfg=replace(self.cfg,mode="local",paths=(old,),active=False)
        with patch("engine.windows_events",side_effect=AssertionError()),patch("sources.public_page",side_effect=AssertionError()):
            out=Job(cfg).run()
            one=Job(replace(cfg,criteria=Criteria(keywords="编辑乙",signature_only=True))).run()
        self.assertTrue(out["ok"],out)
        self.assertEqual([r[2] for r in detail(out["report"])[1:]],["133","1.3万","未知"])
        self.assertEqual(detail(one["report"])[1:], [["同名文章","编辑乙","1.3万"]])
        self.assertEqual(snaps,{p:sha256(p.read_bytes()).digest() for p in old.iterdir()})
        self.assertIn("like_num",unavailable_fields(old/"内容分析.html"))

    def test_conflicting_catalog_counts_left_unknown(self):
        old=self.old_files()
        index_file(old,"旧版","",[Entry("同名文章",url=URL+"0",read="50"),Entry("同名文章",url=URL+"0",read="60")],[],None)
        out=Job(replace(self.cfg,mode="local",active=False,paths=(old/"内容分析.html",))).run()
        self.assertEqual(out["unknown"],3)

    def test_no_execution_of_saved_html(self):
        old=self.old_files()
        (old/"内容分析.html").write_text('<html><script>window.x=1</script></html>',encoding="utf8")
        out=Job(replace(self.cfg,mode="local",active=False,paths=(old,))).run()
        self.assertFalse(out["ok"])
        self.assertIn("常规下载",out["fatal"])

    def test_unfinished_queue_keeps_unknowns_separate(self):
        def fake(cfg,cancel):
            yield dict(type="plan",account="模拟报刊",total=2,boundary="测试")
            yield dict(type="queue",account="模拟报刊",measured=STAMP,items=[
                dict(title="同名文章",token=str(i),stamp=STAMP,read=v) for i,v in enumerate(("120",""))])
            yield dict(type="progress",account="模拟报刊",position=1,title="同名文章")
            yield dict(type="article",article=article(1,"120","编辑：江南"))
            from sources import Stopped
            raise Stopped()
        with patch("engine.windows_events",fake):
            out=Job(self.cfg).run()
        self.assertFalse(out["ok"])
        self.assertEqual((out["exported"],out["pending"],out["list_supplement"],out["saved"]),(2,1,1,0))
        self.assertEqual(detail(out["report"])[-1],["同名文章","未知","未知"])
        self.assertNotIn(SECRET,(Path(out["root"])/"未完成事项.txt").read_text(encoding="utf8"))
