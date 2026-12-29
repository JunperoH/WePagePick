"""1.5 UI contracts. Offscreen Qt and synthetic articles only, no account, network, or registry writes."""
from dataclasses import replace
from datetime import date
import os
from pathlib import Path
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PySide6.QtCore import Qt, QDate, QSettings
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from batch import run_job
from columns import TRIO, BRIEF, SPECS
from field_picker import FieldPicker
from insights import tables, unknown_articles
from manager import Items, Library, TaskCenter, UnknownItems
from taskstore import Store, queue_count, database
from test_batch import source, base_cfg, SEED
from test_insights import point
from window import Window


def history():
    return [
        point("a","10万+",editor="示例甲",job="w1",title="城市更新方案"),
        point("a","301",editor="示例甲",job="w0",title="城市更新方案",measured="2026-12-12 11:00"),
        point("b","",editor="示例乙",job="w2",title="城市更新观察"),
        point("c","10万",editor="示例乙",job="w2",title="城市夜景",published="2026-12-15"),
        point("d","0",editor="",job="w3",title="城市更新观察"),
        point("e","",editor="",can_read=False,can_editor=False,job="w3",title="城市更新夜景"),
        point("f","12",editor="示例乙",job="w4",title="另一城市",account="其他周刊")
    ]


class UnknownTests(unittest.TestCase):
    def test_sliced_unknowns_follow_exact_groups_and_selected_columns(self):
        for query in ("","城市,夜景,城市更新","，；"):
            scope={}
            data=tables(history(),query=query,scope=scope)
            self.assertIn("5 批",scope["description"])
            self.assertIn("2 个公众号",scope["description"])
            articles=data["文章库"][1]
            self.assertEqual([len(unknown_articles(articles,k)) for k in
                ("阅读未知","达标未知","编辑未识别","编辑未采集")],[2,3,1,1])
            for table in ("编辑统计","发布时间","标题短语"):
                headers,rows=data[table]
                for row in rows:
                    group=dict(zip(headers,row))
                    for kind in ("阅读未知","达标未知"):
                        actual=unknown_articles(articles,kind,group,query=query)
                        self.assertEqual(len(actual),group[kind],(table,kind,query,group))
            with self.assertRaises(ValueError): unknown_articles(articles,"未完成")

    def test_counts_are_scoped_to_dates_and_link_not_title(self):
        scope={}
        data=tables(history(),"示例周刊",query="城市更新观察",start=date(2026,12,16),end=date(2026,12,16),scope=scope)
        self.assertEqual(len(data["文章库"][1]),2)
        self.assertEqual([x[2] for x in unknown_articles(data["文章库"][1],"达标未知")],["示例乙"])
        self.assertEqual(scope["description"],"2 批 · 1 个公众号 · 发布于 2026-12-16")
        self.assertEqual(scope["undated"],0)

    def test_task_badge_does_not_create_or_rewrite_the_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/"未创建的目录"
            self.assertEqual(queue_count(base),0)
            self.assertFalse(base.exists())
            with Store(base) as db:
                job=db.create(base_cfg(base),queued=True)
            before=database(base).stat().st_mtime_ns, database(base).read_bytes()
            self.assertEqual(queue_count(base),1)
            self.assertEqual(before,(database(base).stat().st_mtime_ns,database(base).read_bytes()))
            with Store(base) as db: db.remove_queued(job)
            self.assertEqual(queue_count(base),0)


class InteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"]="offscreen"
        cls.app=QApplication.instance() or QApplication([])
        if cls.app.platformName()!="offscreen": raise RuntimeError("UI tests require an isolated Qt surface")
        if not QFontDatabase.families():
            for name in ("msyh.ttc","msyhbd.ttc","segoeui.ttf"):
                f=Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"/name
                if f.exists(): QFontDatabase.addApplicationFont(str(f))
        cls.app.setFont(QFont("Microsoft YaHei UI",10))
        cls.app.setStyle("Fusion")
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        ctx=tempfile.TemporaryDirectory()
        self.addCleanup(ctx.cleanup)
        self.base=Path(ctx.name)/"测试文章库"
        self.settings=QSettings(str(self.base.parent/"prefs.ini"),QSettings.IniFormat)
        self.settings.setValue("folder",str(self.base))
        self.settings.sync()
        st=patch("window.QSettings",return_value=self.settings)
        st.start()
        self.addCleanup(st.stop)
        guard=patch.object(QMessageBox,"information",return_value=QMessageBox.Ok)
        self.message=guard.start()
        self.addCleanup(guard.stop)
        self.issues=[]
        hook=patch.object(sys,"excepthook",side_effect=lambda t,x,b:self.issues.append(repr(x)))
        hook.start()
        self.addCleanup(hook.stop)
        self.w=Window()
        self.w.show()
        self.pump()

    def pump(self):
        for _ in range(5): self.app.processEvents()
        self.assertFalse(self.issues)

    def tearDown(self):
        if self.w.job:
            self.w.job.stop.set()
            self.w.job.wait(8000)
        self.w.close()
        self.pump()
        self.settings.sync()
        self.assertFalse(self.issues)
        self.message.assert_not_called()

    def click(self,control):
        self.assertTrue(control.isEnabled(),control.text())
        QTest.mouseClick(control,Qt.LeftButton)
        self.pump()

    def await_idle(self):
        end=monotonic()+12
        while self.w.job and monotonic()<end:
            self.pump()
            QTest.qWait(15)
        self.pump()
        self.assertIsNone(self.w.job)

    def test_standard_table_switch_and_empty_selection_safety(self):
        w=self.w
        self.assertFalse(w.start.isEnabled())
        w.url.setText(SEED)
        self.click(w.pdf)
        self.click(w.images)
        original=w.request()
        self.click(w.outputs.button(1))
        c=w.request()
        self.assertEqual((c.fields,c.formats,c.images,c.excel),(TRIO,(),False,True))
        self.assertIn("不保存正文",w.scope_line.full_text)
        self.click(w.common_fields["body"])
        self.assertIn("表格含正文",w.scope_line.full_text)
        self.click(w.outputs.button(0))
        self.assertEqual(w.request(),original)
        self.click(w.outputs.button(1))
        self.assertEqual(w.request().fields,TRIO+("body",))
        for k in TRIO+("body",): self.click(w.common_fields[k])
        self.assertTrue(w.table_mode)
        self.assertFalse(w.start.isEnabled())
        self.assertFalse(w.enqueue.isEnabled())
        with self.assertRaises(ValueError): w.request()
        self.click(w.common_fields["title"])
        self.assertEqual(w.request().fields,("title",))

    def test_shortcuts_do_not_discard_template_columns(self):
        w=self.w
        w.url.setText(SEED)
        with Store(self.base) as store: store.save_template("我的组合",TRIO+("reporter","raw"))
        self.click(w.outputs.button(1))
        d=FieldPicker(w,TRIO)
        d.template.setCurrentIndex(1)
        d.use_template(1)
        w.set_fields(d.keys())
        d.close()
        self.click(w.common_fields["published"])
        self.assertEqual(w.request().fields,TRIO+("published","reporter","raw"))
        self.assertIn("记者",w.output_line.full_text)
        self.assertIn("署名原文",w.output_line.full_text)
        self.click(w.outputs.button(0))
        self.click(w.outputs.button(1))
        self.assertIn("reporter",w.request().fields)
        self.assertIn("raw",w.request().fields)

    def test_quick_list_and_legacy_task_guards(self):
        w=self.w
        w.url.setText(SEED)
        self.click(w.advanced)
        self.click(w.resume)
        self.assertTrue(w.request().resume)
        self.assertFalse(w.enqueue.isEnabled())
        w.set_fields(BRIEF)
        self.assertFalse(w.request().resume)
        self.click(w.quick)
        self.assertTrue(w.request().list_only)
        self.assertTrue(w.request().criteria.title_only)
        self.click(w.common_fields["editor"])
        self.assertFalse(w.request().list_only)
        self.assertFalse(w.request().criteria.title_only)
        self.assertFalse(w.quick.isVisible())
        self.click(w.active)
        self.assertFalse(w.enqueue.isEnabled())
        self.assertIn("排队",w.explain.text())
        self.assertTrue(w.request().active)
        self.click(w.active)
        self.assertTrue(w.enqueue.isEnabled())
        self.assertEqual(w.request().links,(SEED,))

    def test_compact_sizes_and_no_horizontal_form_clipping(self):
        w=self.w
        for width,height in ((820,500),(820,755),(900,585),(900,820),(1024,690),(1080,820),(1280,720),(1536,950)):
            w.resize(width,height)
            self.pump()
            for mode in range(4):
                w.tabs.button(mode).click()
                for output in (0,1):
                    w.outputs.button(output).click()
                    self.pump()
                    self.assertEqual((w.width(),w.height()),(width,height))
                    self.assertLessEqual(w.form.width(),w.scroll.viewport().width(),(width,mode,output))
                    self.assertTrue(w.output_line.isVisibleTo(w))
                    self.assertTrue(w.destination.isVisibleTo(w))
                    for fixed in (w.snapshot,w.destination,w.start,w.open_book):
                        end=fixed.mapTo(w,fixed.rect().bottomRight())
                        self.assertTrue(w.rect().contains(end),(width,height,end))
        w.resize(900,585)
        w.tabs.button(0).click()
        w.set_fields(TRIO)
        w.keywords.setText("城市,建筑")
        self.pump()
        self.assertTrue(w.word_controls.isVisible())
        self.assertIn("城市",w.scope_line.full_text)
        self.assertIn("标题、编辑、阅读量",w.output_line.text())
        self.click(w.edit_summary)
        self.assertEqual(w.scroll.verticalScrollBar().value(),w.scroll.verticalScrollBar().maximum())

    def test_switch_reveals_last_output_row_after_scroll_range_changes(self):
        w=self.w
        for size in [(1080,820),(900,585),(820,500)]:
            w.resize(*size)
            self.click(w.outputs.button(0))
            QTest.qWait(85)
            w.scroll.verticalScrollBar().setValue(0)
            self.click(w.outputs.button(1))
            QTest.qWait(120)
            bottom=w.bg.mapTo(w.scroll.viewport(),w.bg.rect().bottomLeft()).y()
            top=w.output_modes.mapTo(w.scroll.viewport(),w.output_modes.rect().topLeft()).y()
            self.assertGreaterEqual(top,0)
            self.assertLess(bottom,w.scroll.viewport().height())

    def test_invalid_dates_while_typing_and_valid_single_day(self):
        w=self.w
        w.url.setText(SEED)
        w.period.setCurrentText("指定日期")
        w.start_day.setDate(QDate(2026,12,21))
        w.end_day.setDate(QDate(2026,12,19))
        self.pump()
        self.assertFalse(w.start.isEnabled())
        self.assertFalse(w.enqueue.isEnabled())
        w.period.setCurrentText("指定一天")
        self.assertTrue(w.start.isEnabled())
        self.assertEqual(w.request().criteria.start,w.request().criteria.end)
        self.assertIn("2026-12-21",w.scope_line.full_text)

    def test_queue_restore_change_folder_and_group_actions(self):
        w=self.w
        w.url.setText(SEED)
        self.click(w.enqueue)
        w.set_fields(TRIO)
        w.url.setText("https://mp.weixin.qq.com/s/SecondSample")
        self.click(w.enqueue)
        self.assertIn("2",w.tasks.text())
        w.close()
        self.w=w=Window()
        w.show()
        self.assertIn("2",w.tasks.text())
        w.destination.setText(str(self.base.parent/"空库"))
        QTest.qWait(500)
        self.assertNotIn("2",w.tasks.text())
        self.assertFalse((self.base.parent/"空库").exists())
        w.destination.setText(str(self.base))
        QTest.qWait(500)
        self.assertIn("2",w.tasks.text())
        with Store(self.base) as db: ids=db.queue()
        d=TaskCenter(w,self.base)
        d.show()
        self.click(d.tabs.button(0))
        self.assertEqual([r["id"] for r in d.rows],ids)
        self.assertIn("正文",d.table.source.cells[0][2])
        self.assertIn("3 列",d.table.source.cells[1][2])
        self.click(d.tabs.button(1))
        self.assertIsNone(d.current())
        self.click(d.tabs.button(2))
        self.assertEqual(d.current()["id"],ids[1])
        with patch("manager.ask",return_value=True): d.unqueue()
        self.assertEqual(d.waiting,ids[:1])
        self.click(d.queue)
        self.assertEqual(d.choice,("queue",ids[:1]))
        d.close()
        w.refresh_queue()
        self.assertIn("1",w.tasks.text())
        with patch("batch.windows_events",source([],failure=None,pause=None,count=2)):
            w.start_saved(self.base,*d.choice)
            self.await_idle()
        self.assertEqual(w.tasks.text(),"任务中心")
        self.assertTrue(w.last["ok"])

    def test_pause_retry_continue_with_real_buttons_and_frozen_config(self):
        w=self.w
        w.url.setText(SEED)
        w.period.setCurrentText("全部时间")
        w.set_fields(TRIO)
        calls=[]
        with patch("batch.windows_events",source(calls)):
            self.click(w.start)
            self.await_idle()
        self.assertEqual(w.tally,[3,2,1,3])
        self.assertEqual(w.list.count(),3)
        self.assertTrue(w.notice.isVisible())
        self.assertIn("4 行仅有列表信息",w.foot.text())
        self.assertIn("按当前条件新建任务",w.start.text())
        self.assertTrue(w.start.property("secondary"))
        self.assertEqual((w.do_retry.text(),w.do_resume.text()),("只重试失败的 1 篇","继续未完成的 4 篇"))
        self.assertEqual(w.open_index.text(),"本批内容分析")
        self.assertEqual(w.insights.text(),"跨批次文章库")
        with Store(self.base) as db:
            rec=db.jobs()[0]
            rows=list(db.items(rec["id"],False))
        it=Items(w,rec,rows)
        it.state.setCurrentIndex(1)
        self.assertIn("已完成 2 / 6 篇",it.total.text())
        self.assertIn("当前显示 1 篇",it.total.text())
        it.close()
        d=TaskCenter(w,self.base)
        d.show()
        self.assertTrue(d.tabs.button(1).isChecked())
        self.assertEqual((d.retry.text(),d.resume.text()),(w.do_retry.text(),w.do_resume.text()))
        self.click(d.retry)
        self.assertEqual(d.choice,("retry",[rec["id"]],False))
        d.close()
        w.set_fields(())
        w.period.setCurrentText("今天")
        calls.clear()
        with patch("batch.windows_events",source(calls,failure=None,pause=None)):
            w.do_retry.click()
            self.assertIn("仅导出表格",w.output_line.full_text)
            self.assertIn("全部时间",w.scope_line.full_text)
            self.await_idle()
        self.assertEqual(calls,[1])
        self.assertEqual(w.tally,[3,3,0,3])
        self.assertFalse(w.do_retry.isEnabled())
        self.assertEqual(w.do_resume.text(),"继续未完成的 3 篇")
        calls.clear()
        with patch("batch.windows_events",source(calls,failure=None,pause=None)):
            self.click(w.do_resume)
            self.await_idle()
        self.assertEqual(calls,[3,4,5])
        self.assertTrue(w.last["ok"])
        self.assertEqual(w.last["exported"],6)
        self.assertFalse(w.actions.isVisible())
        self.assertFalse(w.start.property("secondary"))
        self.assertFalse((w.result_root/"文章").exists())
        with Store(self.base) as db:
            self.assertEqual(len(db.jobs()),1)
            self.assertEqual(len(db.history()),6)

    def test_analytics_sorted_cell_and_scope_link(self):
        w=self.w
        with patch.object(Store,"history",return_value=history()):
            d=Library(w,self.base)
        d.show()
        d.view.setCurrentText("编辑统计")
        self.pump()
        self.assertFalse(d.start.isVisible())
        self.assertNotIn("7 天",d.range_hint.full_text)
        self.assertIn("5 批",d.source_scope.full_text)
        self.assertIn("1/6",d.summary.full_text)
        self.assertIn("2 篇",d.links["阅读未知"].text())
        d.table.sortByColumn(1,Qt.DescendingOrder)
        self.pump()
        proxy=d.table.model()
        selection=next(i for i in range(proxy.rowCount()) if
               proxy.index(i,0).data()=="示例周刊" and proxy.index(i,1).data()=="示例乙")
        self.assertIn("0/2",proxy.index(selection,7).data())
        detail=[]
        def capture(dialog):
            detail.append(dialog.table.source.cells[:])
            return QDialog.Rejected
        with patch.object(UnknownItems,"exec",capture):
            cell=proxy.index(selection,6)
            d.table.scrollTo(cell)
            self.pump()
            QTest.mouseClick(d.table.viewport(),Qt.LeftButton,pos=d.table.visualRect(cell).center())
            self.pump()
            self.assertEqual({r[3] for r in detail[-1]},{"未知","10万"})
            self.assertEqual({r[2] for r in detail[-1]},{"示例乙"})
            self.click(d.links["阅读未知"])
            self.assertEqual({r[3] for r in detail[-1]},{"未知","未采集"})
            self.click(d.links["编辑未识别"])
            self.assertEqual(len(detail[-1]),1)
            d.editor.setText("示例甲")
            d.calculate()
            self.assertIn("2 批",d.source_scope.full_text)
            self.assertFalse(d.links["达标未知"].isEnabled())
            d.clear()
            d.view.setCurrentText("前后期对比")
            self.assertIn("7 天",d.range_hint.full_text)
            self.click(d.limit)
            d.start.setDate(QDate(2026,12,21))
            d.end.setDate(QDate(2026,12,20))
            d.calculate()
            self.assertFalse(d.save.isEnabled())
            self.assertFalse(d.drill_bar.isVisible())
            d.clear()
            self.assertTrue(d.save.isEnabled())
            d.save_workbook()
            with ZipFile(d.exported) as z:
                self.assertIsNone(z.testzip())
                self.assertEqual(len([p for p in z.namelist() if p.startswith("xl/worksheets/sheet")]),8)
        d.close()
