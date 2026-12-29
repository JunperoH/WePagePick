"""The user-facing app. Qt widgets run on the GUI thread; the complete job runs on one worker."""
from __future__ import annotations
from datetime import timedelta
from pathlib import Path
import os
import sys
import threading
import sqlite3

from PySide6.QtCore import Qt, QDate, QSettings, QSize, QThread, Signal, QUrl, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QWidget, QMainWindow, QFrame, QButtonGroup, QDateEdit,
    QVBoxLayout, QHBoxLayout, QMessageBox, QLineEdit, QPlainTextEdit, QScrollArea, QStackedWidget,
    QFileDialog, QListWidget, QListWidgetItem, QProgressBar, QSizePolicy, QDialog, QTextBrowser)

from articles import now, period, Criteria, split_urls
from engine import Config
from batch import run_job
from taskstore import Store, database, queue_count
from manager import TaskCenter, ERRORS
from columns import SPECS, TRIO, LIST_FIELDS, labels, validate_fields
from previous_results import reader_path, unavailable_fields
from artwork import icon,mark
from widgets import STYLE, Check, Combo, ResultWidget, SmallText, label, button, frame, row, refresh, recovery_buttons


def default_output():
    here=Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent.parent
    return here/"文章库"


def open_file(path, parent):
    if not path or not Path(path).exists():
        QMessageBox.information(parent,"文件位置","文件已移动或尚未生成，请检查保存文件夹。")
        return
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve()))):
        QMessageBox.information(parent,"无法打开","可在资源管理器中查看\n"+str(path))


class Task(QThread):
    event=Signal(dict)
    def __init__(self,config,parent):
        super().__init__(parent)
        self.config=config
        self.stop=threading.Event()

    def run(self):
        try:
            run_job(self.config,self.event.emit,self.stop)
        except Exception as exc:
            msg=("任务记录无法写入，请检查保存位置、磁盘空间及其他程序是否正占用数据库。"
                 if isinstance(exc,sqlite3.Error) else str(exc) if isinstance(exc,(ValueError,OSError))
                 else "处理未完成，诊断类型 "+type(exc).__name__)
            self.event.emit(dict(type="end",status="未完成",ok=False,queue_stop=True,
                                 fatal=msg,warnings=[]))


class Window(QMainWindow):
    def __init__(self, options=None):
        super().__init__()
        self.options=options
        self.settings=QSettings("Shiye","Reader")
        self.setWindowTitle("拾页内容分析版 1.5.0  ·  微信公众号文章下载器")
        self.setWindowIcon(icon("app"))
        self.setStyleSheet(STYLE)
        self.resize(1080,820)
        self.setMinimumSize(820,500)
        self.job=None
        self.queue_ids=[]
        self.queue_errors=False
        self.queue_total=0
        self.queue_pos=0
        self.current_cfg=None
        self.paths=()
        self.field_keys=()
        self.table_mode=False
        self.last_fields=TRIO
        self.compact=None
        self.notices=[]
        self.export_keys=()
        self.old_reader=None
        self.last=None
        self.result_root=None
        self.book_path=None
        self.waiting_close=False
        self.auto_started=False
        self.period_edited=False
        self.last_mode="account"
        self.ui_count=0
        main=QWidget()
        main.setObjectName("main")
        self.setCentralWidget(main)
        root=QVBoxLayout(main)
        root.setSpacing(0)
        root.setContentsMargins(0,0,0,0)
        self.banner=bar=frame("banner")
        bar.setFixedHeight(70)
        brand=label("")
        brand.setPixmap(mark(42))
        self.help=button("使用说明","flat","help")
        self.help.clicked.connect(self.instructions)
        self.library=button("打开目录",None,"folder")
        self.library.clicked.connect(self.open_library)
        self.tasks=button("任务中心")
        self.tasks.clicked.connect(self.open_center)
        self.insights=button("跨批次文章库",None,"sheet")
        self.insights.clicked.connect(self.open_insights)
        self.insights.setToolTip("汇总当前保存目录中多个任务的已入库文章")
        self.tagline=label("  微信公众号文章下载与内容分析","muted")
        top=row(brand,label("拾页","brand"),self.tagline,None,self.help,self.tasks,self.insights,self.library,gap=9)
        top.setContentsMargins(24,0,24,0)
        bar.setLayout(top)
        root.addWidget(bar)
        self.center=center=QHBoxLayout()
        center.setContentsMargins(22,19,22,21)
        center.setSpacing(18)
        root.addLayout(center,1)
        pane=frame("card")
        pane.setMinimumWidth(386)
        pane.setMaximumWidth(560)
        center.addWidget(pane,49)
        self.left_layout=fields=QVBoxLayout(pane)
        fields.setSpacing(10)
        fields.setContentsMargins(22,18,22,20)
        self.scroll=QScrollArea()
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidgetResizable(True)
        self.form=QWidget()
        self.form.setObjectName("form")
        self.form.setStyleSheet("#form{background:white}")
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setWidget(self.form)
        fields.addWidget(self.scroll,1)
        settings=QVBoxLayout(self.form)
        settings.setContentsMargins(0,0,6,0)
        settings.setSpacing(0)
        self.output_jump=QTimer(self)
        self.output_jump.setSingleShot(True)
        self.output_jump.setInterval(45)
        self.output_jump.timeout.connect(self.edit_output)
        self.add_inputs(settings)
        self.add_summary(fields)
        self.start=button("  开始下载","primary","download")
        self.start.setFixedHeight(46)
        self.start.clicked.connect(self.run_or_stop)
        self.enqueue=button("加入队列")
        self.enqueue.setFixedHeight(46)
        self.enqueue.clicked.connect(self.add_to_queue)
        fields.addLayout(row(self.enqueue,(self.start,1)))
        results=frame("card")
        center.addWidget(results,51)
        self.add_results(results)
        self.queue_timer=QTimer(self)
        self.queue_timer.setSingleShot(True)
        self.queue_timer.setInterval(350)
        self.queue_timer.timeout.connect(self.refresh_queue)
        self.destination.textChanged.connect(self.location_changed)
        self.destination.editingFinished.connect(self.remember_folder)
        self.switch_mode()
        self.update_dates()
        self.buttons()
        self.reset_view()
        if self.options:
            self.load_options(options)
        screen=self.screen().availableGeometry()
        self.resize(min(self.width(),screen.width()-28),min(self.height(),screen.height()-54))
        self.adapt_size()
        self.refresh_queue()
        if self.url.isEnabled() and self.mode in ("account","wechat"):
            self.url.setFocus(Qt.OtherFocusReason)

    def add_inputs(self, box):
        self.form_title=label("下载条件","title")
        box.addWidget(self.form_title)
        box.addSpacing(9)
        modes=frame("strip")
        group=QHBoxLayout(modes)
        group.setContentsMargins(4,4,4,4)
        group.setSpacing(2)
        self.tabs=QButtonGroup(self)
        self.modes=["account","wechat","web","local"]
        for i,title in enumerate(["整个公众号","微信单篇","公开链接","本地存档"]):
            b=button(title,"seg")
            b.setCheckable(True)
            b.setFixedHeight(33)
            self.tabs.addButton(b,i)
            group.addWidget(b,1)
        self.tabs.button(0).setChecked(True)
        self.tabs.idClicked.connect(self.switch_mode)
        box.addWidget(modes)
        box.addSpacing(10)
        self.src_label=label("文章链接","label")
        self.active=Check("使用电脑微信当前页")
        self.active.setToolTip("以电脑微信当前选中的页面为准，忽略已粘贴的链接。排队时请用固定链接。")
        self.active.toggled.connect(self.switch_mode)
        box.addLayout(row(self.src_label,None,self.active))
        box.addSpacing(6)
        self.inputs=QStackedWidget()
        self.url=QLineEdit()
        self.url.setClearButtonEnabled(True)
        self.url.textChanged.connect(self.buttons)
        self.url.setFixedHeight(38)
        self.url.setAccessibleName("公众号文章链接")
        self.inputs.addWidget(self.url)
        self.web_urls=QPlainTextEdit()
        self.web_urls.setPlaceholderText("支持多条文章链接，每行一条")
        self.web_urls.textChanged.connect(self.buttons)
        self.inputs.addWidget(self.web_urls)
        self.local_text=QLineEdit()
        self.local_text.setReadOnly(True)
        self.local_text.setPlaceholderText("HTML 或 MHTML 网页")
        self.local_text.setFixedHeight(37)
        select_file=button("选文件")
        select_file.clicked.connect(self.choose_files)
        select_folder=button("选文件夹")
        select_folder.clicked.connect(self.choose_dir)
        local=QWidget()
        local.setLayout(row((self.local_text,1),select_file,select_folder,gap=6))
        self.inputs.addWidget(local)
        selected=QLineEdit("使用微信选中的页面，忽略已粘贴的链接")
        selected.setReadOnly(True)
        selected.setFixedHeight(38)
        selected.setAccessibleName("使用微信当前页，忽略输入的链接")
        self.inputs.addWidget(selected)
        box.addWidget(self.inputs)
        self.related=Check("从正文继续查找同号文章（最多 100 条）")
        self.related.setToolTip("仅限一条起始文章链接。核对同号后保存，无法覆盖未被文章引用的历史记录。遇到验证时停止。")
        box.addWidget(self.related)
        self.explain=label("","caption",True)
        box.addSpacing(6)
        box.addWidget(self.explain)
        box.addSpacing(13)
        box.addWidget(frame("line"))
        box.addSpacing(12)
        self.period=Combo(["全部时间","今天","指定一天","近一周","近一个月","近一年","指定日期"])
        self.period.setCurrentText("近一周")
        self.period.setFixedWidth(122)
        self.period.setAccessibleName("时间范围")
        self.period.currentTextChanged.connect(self.update_dates)
        self.period.activated.connect(self.select_period)
        self.dates=SmallText("","caption")
        box.addLayout(row(label("发布时间","label"),self.period,(self.dates,1),gap=8))
        today=now().date()
        self.start_day=QDateEdit(QDate.fromString((today-timedelta(days=6)).isoformat(),"yyyy-MM-dd"))
        self.end_day=QDateEdit(QDate.fromString(today.isoformat(),"yyyy-MM-dd"))
        for control,name in [(self.start_day,"开始日期"),(self.end_day,"结束日期")]:
            control.setFixedHeight(37)
            control.setDisplayFormat("yyyy-MM-dd")
            control.setCalendarPopup(True)
            control.setAccessibleName(name)
            control.setMinimumDate(QDate(2012,1,1))
            control.dateChanged.connect(self.buttons)
        self.date_picker=QWidget()
        self.date_sep=label("至","muted")
        drow=row((self.start_day,1),self.date_sep,(self.end_day,1))
        drow.setContentsMargins(0,7,0,0)
        self.date_picker.setLayout(drow)
        box.addWidget(self.date_picker)
        box.addSpacing(5)
        self.key_toggle=button("＋ 添加关键词","link")
        self.key_toggle.setCheckable(True)
        self.key_toggle.setFixedHeight(29)
        self.key_toggle.toggled.connect(self.toggle_keywords)
        self.key_note=SmallText("不限关键词","caption")
        self.all_words=Check("同时包含全部词")
        box.addLayout(row(self.key_toggle,(self.key_note,1),self.all_words,gap=6))
        self.word_controls=QWidget()
        self.search_in=Combo(["标题和正文","只查标题","只查署名"])
        self.search_in.setToolTip("只查署名会匹配明确标出的作者、记者、编辑、责任编辑和校对，避免把正文提到的人名当作署名。")
        self.search_in.setFixedWidth(121)
        self.search_in.setAccessibleName("关键词查找位置")
        self.keywords=QLineEdit()
        self.keywords.setAccessibleName("筛选关键词")
        self.keywords.setClearButtonEnabled(True)
        self.keywords.setPlaceholderText("多个词用逗号分隔")
        self.keywords.setFixedHeight(37)
        self.word_controls.setLayout(row((self.keywords,1),self.search_in,gap=7))
        self.keywords.textChanged.connect(self.keyword_changed)
        box.addWidget(self.word_controls)
        box.addSpacing(10)
        box.addWidget(frame("line"))
        box.addSpacing(12)
        self.save_label=label("导出方式","label")
        self.output_modes=frame("strip")
        choices=QHBoxLayout(self.output_modes)
        choices.setContentsMargins(4,4,4,4)
        choices.setSpacing(2)
        self.outputs=QButtonGroup(self)
        for i,title in enumerate(("保存文章和数据","仅导出表格")):
            b=button(title,"seg")
            b.setCheckable(True)
            b.setFixedHeight(33)
            self.outputs.addButton(b,i)
            choices.addWidget(b,1)
        self.outputs.button(0).setChecked(True)
        self.outputs.idClicked.connect(self.select_output)
        self.outputs.button(1).setToolTip("只生成 Excel 明细与离线表格，可自行选择列。")
        box.addWidget(self.save_label)
        box.addSpacing(6)
        box.addWidget(self.output_modes)
        box.addSpacing(9)
        self.article_formats=QWidget()
        formats=QVBoxLayout(self.article_formats)
        formats.setContentsMargins(0,0,0,0)
        formats.setSpacing(5)
        self.html=Check("HTML",True)
        self.pdf=Check("PDF")
        self.md=Check("Markdown")
        self.excel=Check("Excel 明细",True)
        self.txt=Check("正文分析包",True)
        self.txt.setToolTip("保存每篇 TXT、合并正文和离线检索页。勾选 Excel 明细会同时导出署名栏。")
        self.formats={"html":self.html,"pdf":self.pdf,"md":self.md,"txt":self.txt}
        for check in [*self.formats.values(),self.excel]:
            check.toggled.connect(self.buttons)
        formats.addLayout(row(self.txt,None,label("逐篇 TXT  ·  合并正文  ·  离线检索","caption"),gap=6))
        formats.addLayout(row(self.html,None,self.pdf,None,self.md,None,self.excel,gap=6))
        box.addWidget(self.article_formats)
        self.field_panel=frame("strip")
        selected_layout=QVBoxLayout(self.field_panel)
        selected_layout.setContentsMargins(10,6,10,7)
        selected_layout.setSpacing(3)
        self.field_names=SmallText("","accent")
        self.pick_fields=button("全部字段与模板…","link")
        self.pick_fields.clicked.connect(self.choose_fields)
        self.pick_fields.setFixedHeight(28)
        selected_layout.addLayout(row((self.field_names,1),self.pick_fields,gap=6))
        self.common_fields={}
        for columns in (TRIO,("published","url","body")):
            controls=[]
            for k in columns:
                control=Check(SPECS[k][1])
                control.toggled.connect(self.quick_fields_changed)
                self.common_fields[k]=control
                controls.append((control,1))
            selected_layout.addLayout(row(*controls,gap=5))
        self.field_hint=label("","caption",True)
        selected_layout.addWidget(self.field_hint)
        box.addWidget(self.field_panel)
        self.images=Check("保存配图",False)
        self.quick=Check("只读列表（无链接）",False)
        self.quick.setToolTip("只读取历史列表中的日期、标题、阅读量和点赞数。列表数据可能有延迟，不含原文链接。取消勾选会逐篇读取。")
        self.quick.toggled.connect(self.buttons)
        self.bg=Check("后台下载",True)
        self.bg.setToolTip("启动时打开一次微信文章。后台阶段只使用独立阅读窗口，不移动鼠标。若无法隔离，任务会停止。")
        self.resume=Check("旧版续传",False)
        self.resume.setToolTip("仅适用于 1.3 及更早的正文任务，需相同的下载条件。较新任务请从「任务中心」继续。")
        self.advanced=button("高级选项","link")
        self.advanced.setFixedHeight(28)
        self.advanced.setCheckable(True)
        self.advanced.toggled.connect(self.buttons)
        self.advanced.clicked.connect(lambda show:self.output_jump.start() if show else None)
        self.images.toggled.connect(self.buttons)
        self.bg.toggled.connect(self.buttons)
        self.resume.toggled.connect(self.buttons)
        self.resume_box=QWidget()
        self.resume_box.setLayout(row(self.resume,label("仅用于 1.3 及更早的正文任务","caption"),None))
        box.addSpacing(6)
        box.addLayout(row(self.images,self.quick,None,self.bg,None,self.advanced,gap=5))
        box.addWidget(self.resume_box)
        box.addStretch(1)

    def add_summary(self,fields):
        self.footer=QWidget()
        layout=QVBoxLayout(self.footer)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(8)
        self.snapshot=frame("snapshot")
        summary=QVBoxLayout(self.snapshot)
        summary.setContentsMargins(11,6,9,7)
        summary.setSpacing(1)
        self.output_line=SmallText("","accent")
        self.scope_line=SmallText("","caption")
        self.edit_summary=button("修改","link")
        self.edit_summary.setFixedHeight(24)
        self.edit_summary.setAccessibleName("修改导出方式、格式与字段")
        self.edit_summary.clicked.connect(self.edit_output)
        summary.addLayout(row((self.output_line,1),self.edit_summary,gap=3))
        summary.addWidget(self.scope_line)
        layout.addWidget(self.snapshot)
        self.destination=QLineEdit(str(self.settings.value("folder",str(default_output()))))
        self.destination.setAccessibleName("保存目录")
        self.destination.setCursorPosition(0)
        self.destination.setFixedHeight(37)
        self.destination.setToolTip(self.destination.text())
        self.destination.textChanged.connect(self.destination.setToolTip)
        self.select=button("更改")
        self.select.clicked.connect(self.output_dir)
        layout.addLayout(row(label("保存到","label"),(self.destination,1),self.select,gap=8))
        fields.addWidget(self.footer)

    def add_results(self,panel):
        self.right_layout=view=QVBoxLayout(panel)
        view.setContentsMargins(23,19,23,20)
        view.setSpacing(0)
        self.pill=label("等待开始","pill")
        view.addLayout(row(label("下载清单","title"),None,self.pill))
        view.addSpacing(17)
        self.counts=[]
        self.count_labels=[]
        metrics=frame("strip")
        cards=QHBoxLayout(metrics)
        cards.setContentsMargins(18,12,14,13)
        cards.setSpacing(10)
        for text in ("已检查","符合条件","已保存","10万+"):
            stat=QVBoxLayout()
            stat.setSpacing(2)
            amount=label("—","stat")
            self.counts.append(amount)
            stat.addWidget(amount)
            self.count_labels.append(label(text,"caption"))
            stat.addWidget(self.count_labels[-1])
            cards.addLayout(stat,1)
        view.addWidget(metrics)
        view.addSpacing(17)
        self.hint=SmallText("","muted")
        self.position=label("","caption")
        view.addLayout(row((self.hint,1),self.position))
        view.addSpacing(9)
        self.bar=QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        view.addWidget(self.bar)
        view.addSpacing(8)
        self.notice=button("","notice")
        self.notice.setFixedHeight(27)
        self.notice.clicked.connect(self.show_notices)
        self.notice.hide()
        view.addWidget(self.notice)
        self.pages=QStackedWidget()
        self.pages.setMinimumHeight(60)
        self.pages.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Ignored)
        view.addWidget(self.pages,1)
        self.empty=QWidget()
        col=QVBoxLayout(self.empty)
        col.setContentsMargins(9,10,9,10)
        col.addStretch(1)
        self.hero=hero=label("")
        hero.setPixmap(mark(96,True))
        col.addWidget(hero,0,Qt.AlignHCenter)
        col.addSpacing(12)
        self.placeholder=label("从一篇文章开始","subheading")
        col.addWidget(self.placeholder,0,Qt.AlignHCenter)
        col.addSpacing(3)
        self.tip=label("","muted",True)
        self.tip.setAlignment(Qt.AlignHCenter|Qt.AlignVCenter)
        col.addWidget(self.tip)
        col.addStretch(1)
        self.pages.addWidget(self.empty)
        self.list=QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.itemDoubleClicked.connect(self.show_article)
        self.pages.addWidget(self.list)
        view.addWidget(frame("line"))
        view.addSpacing(11)
        self.foot=label("","caption",True)
        self.foot.setMinimumHeight(35)
        self.foot.setMaximumHeight(64)
        view.addWidget(self.foot)
        self.actions=QWidget()
        self.do_retry=button("只重试失败")
        self.do_resume=button("继续未完成","primary")
        self.do_resume.setMinimumHeight(38)
        self.do_retry.clicked.connect(lambda:self.retry_last("retry"))
        self.do_resume.clicked.connect(lambda:self.retry_last("continue"))
        actions=row((self.do_retry,1),(self.do_resume,1),gap=8)
        actions.setContentsMargins(0,6,0,1)
        self.actions.setLayout(actions)
        self.actions.hide()
        view.addWidget(self.actions)
        view.addSpacing(11)
        self.open_dir=button("结果文件夹",None,"folder")
        self.open_book=button("统计报告",None,"sheet")
        self.open_index=button("本批文章目录")
        self.open_index.setToolTip("仅查看右侧这次任务生成的结果")
        for b in (self.open_dir,self.open_book,self.open_index):
            b.setMinimumHeight(38)
            b.setStyleSheet("padding:4px 7px")
        self.open_dir.clicked.connect(lambda:open_file(self.result_root,self))
        self.open_book.clicked.connect(lambda:open_file(self.book_path,self))
        self.open_index.clicked.connect(lambda:open_file(self.index_path,self))
        view.addLayout(row((self.open_dir,11),(self.open_index,9),(self.open_book,10),gap=8))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,"right_layout") and hasattr(self,"hero"):
            self.adapt_size()

    def adapt_size(self):
        self.tagline.setVisible(self.width()>=972)
        compact=self.height()<752 or self.width()<900
        if self.compact==compact:
            return
        self.compact=compact
        self.banner.setFixedHeight(56 if compact else 70)
        self.center.setContentsMargins(*( (12,10,12,11) if compact else (22,19,22,21) ))
        self.center.setSpacing(12 if compact else 18)
        self.left_layout.setContentsMargins(*( (15,10,15,12) if compact else (22,18,22,20) ))
        self.right_layout.setContentsMargins(*( (14,10,14,12) if compact else (21,19,21,20) ))
        self.left_layout.setSpacing(7 if compact else 10)
        self.form_title.setVisible(not compact)
        self.save_label.setVisible(not compact)
        self.hero.setVisible(not compact)
        self.start.setFixedHeight(40 if compact else 46)
        self.enqueue.setFixedHeight(self.start.height())
        self.foot.setMaximumHeight(48 if compact else 64)
        if not self.keywords.text().strip():
            self.key_toggle.setChecked(not compact)
        self.toggle_keywords()

    def toggle_keywords(self,*args):
        # Never hide a live filter, including when the window is resized.
        active=bool(self.keywords.text().strip())
        expanded=active or self.key_toggle.isChecked()
        self.word_controls.setVisible(expanded)
        self.all_words.setVisible(expanded)
        self.key_toggle.setText("关键词" if active else "关键词 －" if expanded else "＋ 添加关键词")
        self.key_toggle.setEnabled(not active)
        self.key_toggle.setToolTip("输入关键词后会保持展开" if active else "收起关键词" if expanded else "展开关键词筛选")
        self.key_note.setText("已启用" if active else "选填" if expanded else "不限关键词")

    def keyword_changed(self,*args):
        if self.keywords.text().strip():
            self.key_toggle.setChecked(True)
        self.toggle_keywords()
        self.update_summary()

    def select_output(self,index):
        if self.isVisible():
            # QScrollArea recalculates its range after the selected panel is laid out.
            self.output_jump.start()
        if index==int(self.table_mode):
            return
        if not index:
            self.set_fields(())
            return
        missing=unavailable_fields(self.old_reader) if self.mode=="local" else set()
        keys=tuple(k for k in self.last_fields if k not in missing) or tuple(k for k in TRIO if k not in missing)
        self.set_fields(keys)

    def quick_fields_changed(self,*args):
        # Changing the six shortcuts must retain the other columns of a template.
        selected=set(self.field_keys)-self.common_fields.keys()
        selected.update(k for k,c in self.common_fields.items() if c.isChecked())
        self.set_fields(tuple(k for k in SPECS if k in selected),allow_empty=True)

    def edit_output(self):
        self.output_jump.stop()
        if self.job or not self.isVisible(): return
        self.scroll.ensureWidgetVisible(self.output_modes,0,18)
        self.outputs.checkedButton().setFocus(Qt.OtherFocusReason)
        self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum())

    def show_notices(self):
        box=QMessageBox(QMessageBox.Information,"任务提示","",QMessageBox.Ok,self)
        box.setTextFormat(Qt.PlainText)
        box.setTextInteractionFlags(Qt.TextSelectableByMouse|Qt.TextSelectableByKeyboard)
        box.setText("\n\n".join(self.notices[:5]))
        if len(self.notices)>5:
            box.setDetailedText("\n\n".join(self.notices))
        box.exec()

    def add_notice(self,text):
        if text and text not in self.notices:
            self.notices.append(text)
            self.notice.setText(f"任务提示 {len(self.notices)} 条　·　点击查看")
            self.notice.setToolTip("\n".join(self.notices[-3:]))
            self.notice.show()

    def location_changed(self,*args):
        self.tasks.setText("任务中心")
        self.tasks.setToolTip("查看此保存位置的任务")
        self.queue_timer.start()
        self.buttons()

    def refresh_queue(self):
        self.queue_timer.stop()
        try:
            base=self.dest()
            n=queue_count(base)
        except ERRORS:
            self.tasks.setText("任务中心")
            self.tasks.setToolTip("请检查保存目录，暂时无法读取排队数量。")
            return
        self.tasks.setText(f"任务中心（{n}）" if n else "任务中心")
        self.tasks.setToolTip(f"待运行 {n} 个　·　{base}")

    def update_summary(self,cfg=None):
        if not hasattr(self,"snapshot"): return
        if not cfg and self.job: cfg=self.current_cfg
        mode=cfg.mode if cfg else self.mode
        keys=cfg.fields if cfg else self.field_keys
        custom=bool(keys) if cfg else self.table_mode
        formats=cfg.formats if cfg else tuple(k for k,c in self.formats.items() if c.isChecked())
        excel=cfg.excel if cfg else self.excel.isChecked()
        images=cfg.images if cfg else self.images.isEnabled() and self.images.isChecked()
        quick=cfg.list_only if cfg else not self.quick.isHidden() and self.quick.isChecked()
        back=cfg.background if cfg else self.bg.isChecked()
        legacy=cfg.resume if cfg else self.resume.isEnabled() and self.resume.isChecked()
        if custom:
            output=(f"仅导出表格 · {len(keys)} 列　"+labels(keys)) if keys else "请选择至少一个表格字段"
        elif formats:
            kinds=["Markdown" if k=="md" else k.upper() for k in formats]
            output="保存文章和数据　"+"、".join(kinds+(["Excel"] if excel else [])+(["配图"] if images else []))
        else:
            output="仅 Excel 统计 · 完整报表" if excel else "请至少选择一种保存内容"
        context=[]
        if cfg:
            context.append(cfg.expected_account or {"account":"整个公众号","web":"公开链接","local":"本地存档","wechat":"微信单篇"}[mode])
            context.append(cfg.scope.replace("（含首尾）",""))
        else:
            period=self.period.currentText()
            if period in ("指定日期","指定一天"):
                first=self.start_day.date().toPython()
                last=self.end_day.date().toPython() if period=="指定日期" else first
                period=str(first) if first==last else f"{first} 至 {last}"
            context.append(period)
        if mode=="account":
            context.append("后台读取已开启" if back else "前台读取")
        elif not cfg:
            context.append({"local":"本地整理","wechat":"微信单篇","web":"公开链接"}[mode])
        if custom and keys:
            context.append("表格含正文" if "body" in keys else "不保存正文")
        if quick: context.append("只读列表")
        if legacy: context.append("旧版续传")
        words=cfg.criteria.keywords if cfg else self.keywords.text()
        if words.strip(): context.append("关键词 "+words.strip())
        self.output_line.setText(output)
        self.scope_line.setText("  ·  ".join(context))
        self.snapshot.setToolTip(output+"\n"+self.scope_line.full_text)

    @property
    def mode(self):
        return self.modes[self.tabs.checkedId()]

    def switch_mode(self,*args):
        mode=self.mode
        missing=unavailable_fields(self.old_reader) if mode=="local" and self.old_reader else set()
        if mode=="local" and self.old_reader and not self.options:
            self.field_keys=tuple(k for k in self.field_keys if k not in missing) or tuple(k for k in TRIO if k not in missing)
            self.table_mode=True
        self.sync_shortcuts(missing)
        if self.last_mode!=mode and not self.period_edited:
            self.period.setCurrentText("近一周" if mode=="account" else "全部时间")
        self.last_mode=mode
        client=mode in ("account","wechat")
        chosen=client and self.active.isChecked()
        self.bg.setVisible(mode=="account")
        self.related.setVisible(mode=="web")
        self.buttons()
        self.active.setVisible(client)
        self.inputs.setCurrentIndex(2 if mode=="local" else 1 if mode=="web" else 3 if chosen else 0)
        self.inputs.setFixedHeight(66 if mode=="web" else 39)
        self.url.setEnabled(not chosen)
        if chosen:
            self.url.setPlaceholderText("将读取微信阅读窗口中的公开页面")
        else:
            self.url.setPlaceholderText("粘贴该公众号任意一篇文章的链接" if mode=="account" else "粘贴要保存的微信文章链接")
        self.src_label.setText("已保存的微信网页" if mode=="local" else "文章来源" if chosen else "文章链接")
        self.explain.setText({
            "account":("后台读取会收起所在窗口。排队请先取消当前页并粘贴链接。" if chosen else
                       "保持电脑微信登录，可按发布日期查找同一公众号的公开文章。"),
            "wechat":"仅保存选中的文章。排队请先取消当前页并粘贴链接。" if chosen else "仅保存指定的一篇文章。请保持电脑微信登录。",
            "web":"无需微信登录。只读取可直接访问的链接，遇到验证会停止。",
            "local":"可选网页存档，也可选以前的结果文件夹，离线重新导出字段。"}[mode])
        if self.mode=="local" and self.old_reader:
            self.explain.setText("旧结果缺少「文章目录.html」，无法重导阅读量。请选择完整的结果目录。" if
                                 "read" in unavailable_fields(self.old_reader) else "仅重导原分析页收录的文章，沿用保存时的阅读量。")
        if not self.job and not self.last:
            self.reset_view()

    def dates_for_request(self):
        name=self.period.currentText()
        if name=="指定一天":
            return (self.start_day.date().toPython(),)*2
        return period(name,now().date(),self.start_day.date().toPython(),self.end_day.date().toPython())

    def select_period(self,*args):
        self.period_edited=True

    def update_dates(self,*args):
        name=self.period.currentText()
        custom=name in ("指定日期","指定一天")
        self.date_picker.setVisible(custom)
        self.date_sep.setVisible(name=="指定日期")
        self.end_day.setVisible(name=="指定日期")
        if custom:
            self.dates.setText("按发布日期筛选，含首尾" if name=="指定日期" else "按北京时间自然日筛选")
        else:
            start,end=self.dates_for_request()
            self.dates.setText("以可读取的公开历史为限" if not start else str(start) if start==end else f"{start}  至  {end}")

        self.buttons()

    def buttons(self,*args):
        if not hasattr(self,"start"): return
        custom=self.table_mode
        archive=self.mode=="local" and bool(self.old_reader)
        self.outputs.button(0).setEnabled(not archive)
        self.outputs.button(0).setToolTip("旧结果仅支持重新导出表格。" if archive else "保存单篇文件或完整统计报告")
        self.outputs.button(int(custom)).setChecked(True)
        self.article_formats.setVisible(not custom)
        self.field_panel.setVisible(custom)
        if custom:
            extra=[k for k in self.field_keys if k not in self.common_fields]
            self.field_names.setText(f"已选 {len(self.field_keys)} 列"+(f" · 另含 {labels(extra)}" if extra else ""))
            if not self.field_keys:
                self.field_hint.setText("请至少勾选一列。可以在「全部字段与模板」中恢复预设。")
            elif "body" in self.field_keys:
                self.field_hint.setText("正文写入 Excel 和离线表格，不另存单篇或配图。")
            elif archive or self.mode=="local":
                self.field_hint.setText("从本地资料导出 Excel 和离线表格，不另存正文。")
            elif not set(self.field_keys)<=LIST_FIELDS:
                self.field_hint.setText("逐篇读取原文。仅生成 Excel 和离线表格，不保存正文。")
            else:
                self.field_hint.setText("生成 Excel 和离线表格，不保存正文或配图。")
        save=not custom and any(ch.isChecked() for ch in self.formats.values())
        can_list=self.mode=="account" and not save and (bool(self.field_keys) and set(self.field_keys)<=LIST_FIELDS if custom else self.excel.isChecked())
        self.quick.setVisible(can_list)
        listing=can_list and self.quick.isChecked()
        self.images.setVisible(not can_list and not custom)
        self.images.setEnabled(not custom and any(self.formats[k].isChecked() for k in ("html","md","pdf")))
        legacy=self.mode=="account" and save
        self.advanced.setVisible(legacy and not self.resume.isChecked())
        self.advanced.setText("收起高级选项" if self.advanced.isChecked() else "高级选项")
        self.resume_box.setVisible(legacy and (self.advanced.isChecked() or self.resume.isChecked()))
        self.resume.setEnabled(legacy)
        if listing and self.search_in.isEnabled():
            self.before_listing=self.search_in.currentIndex()
            self.search_in.setCurrentIndex(1)
        elif not listing and not self.search_in.isEnabled() and hasattr(self,"before_listing"):
            self.search_in.setCurrentIndex(self.before_listing)
        self.search_in.setEnabled(not listing)
        self.update_summary()
        if self.job: return
        if not self.last and hasattr(self,"foot"):
            self.idle_note()
        restore=bool(self.last and self.last.get("can_continue"))
        if self.start.property("secondary")!=restore:
            self.start.setProperty("secondary",restore)
            refresh(self.start)
        chosen=self.mode in ("account","wechat") and self.active.isChecked()
        ready=bool(self.paths if self.mode=="local" else self.web_urls.toPlainText().strip() if self.mode=="web" else
                   chosen or self.url.text().strip())
        valid=bool(self.field_keys) if custom else save or self.excel.isChecked()
        dates_ok=self.period.currentText()!="指定日期" or self.start_day.date()<=self.end_day.date()
        reason=("请选择至少一列" if custom else "请选择保存内容") if not valid else (
                "请检查日期范围" if not dates_ok else "请选择保存位置" if not self.destination.text().strip() else
                ("请先选择本地文件" if self.mode=="local" else "请先填写文章链接") if not ready else "")
        title=("按当前条件新建任务" if restore else
               ("导出所选字段" if self.mode=="local" else "采集并导出") if custom else
               "开始下载" if save else "统计列表" if listing else "开始统计")
        self.start.setText("  "+(title if restore else reason or title))
        self.start.setToolTip(reason or ("创建独立任务，右侧原任务仍可在任务中心继续。" if restore else self.output_line.full_text))
        self.start.setEnabled(not reason)
        self.start.setIcon(icon("download" if save else "sheet","#247669" if restore else "#FFFFFF"))
        why=("排队需要固定来源，请取消「使用电脑微信当前页」并粘贴文章链接。" if chosen else
             "旧版续传只能单独启动。" if legacy and self.resume.isChecked() else reason)
        self.enqueue.setEnabled(not why)
        self.enqueue.setToolTip(why or "保存本次条件，再到「任务中心」按顺序运行。")
        self.enqueue.setAccessibleDescription(self.enqueue.toolTip())

    def idle_note(self,cfg=None):
        quick=cfg.list_only if cfg else self.quick.isChecked() and not self.quick.isHidden()
        self.export_keys=cfg.fields if cfg else self.field_keys
        custom=bool(self.export_keys) if cfg else self.table_mode
        self.analysis="txt" in cfg.formats if cfg else not custom and self.txt.isChecked()
        self.count_labels[2].setText("已整理" if custom else "已保存")
        if custom:
            self.count_labels[3].setText("阅读量未知" if "read" in self.export_keys else "有编辑署名" if "editor" in self.export_keys else "筛去")
            self.count_labels[3].setToolTip("")
            self.open_index.setText("本批内容分析")
            self.open_book.setText("Excel 明细")
            self.foot.setText("只读取公众号列表，阅读量可能有延迟。" if quick else
                              "按原存档整理，不访问微信，不改动旧文件。" if self.mode=="local" else
                              "为提取署名，仍需逐篇读取。阅读量和署名缺失时标为未知。" if "editor" in self.export_keys else
                              "只导出勾选的列。缺失信息标为未知。")
            self.tip.setText("每篇一行，Excel 和离线表格使用相同的列。\n"+("包含正文文字，不另存单篇文件。" if "body" in self.export_keys else "本次不保存正文。"))
            return
        self.count_labels[3].setText("有编辑署名" if self.analysis else "10万+")
        self.count_labels[3].setToolTip("有编辑或责任编辑署名且已保存正文的文章篇数" if self.analysis else "已确认达到 10 万阅读的文章篇数")
        self.open_index.setText("本批内容分析" if self.analysis else "本批文章目录")
        self.open_book.setText("Excel 明细" if self.analysis else "统计报告")
        self.foot.setText("列表中的阅读量可能有延迟，不含原文链接。关闭“只读列表”可逐篇核对。" if quick else
                          "仅保留文章公开署名。没有标明编辑的文章也会保存，可单独查看。" if self.analysis else
                          "未显示的阅读量标为“未知”。按文章链接去重，已保存的文件不会被覆盖。")
        if quick:
            self.tip.setText("仅读取标题、日期、阅读量和赞，结果保存为 Excel。")
        elif self.analysis:
            self.tip.setText("在「本批内容分析」中对照编辑、阅读量和正文。\n只要几列数据，可选左侧「仅导出表格」。")
        else:
            self.tip.setText("找到的文章会列在这里\n下载后可双击文章标题打开本地文件")

    def dest(self):
        value=self.destination.text().strip().strip('"')
        if not value:
            raise ValueError("请选择保存文件夹。")
        return Path(value).expanduser().resolve()

    def remember_folder(self):
        if self.options or self.job: return
        try:
            folder=self.dest()
            if folder.is_dir(): self.settings.setValue("folder",str(folder))
        except ERRORS: pass

    def output_dir(self):
        try:
            current=self.dest()
        except (ValueError,OSError):
            current=default_output()
        path=QFileDialog.getExistingDirectory(self,"选择保存文件夹",str(current if current.exists() else current.parent))
        if path:
            self.destination.setText(str(Path(path)))
            self.destination.setCursorPosition(0)
            self.remember_folder()

    def choose_files(self):
        paths,_=QFileDialog.getOpenFileNames(self,"选择已保存的微信网页","","网页文件 (*.mhtml *.mht *.html *.htm)")
        if paths:
            self.set_files(paths)

    def choose_dir(self):
        folder=QFileDialog.getExistingDirectory(self,"选择含「内容分析.html」的结果文件夹或微信网页文件夹")
        if folder:
            self.set_files([folder])

    def set_files(self,paths):
        if len(paths)==1 and not self.options:
            candidate=reader_path(paths)
            if candidate:
                try:
                    with candidate.open("rb") as f:
                        is_table=b'name="shiye-view" content="fields"' in f.read(4096)
                except OSError:
                    is_table=False
                if is_table:
                    QMessageBox.information(self,"这是一张自选字段表","直接打开这份「内容分析.html」，点「自选字段」即可重新导出已保留的列。若要增加未保存的列，请选择包含正文的原结果文件夹。")
                    return
        self.paths=tuple(Path(p) for p in paths)
        self.local_text.setText(str(self.paths[0]) if len(paths)==1 else f"已选 {len(paths)} 个网页文件")
        self.local_text.setToolTip("\n".join(str(p) for p in self.paths[:10]))
        self.old_reader=reader_path(self.paths)
        if self.old_reader and not self.options:
            self.set_fields(self.field_keys or TRIO)
        if self.mode=="local":
            self.switch_mode()

    def choose_fields(self):
        from field_picker import FieldPicker
        previous=str(self.settings.value("exportColumns130","")).split(",")
        default=tuple(k for k in SPECS if k in previous)
        missing=unavailable_fields(self.old_reader) if self.mode=="local" else set()
        picker=FieldPicker(self,self.field_keys or default or TRIO,missing)
        if picker.exec()==QDialog.Accepted:
            self.set_fields(picker.keys())
        picker.deleteLater()

    def sync_shortcuts(self,missing):
        for k,c in self.common_fields.items():
            c.blockSignals(True)
            c.setChecked(k in self.field_keys)
            c.setEnabled(k not in missing)
            c.setToolTip("这份旧结果中没有保存该字段。" if k in missing else SPECS[k][1])
            c.blockSignals(False)

    def set_fields(self,keys,*,allow_empty=False):
        self.field_keys=validate_fields(keys) if keys else ()
        self.table_mode=bool(self.field_keys) or allow_empty
        if self.field_keys:
            self.last_fields=self.field_keys
        self.sync_shortcuts(unavailable_fields(self.old_reader) if self.mode=="local" else set())
        if not set(keys)<=LIST_FIELDS:
            self.quick.setChecked(False)
        self.buttons()

    def open_library(self):
        try:
            folder=self.dest()
            folder.mkdir(exist_ok=True,parents=True)
            open_file(folder,self)
        except (ValueError,OSError) as exc:
            QMessageBox.information(self,"请检查保存位置",str(exc))

    def open_center(self):
        if self.job: return
        try:
            base=self.dest()
            dialog=TaskCenter(self,base)
            dialog.exec()
            choice=dialog.choice
            dialog.deleteLater()
            self.refresh_queue()
            if choice: self.start_saved(base,*choice)
        except ERRORS as e:
            QMessageBox.information(self,"无法打开任务中心",str(e))

    def open_insights(self):
        from manager import Library
        try:
            dialog=Library(self,self.dest())
            dialog.exec()
            dialog.deleteLater()
        except ERRORS as e:
            QMessageBox.information(self,"无法打开文章库",str(e))

    def add_to_queue(self):
        if self.job: return
        try:
            cfg=self.request()
            with Store(cfg.output) as store:
                store.create(cfg,queued=True)
                n=len(store.queue())
            if not self.options: self.settings.setValue("folder",str(cfg.output))
            self.refresh_queue()
            if self.last and self.last.get("can_continue"):
                self.add_notice(f"已加入队列，现有 {n} 个待运行任务。右侧仍为原任务的进度。")
            else:
                self.set_pill("已加入队列")
                self.hint.setText(f"共 {n} 个待运行任务，请在「任务中心」启动")
                self.foot.setText("可更换文章链接和筛选条件继续加入。点击右上方「任务中心」按加入顺序运行。")
        except ERRORS as e:
            QMessageBox.information(self,"未加入队列",str(e))

    def retry_last(self,action):
        if self.job or not self.last or not self.last.get("task_id") or not self.current_cfg: return
        self.start_saved(self.current_cfg.output,action,[self.last["task_id"]],self.current_cfg.reopen_current)

    def start_saved(self,base,action,ids,reopen=False):
        if self.job or self.waiting_close: return
        self.queue_errors=False
        self.queue_total=len(ids) if action=="queue" else 0
        self.queue_pos=0
        self.queue_ids=list(ids)
        self.next_saved(base,action,reopen)

    def next_saved(self,base,action,reopen=False):
        try:
            if not self.queue_ids: raise ValueError("此保存位置没有待运行任务。")
            key=self.queue_ids.pop(0)
            if not database(base).is_file(): raise ValueError("找不到原来的「拾页记录」，请先检查保存位置。")
            with Store(base) as store:
                cfg=store.config(key,action)
                if reopen:
                    from dataclasses import replace
                    cfg=replace(cfg,reopen_current=True)
                cfg.validate()
            self.queue_pos+=1
            self.start_config(cfg)
        except ERRORS as exc:
            self.queue_errors=True
            self.queue_ids.clear()
            self.last=dict(type="end",status="未完成",ok=False,fatal=str(exc),queue_stop=True,warnings=[])
            self.set_pill("未启动",True)
            self.hint.setText("任务未启动")
            self.foot.setText(str(exc))
            self.tasks.setEnabled(True)
            self.form.setEnabled(True)
            self.footer.setEnabled(True)
            self.refresh_queue()
            self.start.setProperty("stopping",False)
            refresh(self.start)
            self.buttons()
            if self.options and getattr(self.options,"exit_when_done",False):
                QTimer.singleShot(250,self.close)
            else: QMessageBox.information(self,"请检查任务",str(exc))

    def request(self):
        if self.table_mode and not self.field_keys:
            raise ValueError("请至少选择一个导出字段。")
        current=self.mode in ("account","wechat") and self.active.isChecked()
        raw=self.web_urls.toPlainText() if self.mode=="web" else self.url.text()
        links=() if self.mode=="local" or current else tuple(split_urls(raw))
        start,end=self.dates_for_request()
        if self.mode=="web" and raw.count("http")>len(links):
            from articles import normalize_url
            import re
            urls=re.findall(r'https?://[^\s<>"，。；【】「」（）]+',raw)
            if any(not normalize_url(u.rstrip(").,;!?]"),allow_album=True) for u in urls):
                raise ValueError("包含不支持的地址。请使用 mp.weixin.qq.com 的公开文章或合集链接。")
        c=Config(mode=self.mode,output=self.dest(),criteria=Criteria(start,end,self.keywords.text().strip(),
                 self.search_in.currentIndex()==1,self.all_words.isChecked(),self.search_in.currentIndex()==2),links=links,
                 paths=self.paths if self.mode=="local" else (),active=current,
                 formats=() if self.field_keys else tuple(name for name,ch in self.formats.items() if ch.isChecked()),
                 fields=self.field_keys,excel=bool(self.field_keys) or self.excel.isChecked(),
                 images=self.images.isEnabled() and self.images.isChecked(),background=self.bg.isChecked(),
                 related=self.mode=="web" and self.related.isChecked(),
                 resume=self.mode=="account" and self.resume.isEnabled() and self.resume.isChecked(),
                 expected_account=(getattr(self.options, "account_name", "") or "").strip(),
                 selected_window=getattr(self.options, "reader_window", 0),
                 list_only=self.mode=="account" and self.quick.isChecked() and not self.quick.isHidden())
        if c.mode=="local" and self.old_reader and not c.fields:
            raise ValueError("请选择「自选字段」导出旧结果。需要处理单篇网页时，请改选「文章」子文件夹。")
        c.validate()
        return c

    def set_pill(self,text,alert=False):
        self.pill.setText(text)
        self.pill.setProperty("alert",bool(alert))
        refresh(self.pill)

    def reset_view(self):
        self.actions.hide()
        self.notices.clear()
        self.notice.hide()
        self.list.clear()
        self.pages.setCurrentIndex(0)
        self.tally=[0,0,0,0]
        for control in self.count_labels: control.setToolTip("")
        self.count_labels[0].setText("已检查")
        self.count_labels[1].setText("符合条件")
        self.count_labels[1].setToolTip("")
        self.ui_count=0
        self.total=0
        self.last=None
        self.result_root=None
        self.index_path=None
        self.book_path=None
        self.bar.setRange(0,100)
        self.bar.setValue(0)
        self.set_pill("等待开始")
        self.foot.setToolTip("")
        for amount in self.counts:
            amount.setText("—")
        self.position.setText("")
        self.hint.setText("任务进度")
        self.placeholder.setText("选择已保存的网页" if self.mode=="local" else
                                 "选择公开文章" if self.mode=="web" else
                                 "从微信当前页开始" if self.active.isChecked() else "从一篇文章开始")
        self.idle_note()
        for b in (self.open_dir,self.open_index,self.open_book):
            b.setEnabled(False)

    def draw_numbers(self):
        for amount,num in zip(self.counts,self.tally):
            amount.setText(str(num))

    def run_or_stop(self):
        if self.job:
            self.queue_ids.clear()
            self.job.stop.set()
            self.start.setEnabled(False)
            self.start.setText("  正在停止…")
            self.hint.setText("正在导出已取得的字段" if self.export_keys else "保留已下载的文件，正在结束当前任务")
            return
        try:
            cfg=self.request()
        except (ValueError,OSError) as exc:
            QMessageBox.information(self,"请检查下载条件",str(exc))
            return
        self.queue_errors=False
        self.queue_total=0
        self.start_config(cfg)

    def start_config(self,cfg):
        if self.job or self.waiting_close: return
        self.reset_view()
        self.current_cfg=cfg
        self.idle_note(cfg)
        if not self.options:
            self.settings.setValue("folder",str(cfg.output))
            if cfg.fields:
                self.settings.setValue("exportColumns130",",".join(cfg.fields))
        if cfg.mode!="account":
            self.draw_numbers()
        if cfg.task_id and self.destination.text()!=str(cfg.output):
            self.destination.setText(str(cfg.output))
            self.destination.setCursorPosition(0)
        self.update_summary(cfg)
        self.form.setEnabled(False)
        self.footer.setEnabled(False)
        self.start.setProperty("secondary",False)
        self.start.setToolTip("请等待本轮结果写完后再退出。")
        self.tasks.setEnabled(False)
        self.enqueue.setEnabled(False)
        self.start.setEnabled(True)
        self.start.setText("  暂停队列" if self.queue_total else "  停止任务" if cfg.resume else "  暂停任务")
        self.start.setIcon(icon("stop","#FFFFFF"))
        self.start.setProperty("stopping",True)
        refresh(self.start)
        self.set_pill(f"队列 {self.queue_pos}/{self.queue_total}" if self.queue_total else
                      "重试失败" if cfg.task_action=="retry" else "正在续传" if cfg.task_action=="continue" else "进行中")
        self.placeholder.setText("正在查找文章")
        self.tip.setText("启动时微信会短暂出现。进入后台后可以继续聊天或使用其他软件。" if cfg.mode=="account" and cfg.background else
                         "请保持电脑微信登录，暂时不要切换它的阅读页。" if cfg.mode in ("account","wechat") else "正在检查来源和筛选条件。")
        self.hint.setText("正在启动")
        self.foot.setText("旧版续传沿用已保存文章。" if cfg.resume else
                          "按原任务条件处理，已完成的文章会保留。" if cfg.task_id else
                          "自动保存逐篇进度。需要中断时点「暂停任务」，稍后可在任务中心继续。")
        self.bar.setRange(0,0)
        self.job=Task(cfg,self)
        self.job.event.connect(self.activity)
        self.job.finished.connect(self.job_done)
        self.job.start()

    def add_item(self,data):
        self.pages.setCurrentIndex(1)
        if self.list.count()>=250:
            old=self.list.takeItem(0)
            del old
        item=QListWidgetItem()
        item.setSizeHint(QSize(0,57))
        item.setData(Qt.UserRole,data)
        self.list.addItem(item)
        widget=ResultWidget(data)
        self.list.setItemWidget(item,widget)
        self.list.scrollToBottom()

    def show_article(self,item):
        data=item.data(Qt.UserRole)
        files=data.get("files",{})
        if self.result_root and files:
            name=files.get("html") or files.get("pdf") or files.get("md") or files.get("txt")
            open_file(self.result_root/name,self)
        else:
            QMessageBox.information(self,"文章信息","\n".join(x for x in [data.get("title",""),data.get("text",""),
                                   data.get("published",""),data.get("state",""),data.get("note","")] if x))

    def activity(self,data):
        from articles import threshold
        kind=data["type"]
        if kind=="folder":
            self.result_root=Path(data["path"])
            self.open_dir.setEnabled(True)
        elif kind=="status":
            self.hint.setText(data["text"])
            if data.get("stage")=="history":
                self.placeholder.setText(f'已找到 {data["candidates"]:,} 篇候选文章')
                self.hint.setText("正在翻阅「"+data["account"]+"」")
                self.position.setText("已到 "+data["edge"] if data.get("edge") else "")
                self.tip.setText("确认日期范围、展开多篇推送后，再按条件筛选。\n上方数字会在核对文章时更新。")
            elif data["text"].startswith("后台阅读已启动"):
                self.set_pill("后台下载中")
                self.tip.setText("可以继续使用微信主窗口和其他软件。请保持微信登录和桌面解锁。")
        elif kind=="plan":
            self.total=data["total"]
            self.bar.setRange(0,max(1,self.total))
            self.bar.setValue(0)
            self.position.setText(f"0 / {self.total}")
            self.hint.setText("正在核对文章")
            self.tip.setText("整理完成后可以打开离线表格或 Excel 明细。" if self.export_keys else
                             "完成后可在内容分析中检索正文和编辑署名。" if self.analysis else "完成后可在文章目录和统计报告中查看结果。")
            self.foot.setText("　".join(x for x in (data.get("account"),data.get("boundary")) if x))
            self.placeholder.setText("已找到 "+str(self.total)+" 篇候选文章")
        elif kind=="growth":
            self.total=max(self.total,data["total"])
            self.bar.setRange(0,max(1,self.total))
            self.bar.setValue(self.tally[0])
            self.position.setText(f"{self.tally[0]} / {self.total}")
            self.hint.setText(data["text"])
        elif kind=="progress":
            self.hint.setText(data["title"])
        elif kind=="list_progress":
            self.tally=[data["scanned"],data["matched"],data["matched"] if self.export_keys else 0,
                        data.get("unknown",0) if "read" in self.export_keys else data.get("filtered",0) if self.export_keys else data["high"]]
            self.bar.setValue(data["scanned"])
            self.position.setText(f'{data["scanned"]} / {self.total}')
            self.hint.setText("正在汇总公众号列表")
            self.placeholder.setText(f'已统计 {data["matched"]} 条')
            self.tip.setText("只读列表。完整明细会写入 Excel，不含原文链接。")
            self.draw_numbers()
        elif kind in ("result","warning","skip"):
            if kind=="result":
                self.tally[1]+=1
                self.tally[2]+=int(bool(self.export_keys) or data["saved"])
                if self.export_keys:
                    self.tally[3]+=int(data["read"]=="未知" if "read" in self.export_keys else "editor" in self.export_keys and bool(data.get("editor")))
                else:
                    self.tally[3]+=int(bool(data.get("has_text") and data.get("editor")) if self.analysis else threshold(data["read"])=="是")
            if kind!="warning" or data.get("checked"):
                self.tally[0]+=1
                self.bar.setValue(self.tally[0])
                self.position.setText(str(self.tally[0])+" / "+str(self.total))
            if kind=="warning" and not data.get("title"):
                self.add_notice(data.get("text"))
            elif kind!="skip":
                self.add_item(dict(data,analysis=self.analysis,fields=self.export_keys))
            self.draw_numbers()
        elif kind=="end":
            self.last=data
            if data.get("ok"):
                self.list.scrollToTop()
            self.set_pill(data["status"],not data["ok"])
            self.tally=[data.get(k,0) for k in ("scanned","total","saved","editors" if self.analysis else "high")]
            if self.export_keys:
                self.count_labels[2].setText("已导出")
                self.tally[2]=data.get("exported",0)
                self.tally[3]=data.get("unknown" if "read" in self.export_keys else "editors" if "editor" in self.export_keys else "filtered",0)
            if data.get("list_supplement"):
                self.count_labels[1].setText("列表候选")
                self.count_labels[1].setToolTip(f'符合条件 {data["total"]} 篇，含列表补记 {data["list_supplement"]} 篇。补记不计入已保存。')
                self.tally[1]=data["planned"]
            partial=bool(data.get("has_manifest") and (data.get("failed") or data.get("pending")))
            if partial:
                for control,name,tooltip in zip(self.count_labels,("已检查","已完成","失败","待处理"),(
                        "包含成功、失败及已跳过的条目","达到本次导出要求的条目，不含列表补记",
                        "已经尝试但没有完成的条目","尚未处理或中途暂停的条目")):
                    control.setText(name)
                    control.setToolTip(tooltip)
                self.tally=[data.get(k,0) for k in ("scanned","completed_items","failed","pending")]
            self.draw_numbers()
            self.total=data.get("planned",self.total)
            self.bar.setRange(0,max(1,self.total))
            self.bar.setValue(max(self.total,1) if data["ok"] else min(self.total,self.tally[0]))
            self.position.setText(f'{self.tally[0]} / {self.total}' if self.total else "")
            self.hint.setText(data.get("fatal") or data.get("account","") + "  ·  "+data["status"])
            details=data.get("fatal") or data.get("boundary","")
            info=[]
            if data.get("action") in ("continue","retry"):
                info.append(f'本轮处理 {data.get("attempted",0)} 条')
            if self.export_keys:
                exported=data.get("exported",0)
                info.append(f'已导出 {exported} 行')
                if data.get("list_supplement"):
                    info.append(f'逐篇取得 {max(0,exported-data["list_supplement"])} 行，另 {data["list_supplement"]} 行仅有列表信息')
                else:
                    info.append(f'{len(self.export_keys)} 列')
                if "body" not in self.export_keys:
                    info.append("未保存正文")
            if self.analysis:
                info.append(f'可检索正文 {data.get("texts",0)} 篇')
            if partial and not self.export_keys and data.get("list_supplement"):
                info.append(f'列表补记 {data["list_supplement"]} 条')
            if not partial and data.get("failed"):
                info.append(f'失败 {data["failed"]} 篇')
            elif not partial and data.get("gaps"):
                info.append(f'正文未取得 {data["gaps"]} 篇')
            if not partial and data.get("pending"):
                info.append(f'未尝试 {data["pending"]} 篇')
            if data.get("filtered"):
                info.append(f'已筛去 {data["filtered"]} 篇')
            if data.get("recovered"):
                info.append(f'已续传 {data["recovered"]} 篇')
            if not self.analysis and (not self.export_keys or "read" in self.export_keys) and data.get("unknown"):
                info.append(f'阅读量未知 {data["unknown"]} 篇')
            if data.get("images"):
                info.append(f'配图 {data["images"]} / {data["wanted"]}')
            if data.get("focus_returns") and not data.get("fatal"):
                info.append(f'已交还前台 {data["focus_returns"]} 次')
            if data.get("warnings") and not (data.get("failed") or data.get("pending")):
                info.append("请查看未完成事项" if data.get("root") else "请查看上方提示")
            if data.get("task_status")=="export":
                info.insert(0,"请关闭占用结果的文件后重新导出")
            hint="　".join(x for x in (" · ".join(info),details) if x)
            self.foot.setText(hint or "结果已保存。")
            self.foot.setToolTip(data.get("message",""))
            if self.list.count()==0:
                self.placeholder.setText(data["status"])
                self.tip.setText("日期范围或合并推送尚未核全，报告仅包含已取得的条目。" if data.get("list_only") and data.get("total") and not data.get("complete")
                                 else "点击下方统计报告查看明细。列表不含原文链接，数字可能有延迟。" if data.get("list_only") and data.get("total")
                                 else "可以更改时间范围或关键词再试一次。" if data["ok"] else details)
            self.result_root=Path(data["root"]) if data.get("root") else None
            self.book_path=Path(data["report"]) if data.get("report") else None
            self.open_dir.setEnabled(bool(self.result_root))
            self.open_book.setEnabled(bool(self.book_path))
            if self.result_root:
                has_analysis=(self.analysis or self.export_keys) and (self.result_root/"内容分析.html").is_file()
                self.index_path=self.result_root/("内容分析.html" if has_analysis else "文章目录.html")
                self.open_index.setText("本批内容分析" if has_analysis else "本批文章目录")
            self.open_index.setEnabled(bool(self.index_path and self.index_path.is_file()))
            self.actions.setVisible(bool(data.get("can_continue")))
            self.actions.setEnabled(False)
            sealed=bool(data.get("has_manifest"))
            self.do_retry.setVisible(sealed and data.get("task_status")!="export")
            recovery_buttons(self.do_resume,self.do_retry,failed=data.get("failed",0),pending=data.get("pending",0),
                             sealed=sealed,export=data.get("task_status")=="export",list_only=data.get("list_only",False))
            if data.get("fatal"): self.add_notice(data["fatal"])
            if data.get("can_continue") and sealed and data.get("pending") and data.get("failed"):
                self.foot.setText(self.foot.text()+"\n重试只处理失败项，其余待处理文章仍保留。")
            self.foot.setToolTip("\n".join(x for x in (self.foot.text(),data.get("message","")) if x))

    def job_done(self):
        obj=self.job
        self.job=None
        if obj:
            obj.deleteLater()
        if self.queue_total:
            self.queue_errors=self.queue_errors or not bool(self.last and self.last.get("ok"))
            if self.queue_ids and not self.waiting_close and self.last and not self.last.get("queue_stop",True):
                self.next_saved(self.current_cfg.output,"queue")
                return
            self.queue_ids.clear()
            if self.queue_errors:
                self.set_pill("队列已暂停" if self.queue_pos<self.queue_total else "队列有未完成项",True)
            else:
                self.set_pill(f"队列完成 {self.queue_pos}/{self.queue_total}")
            self.foot.setText(f"队列 {self.queue_pos}/{self.queue_total}，此处显示最后一批。各批结果见任务中心。 "+self.foot.text())
        self.tasks.setEnabled(True)
        self.refresh_queue()
        self.footer.setEnabled(True)
        self.actions.setEnabled(True)
        self.form.setEnabled(True)
        self.start.setProperty("stopping",False)
        refresh(self.start)
        self.buttons()
        if self.waiting_close:
            self.close()
        elif self.options and getattr(self.options,"exit_when_done",False):
            QTimer.singleShot(480,self.close)

    def closeEvent(self,event):
        if self.job:
            event.ignore()
            if not self.waiting_close:
                self.waiting_close=True
                self.run_or_stop()
        else:
            event.accept()

    def load_options(self, opts):
        resume=getattr(opts,"continue_task",None)
        retry=getattr(opts,"retry_failed",None)
        if retry or resume or getattr(opts,"run_queue",False):
            if opts.output: self.destination.setText(str(Path(opts.output).resolve()))
            base=self.dest()
            action="retry" if retry else "continue" if resume else "queue"
            ids=[retry or resume]
            if action=="queue":
                with Store(base) as store: ids=store.queue()
            QTimer.singleShot(400,lambda:self.start_saved(base,action,ids))
            return
        if opts.source in self.modes:
            self.tabs.button(self.modes.index(opts.source)).click()
        if opts.url:
            self.url.setText(opts.url[0])
            self.web_urls.setPlainText("\n".join(opts.url))
        if opts.path:
            self.set_files(opts.path)
        if opts.current:
            self.active.setChecked(True)
        if opts.output:
            self.destination.setText(str(Path(opts.output).resolve()))
        if opts.start or opts.end:
            self.period.setCurrentText("指定日期")
            for ctl,val in ((self.start_day,opts.start),(self.end_day,opts.end)):
                day=QDate.fromString(val or opts.end or opts.start,"yyyy-MM-dd")
                if not day.isValid():
                    raise ValueError("日期格式应为 2026-12-27。")
                ctl.setDate(day)
        elif opts.period:
            self.period.setCurrentText(opts.period)
        if opts.words:
            self.keywords.setText(opts.words)
        self.search_in.setCurrentIndex(2 if opts.bylines else int(opts.titles))
        if opts.related and self.mode!="web":
            raise ValueError("文内扩展只适用于公开链接。")
        self.related.setChecked(opts.related)
        self.all_words.setChecked(opts.all_words)
        self.images.setChecked(opts.images and not opts.text_only)
        self.bg.setChecked(not opts.foreground)
        self.resume.setChecked(getattr(opts,"resume",False))
        self.advanced.setChecked(self.resume.isChecked())
        if getattr(opts,"fields",None) is not None:
            if (opts.formats and opts.formats!="xlsx") or opts.resume or opts.images:
                raise ValueError("自选字段不同时保存单篇文章、配图或使用旧版续传。")
            self.set_fields(validate_fields(tuple(k.strip() for k in opts.fields.split(","))))
        if opts.formats:
            enabled={item.strip() for item in opts.formats.lower().split(",")}
            if not enabled.issubset({"html","pdf","md","txt","xlsx"}):
                raise ValueError("未知保存格式。可使用 html、pdf、md、txt、xlsx。")
            for key,check in self.formats.items():
                check.setChecked(key in enabled)
            self.excel.setChecked("xlsx" in enabled)
        if getattr(opts,"list_only",False):
            if self.field_keys and not set(self.field_keys)<=LIST_FIELDS:
                raise ValueError("所选的字段无法仅从列表获取。")
            if opts.source!="account" or opts.formats and opts.formats.lower()!="xlsx":
                raise ValueError("只读列表需选择整个公众号，并且只能导出 Excel。")
            self.excel.setChecked(True)
            for check in self.formats.values():
                check.setChecked(False)
            self.quick.setChecked(True)
        if opts.run:
            self.request()
            QTimer.singleShot(600,self.run_or_stop)

    def instructions(self):
        dialog=QDialog(self)
        dialog.setWindowTitle("使用说明  ·  拾页 1.5.0")
        dialog.resize(615,min(570,self.screen().availableGeometry().height()-65))
        layout=QVBoxLayout(dialog)
        page=QTextBrowser()
        page.setStyleSheet("QTextBrowser{background:white;border:1px solid #DBE5E3;border-radius:9px;padding:10px 17px;}")
        page.setHtml("""<style>
        p{line-height:145%;font-size:14px;color:#2F4749}h2{font-size:18px;color:#0A6758}
        </style><h2>开始前，先确认保存内容和位置</h2>
        <p>选择「保存文章和数据」可下载 HTML、PDF、Markdown 或 TXT 正文分析包。也可选择「仅导出表格」只保留指定列。左下角显示本次输出、时间和保存目录。小窗口内可以滚动，也可以点摘要旁的「修改」。</p>
        <h2>用一篇文章下载同一公众号</h2>
        <p>1. 在本机登录 Windows 微信。选择“整个公众号”，粘贴这个公众号的任意文章链接。若已在微信中选好文章或主页，勾选“使用电脑微信当前页”即可，之前输入的链接会被忽略。</p>
        <p>2. 选择发布时期，或指定一个日期范围。留空关键词可保留全部匹配日期的文章。多个关键词用逗号分隔，默认命中任意一个词即可。</p>
        <p>3. 默认下载最近一周的公开文章。建议第一次先选“指定一天”。在“保存文章和数据”中选择“正文分析包”和“Excel 明细”，完成后点击“本批内容分析”。双击文章标题可打开本地文件。</p>
        <h2>只想导出标题、编辑、阅读量</h2>
        <p>点「仅导出表格」，首次默认勾选标题、编辑和阅读量。首页可改六个常用字段，点击「全部字段与模板」还能选择其他字段或保存常用组合。会生成一份 Excel 和一张离线表格。提取编辑需要逐篇读取，未选「正文」时不会保存文章正文或配图。</p>
        <p>已有 1.2.1 的结果时，在「本地存档」点「选文件夹」，选含「内容分析.html」和「文章目录.html」的原结果目录，确认字段后导出。只覆盖原分析页的文章，阅读量沿用当时显示值。缺少可靠匹配时标为未知。</p>
        <h2>按署名分析文章</h2>
        <p>不用登录微信公众平台。正文分析包会保存每篇 TXT、合并正文和离线检索页。Excel 明细按角色分列，保留原署名。编辑与责任编辑分别记录，未署名的文章也能查找。署名可能是笔名，无法由此判断实际身份。</p>
        <p>想比较多位编辑，建议先留空关键词，下载后再离线筛选。只需特定署名时，输入名字并选“只查署名”。该选项仍需逐篇读取正文，正文里提到的名字不算署名。</p>
        <h2>四种来源</h2>
        <p><b>整个公众号</b>　由已登录的电脑微信查找“文章”栏的历史记录，不包含单列的贴图、视频和直播。<br>
        <b>微信单篇</b>　只下载指定的一篇，不进入历史页。可以保留部分贴图中的可读文字，若日期未显示请选择全部时间。<br>
        <b>公开链接</b>　不需要启动微信。可粘贴多条公开文章或合集链接。也可用单篇入口勾选“从正文继续查找同号文章”，最多检查 100 条，无法覆盖未被引用的历史。遇到验证时停止。<br>
        <b>本地存档</b>　离线整理已保存的 HTML 或 MHTML。读取文件夹时包含子目录。</p>
        <h2>后台下载</h2>
        <p>切换文章前会等键鼠停顿约 0.65 秒。程序不记录输入内容。微信仍可能短暂请求前台，拾页会尝试交还焦点。如果必须避免焦点变化，可先使用只读列表。</p>
        <p>新标签未显示正文时，会尝试在屏幕外恢复阅读窗，最多两次，不会重复点击已打开的文章。</p>
        <p>没有打开新页面时，确认仍在原列表后会重试一次。单篇未取得正文时，只有核对后能安全回到原列表才会继续。连续 3 篇重试仍无响应、出现验证或无法确认页面时会停止。</p>
        <p>“正文未取得”和“未尝试正文”均不计入已保存。明细会标出本次从列表补记的信息，未显示的阅读量为未知。缺少链接时无法按链接去重。未能确认正文关键词的文章见“未完成事项.txt”。</p>
        <p>选择“整个公众号”时默认开启。开始时微信会短暂出现，看到“后台下载中”就可以继续聊天或使用其他软件。请保持 Windows 桌面解锁、电脑微信在线，并让专用阅读窗口完成任务。微信仍会在后台加载文章，页面打开可能影响计数。</p>
        <p>已在微信打开文章时，请勾选“使用电脑微信当前页”。整个阅读窗口及其中的其他标签都会暂时收起。请勿继续在这个窗口里看文章。任务完成后，原阅读窗口会保持最小化。遇到验证或无法保持后台时任务会停止，已经完成的文件会保留。</p>
        <h2>只想看阅读量</h2>
        <p>只保留“Excel 明细”会逐篇核对原文。勾选“只读列表（无链接）”后，仅查看列表里的标题、日期、阅读量和赞。此时只能筛选标题，数字可能滞后，无法按链接去重。</p>
        <h2>中断后继续</h2>
        <p>保护状态 52 表示微信阅读窗口未能收起，55 表示阅读区恢复后前台仍不稳定。拾页会先尝试自动恢复。若仍停止，选中原公众号主页，回到拾页重试。下载期间可使用微信主窗口，请勿切回正在下载的阅读窗口。</p>
        <p>1.5.0 可以沿用 1.4.0 的进度。暂停或重开后，在原保存位置点「任务中心」→「暂停待续」，选中原任务。按钮上的数量按原清单计算，左边的「按当前条件新建任务」会另开一批。「继续未完成」处理失败和待处理项。「只重试失败」只处理已尝试但失败的条目。任务沿用原日期、字段、筛选条件和已完成文件。阅读量或署名未知不会重复读取。查看「逐篇进度」可查失败原因。</p>
        <p>微信可能要重新进入历史列表定位，若使用当前页请先选中原公众号。原清单形成前中断会重新查找，仅读列表的任务会重扫。原列表中同日重名且无法核对的条目保留原状态。重新测量阅读量请新建任务。需要重写表格时先关闭 Excel。</p>
        <p>「高级选项」中的「旧版续传」仅供 1.3 及更早版中断的常规正文任务使用。选原保存位置和相同下载条件，可在新目录沿用已保存的正文。旧记录不支持只重试失败。</p>
        <h2>队列、模板与本地文章库</h2>
        <p>每个公众号粘贴一条文章链接，设好条件后点「加入队列」。取消「使用电脑微信当前页」后才能排队。「任务中心」显示当前目录的排队数量，点「待运行」可检查顺序，再启动队列。遇到验证或手动暂停时，余下任务会留在队列中。</p>
        <p>「本批内容分析」打开单次任务的结果。「跨批次文章库」汇总当前目录中成功入库的文章。同一链接合并，无链接记录单列。按编辑、发布日期或关键词筛选后，可点上方的未知数量或分组表内带下划线的数字查看原记录。此操作只查看，不触发微信重试。</p>
        <p>确认达标的分母取该组全部篇数。阅读未知包括没有显示或未采集的读数。达标未知还包括只显示「10万」等无法确认的情况，两项不能相加。存在达标未知时，已确认占比仅是下限。</p>
        <p>换机时先暂停并退出，把整个保存目录连同「拾页记录」和各结果文件夹一起复制。新机器把「保存到」设为这个目录。本地存档任务还需原始文件可访问。记录仅供自己使用，含任务条件、公开标题、链接或原文件路径和所选数据，请勿随软件分发。</p>
        <h2>离线阅读与统计</h2>
        <p>HTML 内嵌已保存图片。Markdown 文件要和旁边的配图文件夹一起移动。PDF 会按 A4 纸重新排版，动图只保留静态画面。视频、音频、评论正文、付费或已删除内容不在下载范围内。</p>
        <p>关键词查找标题和可读取文字，不识别图片中的字。隐藏的阅读量记为未知。完整率只衡量已统计文章中有阅读量的比例。列表未到底、验证中断等情况会另行标注。请只保存有权使用的内容。</p>""")
        layout.addWidget(page)
        done=button("知道了","primary")
        done.clicked.connect(dialog.accept)
        layout.addLayout(row(None,done))
        dialog.exec()
