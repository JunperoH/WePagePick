"""Task center and searchable local library. No WeChat access from these views."""
from __future__ import annotations
import sqlite3
from PySide6.QtCore import Qt, QAbstractTableModel, QModelIndex, QSortFilterProxyModel, QTimer, QDate
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QTableView, QAbstractItemView,
    QMessageBox, QLineEdit, QDateEdit, QHeaderView, QSizePolicy, QComboBox, QButtonGroup, QHBoxLayout)
from taskstore import Store, LABELS, MODES, STATE, job_folder, unpack
from widgets import Combo, SmallText, Check, frame, label, row, button, recovery_buttons
from columns import labels

ERRORS=(ValueError,TypeError,KeyError,OSError,sqlite3.Error,RuntimeError)
STYLE="""
QDialog {background:#FFFFFF}
QTableView {font-size:13px; background:#FFFFFF;alternate-background-color:#F7FAF9;
    border:1px solid #DAE6E2;border-radius:6px;selection-color:#065445;
    selection-background-color:#DCF2EB;outline:none;color:#213D3A}
QTableView::item {padding:3px 6px;border:none}
QHeaderView::section {font-size:12px;font-weight:600;color:#48625F;background:#EFF5F3;padding:8px 4px;
    border:0;border-bottom:1px solid #D9E5E1;border-right:1px solid #E2EBE9}
QHeaderView {background:#EFF5F3}
QPushButton#flat:disabled {color:#93A7A7}
"""
LEFT=Qt.AlignLeft|Qt.AlignVCenter
RIGHT=Qt.AlignRight|Qt.AlignVCenter

def display(x):
    if isinstance(x,float):
        return f"{x:.1%}"
    return str(x) if x is not None else "—"


class Data(QAbstractTableModel):
    """Render only visible cells, including for long scopes."""
    def __init__(self,parent):
        super().__init__(parent)
        self.headers=[]
        self.cells=[]
        self.drill=False

    def reset(self,headers,values):
        self.beginResetModel()
        self.headers=list(headers)
        self.cells=list(values)
        self.endResetModel()

    def rowCount(self,parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cells)

    def columnCount(self,parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self,col,direction,role=Qt.DisplayRole):
        if role==Qt.DisplayRole and direction==Qt.Horizontal and 0<=col<len(self.headers):
            return self.headers[col]

    def drill_kind(self,index):
        if not self.drill or not index.isValid(): return ""
        name=self.headers[index.column()]
        value=self.cells[index.row()][index.column()]
        if name in ("阅读未知","达标未知") and value: return name
        if name=="编辑" and value in ("未知","未采集") and "文章数" in self.headers:
            return "编辑未识别" if value=="未知" else "编辑未采集"
        return ""

    def data(self,index,role=Qt.DisplayRole):
        if not index.isValid(): return None
        value=self.cells[index.row()][index.column()]
        name=self.headers[index.column()]
        link=self.drill_kind(index)
        if role==Qt.ToolTipRole and link:
            return "点击查看本组「"+link+"」的文章"
        if role in (Qt.DisplayRole,Qt.ToolTipRole):
            if name=="确认占比" and value is not None:
                row=self.cells[index.row()]
                return f"{row[self.headers.index('确认10万+')]}/{row[self.headers.index('文章数')]} · {display(value)}"
            if name=="编辑" and value=="未知": return "未识别到编辑"
            return display(value)
        if role==Qt.FontRole and link:
            font=QFont(self.parent().font())
            font.setUnderline(True)
            return font
        if role==Qt.UserRole: return value
        if role==Qt.TextAlignmentRole: return RIGHT if isinstance(value,(int,float)) else LEFT
        if role==Qt.ForegroundRole:
            if link: return QColor("#935017")
            if self.headers[index.column()] in ("失败","待处理") and value:
                return QColor("#A55422")
            if value in ("失败","部分完成","待导出","需核对","已暂停","上次中断"):
                return QColor("#96501D")
            if value in ("是","已完成","排队中"): return QColor("#08745B")


class Grid(QTableView):
    def __init__(self,sort=False):
        super().__init__()
        self.stretch=None
        self.source=Data(self)
        self.proxy=QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.source)
        self.proxy.setSortRole(Qt.UserRole)
        self.setModel(self.proxy)
        self.setShowGrid(False)
        self.setMouseTracking(True)
        self.verticalHeader().hide()
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalHeader().setDefaultSectionSize(37)
        self.horizontalHeader().setMinimumSectionSize(49)
        self.horizontalHeader().setDefaultAlignment(LEFT)
        self.horizontalHeader().setSortIndicator(-1,Qt.AscendingOrder)
        if sort: self.setSortingEnabled(True)
        self.setMinimumHeight(110)

    def fill(self,headers,values,widths=(),stretch=None):
        self.horizontalHeader().setSortIndicator(-1,Qt.AscendingOrder)
        self.source.reset(headers,values)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for c,h in enumerate(headers):
            width=widths[c] if c<len(widths) else 135 if h=="确认占比" else 95 if h in ("文章数","有阅读量","阅读未知","确认10万+","达标未知") else 320 if h=="标题" else 205 if "时间" in h or "日期" in h or "对比期" in h else 152 if h in ("公众号","编辑","公开署名") else 116
            self.setColumnWidth(c,width)
        self.stretch=stretch
        self.fit()
        if values: self.selectRow(0)

    def fit(self):
        if self.stretch is not None:
            other=sum(self.columnWidth(c) for c in range(len(self.source.headers)) if c!=self.stretch)
            self.setColumnWidth(self.stretch,max(157,self.viewport().width()-other))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit()

    def mouseMoveEvent(self,event):
        super().mouseMoveEvent(event)
        if self.source.drill:
            link=self.source.drill_kind(self.proxy.mapToSource(self.indexAt(event.position().toPoint())))
            self.viewport().setCursor(Qt.PointingHandCursor if link else Qt.ArrowCursor)

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key_Return,Qt.Key_Enter) and self.source.drill_kind(self.proxy.mapToSource(self.currentIndex())):
            self.clicked.emit(self.currentIndex())
            return
        super().keyPressEvent(event)

    def selected(self):
        return self.proxy.mapToSource(self.currentIndex()).row()


def dialog_layout(dialog,caption,width=1010,height=640):
    dialog.setStyleSheet(STYLE)
    dialog.setWindowTitle(caption+"  ·  拾页")
    screen=dialog.screen().availableGeometry()
    dialog.resize(min(width,screen.width()-32),min(height,screen.height()-50))
    dialog.setMinimumSize(790,480)
    layout=QVBoxLayout(dialog)
    layout.setContentsMargins(22,19,22,18)
    layout.setSpacing(12)
    return layout


def open_local(parent,path):
    if not path.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        QMessageBox.information(parent,"无法打开","请在保存目录中检查文件是否存在。\n"+str(path))


def ask(parent,caption,message):
    box=QMessageBox(QMessageBox.Question,caption,message,QMessageBox.NoButton,parent)
    box.setTextFormat(Qt.PlainText)
    yes=box.addButton("确定",QMessageBox.AcceptRole)
    no=box.addButton("取消",QMessageBox.RejectRole)
    box.setDefaultButton(no)
    box.exec()
    return box.clickedButton()==yes


class Items(QDialog):
    def __init__(self,parent,rec,items):
        super().__init__(parent)
        layout=dialog_layout(self,"逐篇进度",931,585)
        self.entries=items
        self.completed=rec["good"]
        self.state=Combo(["全部状态","失败","待处理","已完成","已跳过"])
        self.state.setMinimumWidth(121)
        self.search=QLineEdit()
        self.search.setPlaceholderText("查标题或原因")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(37)
        self.total=label("","accent")
        layout.addLayout(row(label("逐篇进度","title"),self.total,None,self.search,self.state))
        self.table=Grid(True)
        layout.addWidget(self.table,1)
        self.detail=label("","muted",True)
        self.detail.setMinimumHeight(41)
        self.detail.setMaximumHeight(68)
        layout.addWidget(self.detail)
        close=button("返回任务中心")
        close.clicked.connect(self.reject)
        layout.addLayout(row(label("暂停或意外中断的第一轮读取归入待处理。重试中断的仍归入失败。","caption"),None,close))
        self.table.selectionModel().currentRowChanged.connect(self.change)
        self.state.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.refresh()

    def change(self,*args):
        i=self.table.selected()
        text="没有匹配的条目"
        if 0<=i<len(self.table.source.cells):
            a=self.table.source.cells[i]
            text=a[1]+"   ·   "+(a[4] or a[2])
        self.detail.setText(text[:190])
        self.detail.setToolTip(text)

    def refresh(self,*args):
        key=self.search.text().strip().casefold()
        state=self.state.currentText()
        result=[]
        for item in self.entries:
            title=item["card"].get("title") or "未命名"
            code=item["state"]
            if code=="active": code="failed" if item["reason"] else "pending"
            value=STATE[code]
            if self.state.currentIndex() and value!=state: continue
            if key and key not in (title+" "+item["reason"]).casefold(): continue
            result.append((item["seq"],title,value,item["attempts"],item["reason"],item["stamp"] or "—"))
        self.table.fill(["序号","标题 / 来源","状态","尝试次数","原因","上次尝试"],result,[65,250,100,93,232,168],1)
        self.total.setText(f"全任务已完成 {self.completed} / {len(self.entries)} 篇　·　当前显示 {len(result)} 篇")
        self.change()


def source_title(cfg,rec):
    if rec["account"]: return rec["account"]
    if cfg.mode=="local": return "本地 · "+cfg.paths[0].name
    if cfg.active: return "微信当前页"
    if cfg.links:
        from urllib.parse import urlsplit
        return MODES[cfg.mode]+" · "+urlsplit(cfg.links[0]).path.split("/")[-1][:10]
    return MODES[cfg.mode]


def can_resume(rec):
    return rec["status"] in ("paused","running","partial","export") or (
        rec["status"]=="review" and not rec["sealed"])


class TaskCenter(QDialog):
    def __init__(self,parent,base):
        super().__init__(parent)
        self.base=base
        self.choice=None
        self.rows=[]
        self.waiting=[]
        layout=dialog_layout(self,"任务中心",1060,648)
        layout.setSpacing(9)
        self.queue=button("按顺序运行队列")
        self.queue.clicked.connect(self.run_all)
        self.out=button("移出队列","flat")
        self.out.clicked.connect(self.unqueue)
        self.count=label("","accent")
        layout.addLayout(row(label("任务中心","title"),self.count,None,self.out,self.queue))
        self.location=SmallText("保存位置　"+str(base),"muted")
        strip=frame("strip")
        tabs=QHBoxLayout(strip)
        tabs.setContentsMargins(3,3,3,3)
        tabs.setSpacing(3)
        self.tabs=QButtonGroup(self)
        for i,title in enumerate(("待运行","暂停待续","全部")):
            tab=button(title,"seg")
            tab.setCheckable(True)
            tab.setFixedSize(117,32)
            self.tabs.addButton(tab,i)
            tabs.addWidget(tab)
        self.tabs.idClicked.connect(self.apply_filter)
        layout.addLayout(row(strip,(self.location,1)))
        self.table=Grid()
        layout.addWidget(self.table,1)
        box=frame("strip")
        detail=QVBoxLayout(box)
        detail.setContentsMargins(13,10,13,10)
        detail.setSpacing(5)
        self.summary=SmallText("","accent")
        self.conditions=SmallText("","muted")
        self.description=label("","muted",True)
        self.description.setMinimumHeight(38)
        self.description.setMaximumHeight(46)
        for obj in [self.summary,self.conditions,self.description]: detail.addWidget(obj)
        layout.addWidget(box)
        self.explain=label("","caption",True)
        layout.addWidget(self.explain)
        self.reopen=Check("本次改用微信当前页，已选中原公众号的文章或主页")
        self.reopen.setToolTip("原链接无法再次启动时可用。会收起当前文章所在的整个阅读窗口。任务原日期与清单保持不变。")
        layout.addWidget(self.reopen)
        self.details=button("逐篇进度")
        self.details.clicked.connect(self.view)
        self.folder=button("结果文件夹",None,"folder")
        self.folder.clicked.connect(self.open_result)
        self.retry=button("只重试失败")
        self.retry.clicked.connect(lambda:self.run("retry"))
        self.resume=button("继续未完成","primary")
        self.resume.clicked.connect(lambda:self.run("continue"))
        self.resume.setMinimumHeight(40)
        close=button("返回","flat")
        close.clicked.connect(self.reject)
        layout.addLayout(row(close,self.details,self.folder,None,self.retry,self.resume))
        for b in self.findChildren(type(close)): b.setAutoDefault(False)
        self.table.selectionModel().currentRowChanged.connect(self.refresh)
        self.table.doubleClicked.connect(self.view)
        self.reload()

    def reload(self):
        with Store(self.base) as db:
            self.all_rows=db.jobs()
            self.waiting=db.queue()
        self.options={r["id"]:unpack(r["config"],self.base) for r in self.all_rows}
        self.rank={job:i+1 for i,job in enumerate(self.waiting)}
        self.queued=sorted((r for r in self.all_rows if r["id"] in self.rank),key=lambda r:self.rank[r["id"]])
        self.resumable=[r for r in self.all_rows if can_resume(r)]
        self.groups=(self.queued,self.resumable,self.all_rows)
        for i,(text,group) in enumerate(zip(("待运行","暂停待续","全部"),self.groups)):
            self.tabs.button(i).setText(f"{text}  {len(group)}")
        self.queue.setText(f"按顺序运行 {len(self.waiting)} 个任务" if self.waiting else "运行待排任务")
        self.queue.setEnabled(bool(self.waiting))
        self.queue.setVisible(bool(self.waiting))
        self.queue.setToolTip("只运行待运行的任务。已暂停的任务需单独选择继续。")
        self.count.setText(f"共 {len(self.all_rows)} 个任务")
        if self.tabs.checkedId()<0:
            self.tabs.button(1 if self.resumable else 0 if self.waiting else 2).setChecked(True)
        self.apply_filter()

    def apply_filter(self,*args):
        current=self.tabs.checkedId()
        self.rows=self.groups[current]
        self.location.setText("保存位置　"+str(self.base))
        cells=[]
        for rec in self.rows:
            cfg=self.options[rec["id"]]
            c=cfg.criteria
            scope=cfg.scope.replace("（含首尾）","")
            if c.start and c.start==c.end: scope=str(c.start)
            if c.start and c.end and c.start.year==c.end.year and c.start!=c.end:
                scope=f"{c.start} 至 {str(c.end)[5:]}"
            status=LABELS[rec["status"]]
            if rec["id"] in self.rank: status="排队 "+str(self.rank[rec["id"]])
            hidden=not rec["sealed"] and not cfg.list_only
            mode=(f"仅表格 {len(cfg.fields)} 列" if cfg.fields else
                  "正文＋Excel" if cfg.formats and cfg.excel else "正文文件" if cfg.formats else "Excel 统计")
            cells.append((source_title(cfg,rec),status,mode,
                          rec["observations"] if cfg.list_only else rec["good"] if not hidden else None,
                          rec["failed"] if not hidden else None,rec["pending"] if not hidden else None,
                          scope,rec["skipped"] if not hidden and not cfg.list_only else None,rec["updated"]))
        self.table.fill(["公众号 / 来源","状态","导出方式","已完成","失败","待处理","发布日期","已跳过","最近更新"],cells,
                        [188,87,106,66,54,66,154,65,159],0)
        self.refresh()

    def current(self):
        i=self.table.selected()
        return self.rows[i] if 0<=i<len(self.rows) else None

    def refresh(self,*args):
        rec=self.current()
        self.reopen.setChecked(False)
        self.reopen.hide()
        resumable=bool(rec and can_resume(rec))
        self.resume.setVisible(resumable)
        self.retry.setVisible(bool(resumable and rec["sealed"] and rec["status"]!="export"))
        self.explain.setText("选择一个任务查看逐篇进度。重新采集阅读量请新建任务。")
        self.details.setEnabled(bool(rec and rec["number"]))
        self.folder.setEnabled(bool(rec and rec["folder"]))
        self.out.setVisible(bool(rec and rec["status"]=="queued"))
        if not rec:
            self.summary.setText(("当前没有待运行任务","当前没有需要继续的任务","此保存位置还没有任务")[self.tabs.checkedId()])
            self.conditions.setText("可切换到「全部」查看其他状态的任务。" if self.all_rows else "先在主窗口开始一次下载，或将任务加入队列。")
            self.description.setText("要查看其他位置的任务，请返回主窗口，更改「保存到」后重新打开任务中心。")
            return
        cfg=self.options[rec["id"]]
        self.reopen.setVisible(bool(cfg.mode=="account" and not cfg.active and rec["account"] and
                                    can_resume(rec) and (rec["failed"] or rec["pending"] or not rec["sealed"])))
        source=cfg.links[0] if cfg.links else str(cfg.paths[0]) if cfg.paths else "使用微信当前页，继续前请选中原公众号"
        self.summary.setText(MODES[cfg.mode]+"　"+(rec["account"]+"　" if rec["account"] else "")+source)
        self.conditions.setText(cfg.scope+"　"+cfg.words+"　"+(labels(cfg.fields) if cfg.fields else
            " / ".join([k.upper() for k in cfg.formats]+(["Excel"] if cfg.excel else []))))
        text=rec["message"] or rec["boundary"]
        code=rec["status"]
        if code=="queued":
            self.explain.setText("运行队列只会启动「待运行」中的任务，暂停的任务需要单独继续。")
            text="按加入顺序逐个运行。每个公众号均需独立的公开链接。手动暂停或遇到验证时，后续任务会保留在队列中。"
        elif code=="running":
            text="上次程序意外退出。继续时会先检查已保存的结果，再处理剩下的条目。"
        elif code=="review" and rec["sealed"]:
            text="已处理原清单，但范围或内容仍需核对。需要补查新条目时请新建任务。 "+text
        elif not rec["sealed"] and code!="done":
            text=("只读列表需重新扫描。" if cfg.list_only else "原清单尚未确认，继续时会重新查找列表。 ")+text
        self.description.setText(text[:126])
        self.description.setToolTip(text)
        if resumable:
            recovery_buttons(self.resume,self.retry,failed=rec["failed"],pending=rec["pending"],sealed=rec["sealed"],
                             export=code=="export",list_only=cfg.list_only)
            if not rec["sealed"] or code=="export" or not (rec["pending"] or rec["failed"]):
                self.explain.setText(self.resume.toolTip())
            elif rec["failed"]:
                self.explain.setText("继续会处理失败和待处理的文章。只重试失败时，其余待处理文章仍保留。两种操作均沿用原条件。")
            else:
                self.explain.setText("本任务没有已失败的文章。继续时会保留已完成的文章，按原条件处理剩余条目。")

    def view(self,*args):
        rec=self.current()
        if not rec or not rec["number"]: return
        try:
            with Store(self.base) as db:
                items=list(db.items(rec["id"],False))
            dialog=Items(self,rec,items)
            dialog.exec()
            dialog.deleteLater()
        except ERRORS as e: QMessageBox.information(self,"无法读取条目",str(e))

    def unqueue(self):
        rec=self.current()
        if rec and rec["status"]=="queued" and ask(self,"移出队列","将选中的未开始任务移出队列？已保存的文章不受影响。"):
            try:
                with Store(self.base) as db: db.remove_queued(rec["id"])
                self.reload()
            except ERRORS as e: QMessageBox.information(self,"无法移出队列",str(e))

    def open_result(self):
        rec=self.current()
        if not rec or not rec["folder"]: return
        try: open_local(self,job_folder(self.base,rec["folder"]))
        except ERRORS as e: QMessageBox.information(self,"无法打开",str(e))

    def run_all(self):
        if self.waiting:
            self.choice=("queue",self.waiting)
            self.accept()

    def run(self,action):
        rec=self.current()
        if not rec or not can_resume(rec) or (action=="retry" and (not rec["failed"] or not rec["sealed"] or rec["status"]=="export")): return
        self.choice=(action,[rec["id"]],self.reopen.isChecked())
        self.accept()


class UnknownItems(QDialog):
    """A read-only drill-down. It never creates a retry or contacts WeChat."""
    def __init__(self,parent,kind,rows,context):
        super().__init__(parent)
        from insights import ARTICLE
        self.base=parent.base
        layout=dialog_layout(self,kind+"明细",1040,565)
        layout.addLayout(row(label(kind+"明细","title"),label(f"{len(rows)} 篇","accent"),None))
        self.context=SmallText(context,"muted")
        layout.addWidget(self.context)
        self.table=Grid(True)
        self.table.fill(ARTICLE,rows,[275,130,148,86,92,166,180,145])
        layout.addWidget(self.table,1)
        note={"阅读未知":"没有取得读数的文章包括阅读量未显示和未采集两种情况，都不会按零处理。",
              "达标未知":"未取得阅读量或显示值不足以确认是否达到 10 万，例如只显示「10万」。本页不会触发重试。",
              "编辑未识别":"采集过署名，但没有识别到编辑或责任编辑。可到原结果目录核对。",
              "编辑未采集":"此文章尚未采集编辑字段。这里不推断文章是否有署名。"}[kind]
        layout.addWidget(label(note,"muted",True))
        self.folder=button("结果文件夹",None,"folder")
        self.folder.clicked.connect(self.open_item)
        self.folder.setEnabled(bool(rows))
        self.table.doubleClicked.connect(self.open_item)
        close=button("返回文章库","primary")
        close.clicked.connect(self.accept)
        for b in (close,self.folder): b.setAutoDefault(False)
        layout.addLayout(row(self.folder,label("双击文章可打开最近一次的结果目录","caption"),None,close))

    def open_item(self,*args):
        i=self.table.selected()
        if i<0: return
        chosen=self.table.source.cells[i][self.table.source.headers.index("结果目录")]
        try: open_local(self,job_folder(self.base,chosen))
        except ERRORS as exc: QMessageBox.information(self,"无法打开结果",str(exc))


class Library(QDialog):
    def __init__(self,parent,base):
        super().__init__(parent)
        from insights import NOTES
        from articles import now
        self.base=base
        self.history=[]
        self.tables={}
        self.exported=None
        layout=dialog_layout(self,"跨批次文章库",1130,712)
        layout.setSpacing(9)
        self.reload_button=button("刷新")
        self.reload_button.clicked.connect(self.reload)
        self.view=Combo(list(NOTES))
        self.view.setMinimumWidth(145)
        self.view.currentIndexChanged.connect(self.show_table)
        self.title=label("跨批次文章库","title")
        self.summary=SmallText("","accent")
        layout.addLayout(row(self.title,(self.summary,1),self.reload_button))
        self.source_scope=SmallText("","caption")
        layout.addWidget(self.source_scope)
        self.account=Combo(["全部公众号"])
        self.account.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.account.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self.account.setMinimumWidth(140)
        self.editor=QLineEdit()
        self.editor.setPlaceholderText("编辑署名")
        self.editor.setFixedHeight(37)
        self.editor.setClearButtonEnabled(True)
        self.search=QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(37)
        self.search.setPlaceholderText("标题关键词，逗号分隔，匹配任一")
        self.search.setToolTip("同时比较多个选题时，输入关键词后切换到「标题短语」。")
        clear=button("重置","flat")
        clear.clicked.connect(self.clear)
        layout.addLayout(row((self.account,5),(self.editor,4),(self.search,8),clear))
        self.limit=Check("全部发布日期",False)
        today=now().date()
        self.start=QDateEdit(QDate(today).addDays(-6))
        self.end=QDateEdit(QDate(today))
        for dt in (self.start,self.end):
            dt.setDisplayFormat("yyyy-MM-dd")
            dt.setCalendarPopup(True)
            dt.setMinimumDate(QDate(2000,1,1))
            dt.setFixedWidth(135)
        self.sep=label("至","caption")
        self.range_hint=SmallText("","caption")
        layout.addLayout(row(self.view,self.limit,self.start,self.sep,self.end,(self.range_hint,1),gap=8))
        self.limit.toggled.connect(self.show_dates)
        self.show_dates()
        self.drill_bar=frame("strip")
        drill=QHBoxLayout(self.drill_bar)
        drill.setContentsMargins(10,3,10,3)
        drill.setSpacing(8)
        self.links={}
        for kind in ("阅读未知","达标未知","编辑未识别"):
            b=button(kind,"link")
            b.setFixedHeight(30)
            b.clicked.connect(lambda checked=False,k=kind:self.show_unknown(k))
            drill.addWidget(b)
            self.links[kind]=b
        self.drill_hint=SmallText("点击非零数量可查看对应文章","caption")
        drill.addWidget(self.drill_hint,1)
        layout.addWidget(self.drill_bar)
        self.table=Grid(True)
        self.table.source.drill=True
        layout.addWidget(self.table,1)
        self.table.clicked.connect(self.drill_from_table)
        self.table.doubleClicked.connect(self.open_selected)
        self.table.selectionModel().currentRowChanged.connect(self.focus_changed)
        self.explain=label("","muted",True)
        self.explain.setMinimumHeight(40)
        self.explain.setMaximumHeight(62)
        layout.addWidget(self.explain)
        self.local=SmallText("","caption")
        layout.addWidget(self.local)
        self.open_report=button("打开分析表")
        self.open_report.setEnabled(False)
        self.open_report.clicked.connect(lambda:open_local(self,self.exported))
        self.save=button("导出分析 Excel","primary")
        self.save.setMinimumHeight(40)
        self.save.clicked.connect(self.save_workbook)
        self.back=button("返回","flat")
        self.back.clicked.connect(self.reject)
        self.result=button("结果文件夹",None,"folder")
        self.result.clicked.connect(self.open_selected)
        self.total=label("","muted")
        layout.addLayout(row(self.back,self.result,self.total,None,self.open_report,self.save))
        for b in self.findChildren(type(self.back)): b.setAutoDefault(False)
        self.timer=QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.calculate)
        self.editor.textChanged.connect(self.schedule)
        self.search.textChanged.connect(self.schedule)
        self.limit.toggled.connect(self.schedule)
        self.start.dateChanged.connect(self.schedule)
        self.end.dateChanged.connect(self.schedule)
        self.account.currentIndexChanged.connect(self.schedule)
        self.reload()

    def show_dates(self,*args):
        enabled=self.limit.isChecked()
        for w in (self.start,self.sep,self.end):
            w.setVisible(enabled)
        self.limit.setText("限定发布日期")
        self.limit.setToolTip("勾选后按文章的实际发布日期筛选，含首尾两天。")
        if self.view.currentText()=="前后期对比":
            self.range_hint.setText("对比前一个等长周期" if enabled else "以最近发文日为终点，前后各 7 天")
        else:
            self.range_hint.setText("含首尾两天" if enabled else "全部发布日期")

    def drill_from_table(self,index):
        if self.timer.isActive() or not self.tables or not index.isValid(): return
        source=self.table.proxy.mapToSource(index)
        kind=self.table.source.drill_kind(source)
        if not kind: return
        cells=self.table.source.cells[source.row()]
        group=dict(zip(self.table.source.headers,cells))
        expected=group.get(kind,group["文章数"])
        self.show_unknown(kind,group,expected)

    def show_unknown(self,kind,group=None,expected=None):
        from insights import unknown_articles
        if self.timer.isActive(): self.calculate()
        if not self.tables: return
        articles=self.tables["文章库"][1]
        rows=unknown_articles(articles,kind,group,query=self.search.text())
        if expected is not None and expected!=len(rows):
            QMessageBox.information(self,"请刷新文章库","当前明细和分组数量不一致，请刷新后再试。")
            return
        if not rows: return
        details=[self.filter_summary]
        if group:
            details.extend(str(group[key]) for key in ("公众号","编辑","时段","短语") if key in group)
        else:
            details.append("当前筛选范围内的全部文章")
        dialog=UnknownItems(self,kind,rows,"  ·  ".join(details))
        dialog.exec()
        dialog.deleteLater()

    def schedule(self,*args):
        self.save.setEnabled(False)
        self.open_report.setEnabled(False)
        self.drill_bar.setEnabled(False)
        self.table.setEnabled(False)
        self.result.setEnabled(False)
        self.timer.start()

    def clear(self):
        self.account.setCurrentIndex(0)
        self.editor.clear()
        self.search.clear()
        self.limit.setChecked(False)
        self.calculate()

    def reload(self):
        try:
            with Store(self.base) as db: self.history=db.history()
        except ERRORS as e:
            QMessageBox.information(self,"无法读取文章库",str(e))
            return
        original=self.account.currentText()
        self.account.clear()
        self.account.addItem("全部公众号")
        self.account.addItems(sorted({r["account"] or "未知" for r in self.history}))
        self.account.setCurrentIndex(max(0,self.account.findText(original)))
        self.calculate()

    def calculate(self,*args):
        from insights import tables
        self.timer.stop()
        self.exported=None
        self.open_report.setEnabled(False)
        account=self.account.currentText() if self.account.currentIndex()>0 else ""
        start=self.start.date().toPython() if self.limit.isChecked() else None
        end=self.end.date().toPython() if self.limit.isChecked() else None
        editor=self.editor.text().strip()
        query=self.search.text().strip()
        self.filter_summary="   ·   ".join(s for s in (account or "全部公众号",f"{start} 至 {end}" if start else "全部日期",
            "署名含 "+editor if editor else "","标题含 "+query if query else "") if s)
        self.show_dates()
        self.table.setEnabled(True)
        self.drill_bar.setEnabled(False)
        self.drill_bar.hide()
        self.local.setText("当前文章库　"+str(self.base)+"　·　包含本目录中 1.4 及更新版本成功入库的记录")
        self.source_scope.setText("")
        self.result.setEnabled(False)
        scope={}
        try:
            self.tables=tables(self.history,account,editor,query,start,end,scope=scope)
        except ERRORS as exc:
            self.tables={}
            self.table.fill([],[])
            self.save.setEnabled(False)
            self.summary.setText("请检查筛选条件")
            self.total.setText("")
            self.explain.setText(str(exc))
            return
        articles=self.tables["文章库"][1]
        count=len(articles)
        unlinked=sum(r[-1]=="无链接，单列" for r in articles)
        high=len(self.tables["10万+文章"][1])
        unclear=sum(r[4]=="未知" for r in articles)
        ratio=f"{high}/{count}（{high/count:.1%}）" if count else "—"
        self.summary.setText(f"当前 {count} 篇　确认 10万+ {ratio}"+("　·　已确认下限" if unclear else ""))
        extra=f"　·　无链接单列 {unlinked} 篇" if unlinked else ""
        if scope["undated"]: extra+=f"　·　日期未知 {scope['undated']} 篇"
        if scope["anonymous"]: extra+=f"　·　公众号未知 {scope['anonymous']} 篇"
        self.source_scope.setText("当前范围　"+scope["description"]+extra if count else "当前筛选范围没有已入库的文章")
        self.drill_bar.setVisible(bool(count))
        self.drill_bar.setEnabled(True)
        missed=sum(r[3] in ("未知","未采集") for r in articles)
        no_editor=sum(r[2]=="未知" for r in articles)
        for kind,n in zip(("阅读未知","达标未知","编辑未识别"),(missed,unclear,no_editor)):
            b=self.links[kind]
            b.setText(f"{kind} {n} 篇")
            b.setEnabled(bool(n))
            b.setToolTip(f"查看整个筛选范围内的 {n} 篇文章。分组明细请点击表内带下划线的数字。" if n else "当前没有此类文章。")
        self.drill_hint.setText("点击数量或表内下划线查看明细" if missed or unclear or no_editor else "当前没有以上未知项")
        self.save.setEnabled(bool(count or self.tables["前后期对比"][1]))
        self.show_table()

    def focus_changed(self,*args):
        self.result.setEnabled(not self.timer.isActive() and self.selected_folder() is not None)

    def selected_folder(self):
        i=self.table.selected()
        grid=self.table.source
        if i<0 or i>=len(grid.cells) or "结果目录" not in grid.headers:return None
        return grid.cells[i][grid.headers.index("结果目录")]

    def open_selected(self,*args):
        chosen=self.selected_folder()
        if not chosen: return
        try: open_local(self,job_folder(self.base,chosen))
        except ERRORS as exc: QMessageBox.information(self,"无法打开结果",str(exc))

    def show_table(self,*args):
        from insights import NOTES
        name=self.view.currentText()
        self.show_dates()
        if name not in self.tables: return
        headers,rows=self.tables[name]
        self.table.fill(headers,rows)
        self.total.setText(f"本表 {len(rows)} 条")
        self.focus_changed()
        text=NOTES[name]
        if not self.history: text="还没有成功记录。在主窗口下载或离线整理文章后，回到这里即可分析。"
        elif not rows and name=="阅读变化": text="需要在不同任务中多次取得同一链接的阅读量。续传沿用原值，不会增加观测次数。"
        elif not rows: text="当前没有匹配记录。"+text
        if name in ("编辑统计","标题短语","发布时间","前后期对比"):
            text+=" 占比按本组确认达标篇数除以本组全部篇数计算。达标未知含阅读未知，两项不能相加。"
        self.explain.setText(text)
        self.explain.setToolTip(text)

    def save_workbook(self):
        from insights import export_analysis
        if not self.tables: return
        try:
            self.exported=export_analysis(self.base,self.tables,"  ·  ".join((self.filter_summary,self.summary.full_text,self.source_scope.full_text)))
            self.open_report.setEnabled(True)
            self.local.setText("分析表已保存　"+str(self.exported))
        except Exception as exc:
            QMessageBox.information(self,"分析表未保存","请检查保存目录的剩余空间或写入权限。\n"+str(exc))
