"""Offline-only tests. Output stays in memory and all article data is synthetic."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch
from urllib.parse import unquote

from bs4 import BeautifulSoup

from corpus import export_corpus, _digest


def fixture(title="测试标题", body="首段\n\n末段", day="2026-12-27 12:15", name="", resp="", **extra):
    return SimpleNamespace(
        title=title, body=body, account="合成测试号", published=day,
        bylines=dict(editor=name, responsible_editor=resp, **extra),
        url="https://mp.weixin.qq.com/s/OfflineTest?extra=discard",
        files={"txt": "文章/文章 1.txt", "md": "文章/文 #章.md", "html": r"文章\文稿.html", "pdf": "文章/稿.pdf"},
        body_chars=len(body),
    )


def capture(rows, complete=True, title="样本公众号"):
    written = {}
    def write_here(path, data):
        written[path.name] = data.decode("utf-8")
    with patch("publish.atomic", side_effect=write_here):
        counts = export_corpus(Path(__file__).resolve().parent, title, rows, complete)
    assert set(written) == {"内容分析.html", "合并正文.txt"}
    return counts, written["内容分析.html"], written["合并正文.txt"]


def read_data(html):
    return json.loads(BeautifulSoup(html, "html.parser").find(id="corpus").string)["rows"]


class CorpusTests(TestCase):
    def test_pending_lead_and_filtered_export_context(self):
        rows = [fixture("未核实", lead_hint="小雨"), fixture("消息", name="小雨")]
        counts, html, txt = capture(rows, False)
        self.assertEqual(counts, {"texts": 2, "editors": 1})
        soup = BeautifulSoup(html, "html.parser")
        data = json.loads(soup.find(id="corpus").string)
        self.assertEqual(data["rows"][0]["bylines"], {"lead_hint": "小雨"})
        self.assertEqual(dict(data["labels"])["lead_hint"], "首行短句（待核）")
        self.assertIn("首行短句（待核）\t小雨", txt)
        self.assertIn("本次采集未完成", data["warning"])
        self.assertEqual(soup.select_one("#role option[value=lead_hint]").text, "首行短句（待核）")
        self.assertTrue(soup.select_one("#exportTxt").has_attr("disabled"))
        self.assertEqual(soup.select_one("a[download]")["href"], "合并正文.txt")
        _, full, _ = capture(rows)
        self.assertFalse(json.loads(BeautifulSoup(full, "html.parser").find(id="corpus").string)["warning"])

    def test_missing_text_or_files(self):
        unsaved = fixture("无文件")
        unsaved.files = {}
        counts, html, txt = capture([fixture("未读到正文"," \t\n"), unsaved, fixture("正常")], False)
        self.assertEqual(counts, {"texts":1, "editors":0})
        self.assertEqual([a["title"] for a in read_data(html)], ["正常"])
        self.assertNotIn("无文件",txt)
        self.assertIn("本次采集未完成",txt)
        self.assertIn("本次采集未完成",html)
        self.assertIn("责任编辑\t未知",txt)

    def test_aliases_are_published_strings_not_people(self):
        rows = [
            fixture("一", name="甲一",resp="甲一", reporter="乙乙",author="丙丙",
                    source="示例稿源",proofreader="菲菲",source_hint="尾注",raw="编辑　甲一\n校对　菲菲"),
            fixture("二", name="甲 一、阿小", metadata_author="页面作者"),
            fixture("三", resp="甲一"),
            fixture("四", name="未知",resp="未署名",author="有作者但无编辑"),
            fixture("五", name="—",metadata_author="不当作编辑"),
        ]
        counts, html, txt = capture(rows)
        data = read_data(html)
        self.assertEqual(counts, {"texts":5, "editors":3})
        self.assertEqual(data[1]["bylines"]["editor"],"甲 一、阿小")
        self.assertNotIn("editor",data[3]["bylines"])
        self.assertEqual(data[0]["bylines"]["raw"],rows[0].bylines["raw"])
        self.assertIn("网页作者字段\t页面作者",txt)
        self.assertIn("首行媒体名（待核）\t尾注",txt)
        self.assertIn("首段\n\n末段",txt)
        self.assertIn("编辑　甲一\n校对　菲菲",txt)
        self.assertNotIn("extra=discard",txt)
        self.assertIn("https://mp.weixin.qq.com/s/OfflineTest",txt)
        self.assertEqual({k:unquote(v) for k,v in data[0]["files"].items()},
                         {k:v.replace("\\","/") for k,v in rows[0].files.items()})

    def test_sort_by_day_and_preserve_late_news(self):
        counts, html, txt = capture([fixture("甲",day=""),fixture("乙",day="2026-12-28 10:00"),
                                      fixture("丙",day="2026-12-28 14:32"),fixture("丁",day="2026-12-27")])
        data = read_data(html)
        self.assertEqual([x["title"] for x in data],["丙","乙","丁","甲"])
        self.assertEqual(data[-1]["day"],"")
        self.assertIn("发布时间\t未知", txt)
        self.assertEqual(counts["texts"],4)

    def test_user_content_cannot_create_markup_or_executable_urls(self):
        attack = '</script><img src="https://example.invalid/x" onerror="window.test=1">' + "\u2028&</title>"
        row = fixture(attack, body=attack, name=attack, raw=attack)
        row.url = "javascript:void(0)"
        row.files = {"html":"../escape.html","txt":"https://example.invalid/file.txt",
                     "md":r"C:\outside.md","pdf":r"\\server\share\x.pdf","exe":"./file.exe"}
        _, html, txt = capture([row],title=attack)
        soup = BeautifulSoup(html,"html.parser")
        self.assertEqual(len(soup.select("script")),2)
        self.assertIsNone(soup.find("img"))
        self.assertIsNone(soup.find("iframe"))
        data = read_data(html)[0]
        self.assertEqual(data["files"],{})
        self.assertEqual(data["url"],"")
        self.assertEqual(data["body"],attack)
        self.assertEqual(data["bylines"]["editor"],attack)
        self.assertNotIn("javascript:",txt)
        policy = soup.find("meta", attrs={"http-equiv":"Content-Security-Policy"})["content"]
        self.assertIn("default-src 'none'",policy)
        self.assertIn("connect-src 'none'",policy)
        self.assertNotIn("unsafe-inline",policy)
        self.assertIn("sha256-"+_digest(soup.select("script")[-1].string),policy)
        self.assertIn("sha256-"+_digest(soup.style.string),policy)

    def test_empty_and_large(self):
        counts, html, txt = capture([])
        self.assertEqual(counts,{"texts":0,"editors":0})
        self.assertEqual(read_data(html),[])
        self.assertIn("本次没有",txt)
        rows = [fixture("新闻"+str(i),body="段落\n"*50,name="合成名"+str(i%8)) for i in range(412)]
        counts, html, txt = capture(rows)
        self.assertEqual(counts,{"texts":412,"editors":412})
        self.assertEqual(len(read_data(html)),412)
        self.assertIn("【0412】新闻411",txt)


if __name__=="__main__":
    main(verbosity=2)
