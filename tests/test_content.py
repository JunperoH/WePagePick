"""Offline, end-to-end tests for article discovery, signed texts and resumption."""
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from articles import ArticleError, Criteria, parse_page, saved_page
from bylines import body_from_text, extract
from engine import Config, Job
from public_web import Verification
from publish import html_article
from recovery import NAME, previous
from sources import related_events, unpack


FIRST="https://mp.weixin.qq.com/s?__biz=QUJDRA%3D%3D&mid=42&idx=1&sn=abcd"
SECOND=FIRST.replace("idx=1","idx=2")
OTHER=FIRST.replace("QUJDRA","T1RIRVI")
SHORT="https://mp.weixin.qq.com/s/PublicExample"
TEMPLATE="""<html><head><meta property="og:url" content="{}">
<meta name="author" content="页面笔名"><script>var createTime="2025-06-02 22:10";</script></head>
<body><h1 id="activity-name">{}</h1><b id="js_name">{}</b>
<div id="js_content" style="visibility:hidden">{}</div></body></html>"""


def story(url=FIRST,title="样本一",publisher="示例报",body="<p>今天采访了小舟。</p><p>本期编辑 周某</p>"):
    return parse_page(TEMPLATE.format(url,title,publisher,body))


class Downloads(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.cfg=Config("web",self.path,links=(FIRST,),related=True,formats=("txt","html"),images=False)
        self.cancel=threading.Event()
        self.cancel.wait=lambda timeout:False

    def test_direct_scoped_public_links_and_hidden_metadata(self):
        page=story(body=f"""<p>正文</p><p id="author">文内人名</p>
        <p hidden>本期编辑：错误</p><div style="display: none!important"><a href="{SHORT}">隐藏</a></div>
        <p style="visibility:hidden">责任编辑：错误</p><a href="{FIRST}">自己</a>
        <a href="{SECOND}&amp;tracking=example">下一篇</a><a data-url="{SECOND}">重复</a>
        <a href="https://example.org/s/OtherTitle">其他域名</a><a href="{OTHER}">其他号</a>
        <script>var createTime="2016-04-02";</script>""")
        self.assertEqual(page.account,"示例报")
        self.assertEqual(page.metadata_author,"页面笔名")
        self.assertFalse(page.byline_raw)
        self.assertTrue(page.published.startswith("2025-06-02"))
        self.assertNotIn("错误",page.body)
        self.assertNotIn("隐藏",page.body)
        self.assertEqual(page.references,(SECOND,OTHER))
        self.assertFalse(extract(page)["editor"])
        loaded=replace(page,byline_raw="记者：小舟\n编辑：阿甲")
        file=self.path/"样本.html"
        file.write_bytes(html_article(loaded,{},""))
        again=saved_page(file)
        self.assertEqual(again.account,loaded.account)
        self.assertEqual(again.byline_raw,loaded.byline_raw)
        self.assertEqual(again.metadata_author,loaded.metadata_author)
        self.assertEqual(again.body,loaded.body)
        self.assertFalse(again.references)

    def test_ui_fields_and_name_search(self):
        data=dict(title="报道小舟",account="示例报",url=FIRST,published="2025-06-02",
                  parts=[dict(kind="text",value="受访者小舟发言。"),dict(kind="text",value="本期编辑 周某")],
                  bylineRaw="记者：阿甲\n校对：小星",bodyNote="请核对结尾")
        page=unpack(data)
        self.assertIn("请核对结尾",page.notes)
        self.assertFalse(Criteria(keywords="小舟").reason(page))
        self.assertEqual(Criteria(keywords="小舟",signature_only=True).reason(page),"关键词不符")
        self.assertFalse(Criteria(keywords="周某，阿甲",require_all=True,signature_only=True).reason(page))
        self.assertFalse(unpack(dict(data,bylineRaw="示例报")).byline_raw)
        for cfg in (replace(self.cfg,links=(FIRST,SECOND)),replace(self.cfg,criteria=Criteria(title_only=True,signature_only=True))):
            with self.assertRaises(ValueError):
                cfg.validate()

    def test_unlabelled_opening_is_only_a_hint(self):
        article=story(body="<p>无名舟</p><p>一段完整正文。</p><p>本期编辑 周某</p>")
        notes=extract(article)
        self.assertEqual(notes["lead_hint"],"无名舟")
        self.assertFalse(notes["author"])
        self.assertEqual(notes["editor"],"周某")
        self.assertEqual(Criteria(keywords="无名舟",signature_only=True).reason(article),"关键词不符")
        explicit=extract(story(body="<p>澎湃新闻主笔 霁月</p><p>一段完整正文。</p>"))
        self.assertEqual(explicit["author"],"霁月")
        self.assertFalse(explicit["lead_hint"])

    def test_same_publisher_no_cycle_and_analysis_export(self):
        first=replace(story(),references=(FIRST,SECOND,OTHER,SHORT,SECOND))
        second=replace(story(SECOND,"样本二",body="<p>另一篇短讯。</p><p>责任编辑：林声</p>"),references=(FIRST,))
        foreign=replace(story(SHORT,"其他号报道","其他报"),references=(OTHER,))
        incoming={FIRST:first,SECOND:second,SHORT:foreign}
        events=[]
        with patch("sources.public_page",side_effect=incoming.__getitem__) as get:
            job=Job(self.cfg,events.append,self.cancel)
            out=job.run()
        self.assertTrue(out["ok"],out)
        self.assertEqual([call.args[0] for call in get.call_args_list],[FIRST,SECOND,SHORT])
        self.assertEqual((out["planned"],out["scanned"],out["filtered"]),(3,3,1))
        self.assertEqual((out["texts"],out["editors"],out["unknown"]),(2,2,2))
        self.assertIn("不代表公众号完整历史",out["boundary"])
        self.assertEqual([item["total"] for item in events if item["type"]=="growth"],[3])
        root=Path(out["root"])
        combined=(root/"合并正文.txt").read_text(encoding="utf-8")
        self.assertIn("另一篇短讯。",combined)
        self.assertNotIn("其他号报道",combined)
        self.assertTrue((root/"内容分析.html").is_file())
        for row in job.rows:
            self.assertEqual(body_from_text((root/row.files["txt"]).read_bytes()),row.body)
        with ZipFile(out["report"]) as z:
            self.assertIsNone(z.testzip())
            book=ET.fromstring(z.read("xl/workbook.xml"))
            self.assertEqual([n.get("name") for n in book.findall(".//{*}sheet")],["统计汇总","文章明细"])
            strings=z.read("xl/sharedStrings.xml").decode()
            for name in ("编辑署名","责任编辑","正文字符数","周某","林声","未知"):
                self.assertIn(name,strings)

    def test_verification_stops_without_other_requests(self):
        initial=replace(story(),references=(SECOND,SHORT))
        with patch("sources.public_page",side_effect=[initial,Verification("需要验证")]) as web:
            result=Job(self.cfg,cancel=self.cancel).run()
        self.assertEqual(web.call_count,2)
        self.assertFalse(result["ok"])
        self.assertEqual(result["texts"],1)
        self.assertTrue((Path(result["root"])/"未完成事项.txt").exists())

    def test_unnamed_publisher_never_expands(self):
        seed=replace(story(publisher=""),references=(SECOND,))
        with patch("sources.public_page",return_value=seed) as web:
            result=Job(self.cfg,cancel=self.cancel).run()
        self.assertFalse(result["complete"])
        self.assertEqual(web.call_count,1)
        self.assertEqual(result["saved"],1)

    def test_no_text_no_credit_and_unknown(self):
        only=story(body="<p>本期编辑 周某</p>")
        unknown=story(SECOND,"短消息",body="<p>停课。</p><p>本期编辑 未标注</p>")
        with patch("sources.public_page",side_effect=[replace(only,references=(SECOND,)),unknown]):
            result=Job(self.cfg,cancel=self.cancel).run()
        self.assertEqual((result["saved"],result["texts"],result["editors"]),(1,1,0))
        self.assertFalse(result["ok"])
        combined=(Path(result["root"])/"合并正文.txt").read_text("utf8")
        self.assertNotIn("周某",combined)
        self.assertIn("停课。",combined)

    def test_truncation_is_explicit(self):
        links=tuple(FIRST.replace("mid=42",f"mid={500+i}") for i in range(107))
        root=replace(story(),references=links)
        def public(url):
            if url==FIRST:return root
            return replace(root,url=url,references=())
        with patch("sources.public_page",side_effect=public) as web:
            events=list(related_events(self.cfg,self.cancel))
        self.assertEqual(web.call_count,100)
        self.assertFalse(events[-1]["complete"])
        self.assertIn("100",events[-1]["boundary"])

    def test_legacy_image_note_cannot_be_text(self):
        sample=html_article(story(),{},"").decode("utf-8").replace('<meta name="shiye-version" content="1.2">',"")
        clipped=sample.split('<article id="js_content">')[0]+'<article id="js_content"><p class="note">[此处配图未能保存]</p></article><footer>电脑微信</footer></main></body></html>'
        file=self.path/"单张图片.html"
        file.write_text(clipped,encoding="utf-8")
        with self.assertRaises(ArticleError):
            saved_page(file)

    def test_duplicate_local_archive_keeps_usable_body_in_both_orders(self):
        for i in range(2):
            folder=self.path/str(i)
            folder.mkdir()
            (folder/f"{i}.html").write_bytes(html_article(story(),{},""))
            (folder/f"{1-i}.html").write_bytes(html_article(story(body="<p>本期编辑 周某</p>"),{},""))
            cfg=Config("local",self.path/"输出",formats=("txt",),paths=(folder,),images=False)
            out=Job(cfg).run()
            self.assertTrue(out["ok"],out)
            self.assertEqual((out["scanned"],out["texts"],out["editors"],out["repeats"]),(2,1,1,1))
            self.assertIn("今天采访了小舟。",(Path(out["root"])/"合并正文.txt").read_text("utf-8"))

    def test_verified_resume_rebuilds_merged_body(self):
        cfg=replace(self.cfg,mode="account",related=False,expected_account="示例报")
        source=story()
        def incomplete(config,cancel):
            yield dict(type="plan",total=2,account=source.account,boundary="已核对")
            yield dict(type="article",article=source)
            raise ArticleError("中断")
        with patch("engine.windows_events",incomplete):
            first=Job(cfg).run()
        old=Path(first["root"])
        self.assertTrue((old/NAME).exists())
        self.assertNotIn(source.body.encode(),(old/NAME).read_bytes())
        resume=replace(cfg,resume=True)
        def again(config,cancel,kept):
            self.assertEqual(len(kept),1)
            yield dict(type="plan",total=1,account=source.account,boundary="已核对")
            yield dict(type="retained",title=source.title,stamp="2025-06-02",account=source.account,publisher="QUJDRA==")
            yield dict(type="done",complete=True,boundary="已核对")
        with patch("engine.windows_events",again):
            job=Job(resume)
            second=job.run()
        self.assertTrue(second["ok"],second)
        self.assertEqual((second["texts"],second["editors"],second["recovered"]),(1,1,1))
        self.assertEqual(job.rows[0].body,source.body)
        self.assertIn("今天采访了小舟。",(Path(second["root"])/"合并正文.txt").read_text("utf8"))
        (old/job.rows[0].files["txt"]).write_text("被改动",encoding="utf8")
        self.assertFalse(previous(resume,self.cancel))
