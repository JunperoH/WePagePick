"""Local analysis checks. No external observations are used."""
from datetime import date
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from insights import tables, export_analysis

def point(key,value,measured="2026-12-17 11:00",editor="田野",responsible="",title="城市更新的进展",
          published="2026-12-16 17:35",account="示例周刊",**extra):
    row=dict(title=title,published=published,account=account,url="",editor=editor,responsible_editor=responsible,
             source="电脑微信",read_source="原文",read=value,measured=measured,scan_time=measured,folder="本地示例",
             can_read=True,can_editor=True,job="example",key=key)
    row.update(extra)
    return row


class InsightTests(unittest.TestCase):
    def test_reference_is_per_link_not_per_name(self):
        stats=tables([point("a","10万+"),point("a","307","2026-12-16 19:30"),
            point("b","0"),point("c",""),point("d","10万")])
        self.assertEqual(len(stats["文章库"][1]),4)
        self.assertEqual(len(stats["阅读记录"][1]),5)
        self.assertEqual(len(stats["10万+文章"][1]),1)
        self.assertEqual(stats["编辑统计"][1][0][2:8],(4,3,1,1,2,.25))
        self.assertEqual(stats["阅读变化"][1][0][7],"未知")

    def test_growth_requires_two_exact_observations(self):
        known=point("a","1,200")
        old=point("a","303","2026-12-16 10:00")
        self.assertEqual(tables([known,old])["阅读变化"][1][0][7],897)
        for patch in ({"read":"1.2万"},{"read_source":"公众号列表"},{"source":"本地存档"},
                      {"measured":old["measured"]},{"read":"10万+"}):
            stat=tables([dict(known,**patch),old])
            self.assertEqual(stat["阅读变化"][1][0][7],"未知")

    def test_latest_observed_unknown_does_not_inherit_old_number(self):
        rows=[point("a",""),point("a","10万+","2026-12-16 19:30")]
        self.assertEqual(tables(rows)["文章库"][1][0][3],"未知")
        rows[0].update(can_read=False)
        self.assertEqual(tables(rows)["文章库"][1][0][3],"10万+")

    def test_editor_role_and_unlinked_not_merged(self):
        stats=tables([point("unlinked:1","10万+",editor="",responsible="田野"),
                      point("unlinked:2","48",editor="田野"),point("d","",editor="",can_editor=False)])
        names={r[1] for r in stats["编辑统计"][1]}
        self.assertEqual(names,{"田野","田野（责任编辑）","未采集"})
        self.assertEqual(len(stats["文章库"][1]),3)
        self.assertEqual(sum(r[-1]=="无链接，单列" for r in stats["文章库"][1]),2)

    def test_compare_period_filters_and_topics(self):
        data=[point("a","10万+"),point("b","300",title="城市更新与住房",published="2026-12-16"),
              point("c","",published="2026-12-12"),point("d","",editor="其他"),point("e","4",account="其他周刊")]
        d=tables(data,"示例周刊","田野","城市,住房",date(2026,12,14),date(2026,12,20))
        self.assertEqual(len(d["文章库"][1]),2)
        self.assertEqual({r[0]:r[1] for r in d["标题短语"][1]},{"城市":2,"住房":1})
        self.assertIn("时刻未知",[r[0] for r in d["发布时间"][1]])
        a=d["前后期对比"][1][0]
        self.assertEqual((a[3],a[7],a[10]),(2,1,1))
        self.assertEqual(a[11],0.5)
        self.assertEqual(tables(data[:2])["标题短语"][1][0][0],"城市更新")

    def test_export_is_non_executable_and_distinct(self):
        with tempfile.TemporaryDirectory() as p:
            data=tables([point("a","10万+",title="=1+1"),point("c","90",title="https://example.org")])
            x=export_analysis(p,data,"本地测试")
            y=export_analysis(p,data,"本地测试")
            self.assertNotEqual(x,y)
            with ZipFile(x) as z:
                self.assertIsNone(z.testzip())
                sheets=[f for f in z.namelist() if f.startswith("xl/worksheets/sheet") and f.endswith(".xml")]
                self.assertEqual(len(sheets),8)
                for path in sheets:
                    root=ET.fromstring(z.read(path))
                    self.assertFalse(root.findall(".//{*}f"))
                    self.assertFalse(root.findall(".//{*}hyperlink"))
