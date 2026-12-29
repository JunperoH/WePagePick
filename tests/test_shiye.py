"""Offline regression tests. All fixture stories are synthetic and never go into user reports."""
from datetime import date
import base64
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
from unittest.mock import patch
import threading
from zipfile import ZipFile
from PIL import Image
from xml.etree import ElementTree as ET

from articles import (normalize_url,split_urls,identity,image_url,period,threshold,read_value,parse_page,
                      ArticleError,Criteria,Article,Part,archive_files,published_at)
from sources import unpack
from engine import Config,Job
from public_web import Verification
import recovery
from dataclasses import replace
from publish import Entry, safe_name, index_file
from reports import numbers,export_report

SEED="https://mp.weixin.qq.com/s/ExampleTest"
LONG="https://mp.weixin.qq.com/s?__biz=QUJDRA%3D%3D&mid=12&idx=1&sn=abcd"
SAMPLE="""<html><head><meta property="og:url" content="{}"></head><body>
<h1 id="activity-name">城市与旅行</h1><b id="js_name">虚构的测试号</b>
<div id="publish_time">2026年5月7日 12:01</div><div id="js_content">
<p>海边的<strong>故事</strong></p><script>不应出现在输出中</script>
<p>第二行 &lt;x&gt;</p></div>
<button>点赞 10万+</button><div id="js_read_area3">阅读 75</div></body></html>""".format(SEED)


class PublicArticleTests(TestCase):
    def test_sanitizes(self):
        self.assertEqual(normalize_url(SEED+"?private=example#rd"),SEED)
        self.assertEqual(normalize_url(LONG+"&unneeded=123"),LONG)
        self.assertEqual(identity(LONG),identity(LONG.split("&sn=")[0]))
        self.assertNotEqual(identity(LONG),identity(LONG.replace("idx=1","idx=2")))
        self.assertEqual(len(split_urls(SEED+"?a=3\n"+SEED+"。")),1)
    def test_rejects(self):
        for url in ("file:///C:/not-an-article", "https://mp.weixin.qq.com.evil.invalid/s/abc",
                    "https://user@mp.weixin.qq.com/s/abc", "http://127.0.0.1/", LONG+"&idx=2",
                    "https://mp.weixin.qq.com:9443/s/abc","https://mp.weixin.qq.com/other"):
            self.assertEqual(normalize_url(url),"")
        self.assertFalse(image_url("https://example.com/"))
        self.assertFalse(image_url("data:text/html,abcd"))
        self.assertTrue(image_url("//mmbiz.qpic.cn/sample"))
    def test_period(self):
        t=date(2026,12,27)
        self.assertEqual(period("近一周",t),(date(2026,12,21),t))
        self.assertEqual(period("近一年",t),(date(2025,12,28),t))
        self.assertEqual(period("近一个月",date(2024,3,31))[0],date(2024,3,1))
        self.assertEqual(period("今天",t),(t,t))
        self.assertEqual(period("全部时间",t),(None,None))
        self.assertRaises(ValueError,period,"指定日期",t,t,date(2026,12,1))
        self.assertEqual(published_at("2026年2月30日"),"")
    def test_counter(self):
        for label in ("阅读 10万+","10万＋","阅读量：100,000","100001"):
            self.assertEqual(threshold(label),"是")
        for label in ("99999","9.9万","0","阅读 1,250"):
            self.assertEqual(threshold(label),"否")
        for label in ("","10万","赞10万+","在看 888","500+","未知","阅读原文",None):
            self.assertEqual(threshold(label),"未知")
    def test_offline_index_filters(self):
        from bs4 import BeautifulSoup
        rows=[Entry("<script>x</script>",read="10万+"),Entry("准确值",read="100000"),
              Entry("阅读量不详"),Entry("仅有下界",read="500+"),Entry("普通",read="135"),
              Entry("不统计",count=False,read="10万+")]
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            index_file(root,"测试","一次离线测试",rows,[],None)
            soup=BeautifulSoup((root/"文章目录.html").read_bytes(),"html.parser",from_encoding="utf-8")
            self.assertEqual(soup.select_one("label[for=only-all]").get_text(),"全部　5")
            self.assertEqual(soup.select_one("label[for=only-high]").get_text(),"10万+　2")
            self.assertEqual(soup.select_one("label[for=only-unknown]").get_text(),"待确认　2")
            self.assertEqual(len(soup.select("section[data-reach=high]")),2)
            self.assertEqual(len(soup.select("section[data-reach=unknown]")),2)
            self.assertEqual(len(soup.select("section[data-reach=normal]")),1)
            self.assertFalse(soup.select("script"))
            self.assertFalse(soup.find(string="不统计"))
            self.assertEqual(soup.select_one(".entry h2").get_text(),rows[0].title)
    def test_extract(self):
        a=parse_page(SAMPLE)
        self.assertEqual(a.body,"海边的故事\n第二行 <x>")
        self.assertEqual(a.read,"75")
        self.assertEqual(a.published,"2026-05-07 12:01")
        self.assertEqual(parse_page(SAMPLE.replace("js_read_area3","missing")).read,"")
        self.assertRaises(ArticleError,parse_page,"<p>当前环境异常，请完成验证。</p>")
        self.assertRaises(ArticleError,parse_page,"<p>已被作者删除</p>")
    def test_conditions(self):
        a=parse_page(SAMPLE)
        d=date(2026,5,7)
        self.assertEqual(Criteria(d,d,"故事，城市",False,True).reason(a),"")
        self.assertEqual(Criteria(keywords="海边",title_only=True).reason(a),"关键词不符")
        self.assertEqual(Criteria(keywords="其他，海边").reason(a),"")
        a.published=""
        self.assertEqual(Criteria(d,d).reason(a),"发布日期未知")
    def test_normalization(self):
        a=unpack(dict(url=LONG,title="新闻",account="示例",published="",read="赞 200",parts=[
            {"kind":"text","value":"内容"},{"kind":"image","value":"https://example.org/avatar"}]))
        self.assertEqual((a.read,a.day,a.missing_images),("",None,1))
        self.assertEqual(safe_name("CON"),"_CON")
        self.assertNotIn("/",safe_name("../.. /中文?."))
    def test_aggregate(self):
        result=numbers([Entry("A",read="10万+"),Entry("B",read="0"),Entry("C"),Entry("D",read="10万+")])
        self.assertEqual((result["total"],result["high"],result["unknown"],result["rate"],result["completeness"]),
                         (4,2,1,.5,.75))
        self.assertIsNone(numbers([])["rate"])


class WorkflowTests(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.root=Path(self.tmp.name)
    def tearDown(self):
        self.tmp.cleanup()
    def test_offline_archives_and_dedup(self):
        source=self.root/"input"
        source.mkdir()
        for fn in ["test.html","copy.htm"]:
            (source/fn).write_text(SAMPLE,encoding="utf-8")
        cfg=Config("local",self.root/"out",Criteria(keywords="故事"),paths=(source,),formats=("html","md"))
        with patch("engine.get",side_effect=AssertionError("offline must not use network")):
            result=Job(cfg).run()
        self.assertTrue(result["ok"])
        self.assertEqual((result["scanned"],result["total"],result["saved"],result["repeats"]),(2,1,1,1))
        article=next((Path(result["root"])/"文章").glob("*.html")).read_text(encoding="utf-8")
        self.assertNotIn("<script",article)
        self.assertIn("&lt;x&gt;",article)
        self.assertTrue(Path(result["report"]).exists())
        self.assertNotEqual(result["root"],Job(cfg).run()["root"])
        (source/"test.mhtml").touch()
        self.assertEqual(len(archive_files([source])),2)
    def test_stop(self):
        flag=threading.Event()
        flag.set()
        result=Job(Config("web",self.root,links=(SEED,)),cancel=flag).run()
        self.assertEqual(result["status"],"已停止")
        self.assertFalse(result["complete"])
    def test_verification(self):
        with patch("sources.public_page",side_effect=Verification("页面要求验证")) as p:
            res=Job(Config("web",self.root,links=(SEED,LONG))).run()
        self.assertFalse(res["ok"])
        self.assertEqual(p.call_count,1)
        self.assertFalse(res["report"])
        self.assertEqual(res["saved"],0)
    def test_report_and_formula_safety(self):
        rows=[Entry("=1+2",read="3"),Entry("高阅读",read="10万+"),Entry("无数值")]
        dest=self.root/"test.xlsx"
        export_report(dest,"示例", "全部时间","所有文章",rows,"已到底",True,[],False)
        with ZipFile(dest) as z:
            book=z.read("xl/workbook.xml").decode()
            self.assertIn("统计汇总",book)
            self.assertIn("文章明细",book)
            sheet=z.read("xl/worksheets/sheet2.xml")
            ns="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            root=ET.fromstring(sheet)
            self.assertFalse(list(root.iter(ns+"f")))
            strings=[s.find(ns+"t").text for s in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(ns+"si")]
            b2=root.find(".//"+ns+"c[@r='B2']/"+ns+"v")
            self.assertEqual(strings[int(b2.text)],"高阅读")
    def test_incomplete_not_zero(self):
        def partial(cfg,cancel):
            yield {"type":"plan","total":2,"account":"测试","boundary":"未见底部","complete":False}
            yield {"type":"article","article":parse_page(SAMPLE.replace("js_read_area3","unknown_read"))}
            raise ArticleError("网络不可用")
        with patch("engine.windows_events",partial):
            r=Job(Config("account",self.root,links=(SEED,))).run()
        self.assertFalse(r["complete"])
        self.assertEqual(r["unknown"],1)
        self.assertEqual(r["saved"],1)
        self.assertTrue(Path(r["report"]).exists())
    def test_rejects_unconfigured_task(self):
        self.assertRaises(ValueError,Config("account",self.root).validate)
        self.assertRaises(ValueError,Config("web",self.root,links=(SEED,),formats=(),excel=False).validate)
        self.assertRaises(ValueError,Config("account",self.root,active=True,list_only=True).validate)
        self.assertRaises(ValueError,Config("account",self.root,active=True,list_only=True,formats=(),
                                          criteria=Criteria(keywords="例子")).validate)

    @staticmethod
    def public_list():
        articles=[dict(token=str(i),title=title,stamp="2026-05-07",read=read,like="10万+")
                  for i,(title,read) in enumerate([("同名","10万+"),("同名",""),("其他","199")])]
        return dict(type="listing",account="列表测试",measured="2026-05-08 13:00:00",
                    edge="2026-05-07",items=articles+[articles[0]])

    @staticmethod
    def batch(size=3,fail="gap"):
        def fake(cfg,cancel):
            items=[dict(token=str(i),title="新闻第"+str(i)+"篇",stamp="2026-05-07",
                        read="10万+" if i==3 else "" if i==2 else "1.7万",like="10万+") for i in range(1,size+1)]
            yield dict(type="plan",total=size,account="测试号",boundary="已核对日期",complete=True)
            for p in range(0,size,128):
                yield dict(type="queue",account="其他" if fail=="wrong" else "测试号",
                           measured="2026-05-08 13:00:00",items=items[p:p+128])
            for i,item in enumerate(items,1):
                yield dict(type="progress",position=i,account="测试号",title=item["title"])
                if i==2:
                    if fail=="limit":
                        raise Verification("请先验证")
                    if fail=="stop":
                        from sources import Stopped
                        raise Stopped()
                    yield dict(type="issue",account="测试号",text="未读到正文",title=item["title"],
                               stamp=item["stamp"],url=SEED+"3" if fail=="repeat" else "")
                    continue
                story=Article(item["title"],"测试号",SEED+str(i),item["stamp"],[Part("text","正文测试")],
                              read=item["read"],source="电脑微信")
                yield dict(type="article",article=story)
            yield dict(type="done",complete=True,boundary="已核对日期")
        return fake

    def test_focus_stop_at_first_of_68_is_not_a_partial_body_download(self):
        def interrupted(cfg,cancel):
            for event in self.batch(68)(cfg,cancel):
                yield event
                if event["type"]=="progress":
                    raise ArticleError("微信阅读窗口未收起，已暂停本次读取（保护状态 52）。")
        cfg=Config("account",self.root,active=True,formats=("txt","md"))
        with patch("engine.windows_events",interrupted):
            r=Job(cfg).run()
        self.assertEqual((r["planned"],r["scanned"],r["saved"],r["gaps"],r["pending"]),(68,1,0,1,67))
        self.assertEqual(r["status"],"未完成")
        self.assertEqual(r["list_supplement"],68)
        self.assertEqual(r["total"],68)
        self.assertIn("列表补记 68 篇",r["message"])
        self.assertFalse((Path(r["root"])/"文章").exists())
        self.assertFalse((Path(r["root"])/recovery.NAME).exists())
        self.assertNotIn("验证",r["fatal"])

    def test_batch_keeps_going_and_no_duplicate_warning(self):
        events=[]
        job=Job(Config("account",self.root,active=True),events.append)
        with patch("engine.windows_events",self.batch()):
            r=job.run()
        self.assertEqual((r["scanned"],r["total"],r["saved"],r["high"],r["unknown"],r["pending"]),(3,3,2,1,1,0))
        self.assertEqual(len([e for e in events if e["type"]=="warning"]),1)
        self.assertEqual(r["status"],"部分完成")
        self.assertEqual(len(list((Path(r["root"])/"文章").glob("*.html"))),2)
        self.assertFalse(r["ok"])
        missing=next(x for x in job.rows if x.state=="正文未取得")
        self.assertEqual((missing.high,missing.read,missing.url,missing.files),("未知","","",{}))
        self.assertEqual(missing.metrics["like_num"],"10万+")
        self.assertEqual(missing.measured,"2026-05-08 13:00:00")
        with ZipFile(r["report"]) as z:
            self.assertIn("无法按链接去重",z.read("xl/sharedStrings.xml").decode())

    def test_limit_on_second_of_394_preserves_verified_list_only(self):
        events=[]
        job=Job(Config("account",self.root,active=True),events.append)
        with patch("engine.windows_events",self.batch(394,"limit")):
            r=job.run()
        self.assertEqual((r["scanned"],r["saved"],r["gaps"],r["pending"],r["total"]),(2,1,1,392,394))
        self.assertEqual((r["known"],r["unknown"],r["high"]),(393,1,1))
        self.assertEqual(len([e for e in events if e["type"]=="warning"]),1)
        self.assertEqual(r["fatal"],"请先验证")
        self.assertEqual(sum(x.state=="未尝试正文" and not x.files and not x.url for x in job.rows),392)
        self.assertIn("新闻第2篇",(Path(r["root"])/"未完成事项.txt").read_text("utf-8-sig"))
        self.assertFalse(r["complete"])

    def test_unread_body_cannot_confirm_word_or_establish_saved_file(self):
        cfg=Config("account",self.root,active=True,criteria=Criteria(keywords="正文测试"))
        with patch("engine.windows_events",self.batch(3,"stop")):
            r=Job(cfg).run()
        self.assertEqual((r["status"],r["total"],r["saved"],r["unconfirmed"],r["filtered"]),("已停止",1,1,2,0))
        self.assertIn("新闻第3篇",(Path(r["root"])/"未完成事项.txt").read_text("utf-8-sig"))

    def test_list_record_cannot_replace_subsequent_matching_body(self):
        job=Job(Config("account",self.root,active=True))
        with patch("engine.windows_events",self.batch(3,"repeat")):
            r=job.run()
        self.assertEqual((r["total"],r["saved"],r["repeats"],r["unknown"]),(2,2,1,0))

    def test_foreign_catalog_is_rejected(self):
        with patch("engine.windows_events",self.batch(3,"wrong")):
            r=Job(Config("account",self.root,active=True)).run()
        self.assertEqual((r["scanned"],r["total"],r["saved"],r["report"]),(0,0,0,""))
        self.assertIn("列表与当前公众号任务不符",r["fatal"])

    def test_list_same_day_repeated_titles_and_unknown(self):
        def fast(cfg,cancel):
            yield dict(self.public_list(),type="draft_list")
            yield dict(type="plan",total=4,account="列表测试",boundary="越过日期",complete=True)
            yield self.public_list()
            yield dict(type="done",complete=True,boundary="越过日期")
        cfg=Config("account",self.root,active=True,formats=(),list_only=True,
                   criteria=Criteria(keywords="同名",title_only=True))
        job=Job(cfg)
        with patch("engine.windows_events",fast):
            r=job.run()
        self.assertTrue(r["ok"],r)
        self.assertEqual((r["total"],r["unknown"],r["high"],r["saved"],r["filtered"],r["repeats"]),(2,1,1,0,1,1))
        self.assertEqual([item.high for item in job.rows],["是","未知"])
        self.assertFalse(any(item.url for item in job.rows))
        with ZipFile(r["report"]) as book:
            self.assertIn("未按链接去重",book.read("xl/sharedStrings.xml").decode())

    def test_list_verification_leaves_only_read_drafts(self):
        def partial(cfg,cancel):
            yield dict(self.public_list(),type="draft_list")
            raise Verification("微信要求验证")
        cfg=Config("account",self.root,active=True,formats=(),list_only=True)
        with patch("engine.windows_events",partial):
            r=Job(cfg).run()
        self.assertFalse(r["ok"])
        self.assertFalse(r["complete"])
        self.assertEqual((r["total"],r["high"],r["unknown"]),(3,1,1))
        self.assertTrue(Path(r["report"]).is_file())
        self.assertIn("列表中途停止",r["boundary"])

    def test_list_wrong_account(self):
        cfg=Config("account",self.root,active=True,formats=(),list_only=True)
        job=Job(cfg)
        job.account="另一个账号"
        self.assertRaises(ArticleError,job.listing,self.public_list())

    def test_embedded_image_offline_and_tall_pdf(self):
        picture=io.BytesIO()
        Image.new("RGB",(480,4200),"white").save(picture,format="PNG")
        data=base64.b64encode(picture.getvalue()).decode("ascii")
        img='<img data-src="https://mmbiz.qpic.cn/mmbiz_png/sample/640" src="data:image/png;base64,'+data+'">'
        source=self.root/"页面.html"
        source.write_text(SAMPLE.replace("</strong>","</strong>"+img),encoding="utf-8")
        cfg=Config("local",self.root,paths=(source,),formats=("html","md","pdf"),images=True)
        with patch("engine.get",side_effect=AssertionError("本地模式不应联网")):
            r=Job(cfg).run()
        self.assertTrue(r["ok"],r)
        self.assertEqual((r["images"],r["wanted"]),(1,1))
        pdf=next((Path(r["root"])/"文章").glob("*.pdf")).read_bytes()
        self.assertGreaterEqual(pdf.count(b"/Type /Page\n"),5)
        self.assertIn("data:image/png;base64,",next((Path(r["root"])/"文章").glob("*.html")).read_text(encoding="utf-8"))

    def test_reader_caches_identical_pictures_in_job_only(self):
        picture=io.BytesIO()
        Image.new("RGB",(10,10),"white").save(picture,format="PNG")
        url="https://mmbiz.qpic.cn/mmbiz_png/sample/640"
        job=Job(Config("account",self.root,active=True))
        with patch("engine.get",return_value=picture.getvalue()) as fetch:
            for i in range(2):
                a=Article("测试","示例",SEED,"2026-05-07",[Part("image",url)])
                self.assertEqual(job.media(a,Entry(a.title)),{url:"png"})
            self.assertEqual(fetch.call_count,1)

    def interrupted_account(self, formats=("html","md"), images=False):
        sample=parse_page(SAMPLE.replace(SEED, LONG))
        sample.measured="2026-12-28 10:00:00"
        def partial(cfg,cancel):
            yield dict(type="plan",total=2,account=sample.account,boundary="测试列表",complete=True)
            yield dict(type="article",article=sample)
            raise ArticleError("测试中断")
        cfg=Config("account",self.root,links=(LONG,),formats=formats,images=images)
        with patch("engine.windows_events",partial):
            first=Job(cfg).run()
        self.assertFalse(first["ok"])
        self.assertTrue((Path(first["root"])/recovery.NAME).is_file())
        return replace(cfg,resume=True), sample, Path(first["root"])

    def test_resume_keeps_first_measurement_and_files(self):
        cfg,story,old=self.interrupted_account()
        def continuation(config,cancel,saved):
            self.assertEqual(len(saved),1)
            yield dict(type="plan",total=1,account=story.account,boundary="已到达列表底部",complete=True)
            yield dict(type="retained",title=story.title,stamp="2026-05-07",account=story.account,publisher="QUJDRA==")
            yield dict(type="done",complete=True,boundary="已到达列表底部")
        with patch("engine.windows_events",continuation):
            job=Job(cfg)
            result=job.run()
        self.assertTrue(result["ok"],result)
        self.assertEqual(result["recovered"],1)
        self.assertEqual((job.rows[0].measured,job.rows[0].read),(story.measured,story.read))
        new=Path(result["root"])
        self.assertNotEqual(old,new)
        self.assertFalse((new/recovery.NAME).exists())
        self.assertTrue((old/recovery.NAME).exists())
        for file in job.rows[0].files.values():
            self.assertEqual((new/file).read_bytes(),(old/file).read_bytes())

    def test_resume_skips_changed_files_and_criteria(self):
        cfg,story,folder=self.interrupted_account()
        cancel=threading.Event()
        self.assertTrue(recovery.previous(cfg,cancel))
        self.assertFalse(recovery.previous(replace(cfg,resume=False),cancel))
        self.assertFalse(recovery.previous(replace(cfg,criteria=Criteria(keywords="其他")),cancel))
        self.assertFalse(recovery.previous(replace(cfg,images=True),cancel))
        self.assertFalse(recovery.previous(replace(cfg,formats=()),cancel))
        next((folder/"文章").glob("*.html")).write_bytes(b"modified")
        self.assertFalse(recovery.previous(cfg,cancel))

    def test_resume_rejects_outside_files(self):
        cfg,story,folder=self.interrupted_account()
        cached=next(iter(recovery.previous(cfg,threading.Event()).values()))
        cached.row.files["md"]="../uncertain.md"
        self.assertRaises(ValueError,cached.check,cfg)

    def test_resume_recognizes_multiple_publishers(self):
        cfg,story,folder=self.interrupted_account()
        alternate=LONG.replace("QUJDRA","ZWZnaA")
        newer=folder.parent/"另一个账号_20261228_170000"
        newer.mkdir()
        pages=newer/"文章"
        pages.mkdir()
        row=Entry("另一篇","另一个账号",alternate,"2026-05-07",state="已保存",measured="2026-05-08 12:00:00")
        for fmt in cfg.formats:
            f=pages/("另一篇."+fmt)
            f.write_text("测试",encoding="utf-8")
            row.files[fmt]=f.relative_to(newer).as_posix()
        recovery.record(newer,row,cfg)
        any_account=replace(cfg,active=True,links=())
        all_entries=recovery.previous(any_account,threading.Event())
        self.assertEqual(len(all_entries),2)
        one=recovery.previous(replace(any_account,expected_account=story.account),threading.Event())
        self.assertEqual([k[1] for k in one],[story.account])
        self.assertEqual(len(recovery.previous(cfg,threading.Event())),1)

    def test_many_articles_are_deduplicated(self):
        def many(cfg,cancel):
            yield dict(type="plan",total=307,account="虚构的测试号",boundary="测试列表",complete=True)
            for n in range(307):
                url=LONG.replace("mid=12","mid="+str(1+n%300))
                yield dict(type="article",article=Article("测试文章 "+str(n),"虚构的测试号",url,"2026-05-07",
                       [Part("text","本地回归测试")],read="10万+" if n%5==0 else "" if n%5==1 else "99",
                       measured="2026-12-28 12:00:00"))
            yield dict(type="done",complete=True,boundary="测试列表")
        with patch("engine.windows_events",many):
            result=Job(Config("account",self.root,links=(LONG,),formats=("html",),images=False)).run()
        self.assertTrue(result["ok"],result)
        self.assertEqual((result["scanned"],result["saved"],result["repeats"],result["unknown"],result["high"]),
                         (307,300,7,60,60))
        self.assertEqual(len(list((Path(result["root"])/"文章").glob("*.html"))),300)


if __name__=="__main__":
    main(verbosity=2)
