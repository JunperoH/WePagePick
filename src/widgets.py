"""Windows desktop presentation for 拾页."""
from PySide6.QtCore import Qt, QSize, QRect
from PySide6.QtGui import QColor, QPainter, QPen, QFontMetrics
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)
from artwork import icon


STYLE = """
QWidget{font-family:"Microsoft YaHei UI","Microsoft YaHei","Segoe UI";font-size:14px;color:#203336}
QWidget#main{background:#F2F5F5}
QFrame#banner{background:#FFFFFF;border:0;border-bottom:1px solid #DDE6E5}
QFrame#card{background:#FFFFFF;border:1px solid #DBE5E3;border-radius:14px}
QFrame#line{border:none;background:#E4EBEB;min-height:1px;max-height:1px}
QLabel{background:transparent;border:none}
QLabel#brand{font-size:23px;color:#103B36;font-weight:700}
QLabel#title{font-size:17px;font-weight:650;color:#172D30}
QLabel#subheading{font-size:15px;font-weight:600;color:#1B3838}
QLabel#muted{font-size:13px;color:#4C6362}
QLabel#caption{font-size:12px;color:#4C6362}
QLabel#label{font-size:13px;font-weight:600;color:#2A4142}
QLabel#accent{font-size:13px;color:#116F61;font-weight:600}
QLabel#stat{font-size:23px;font-weight:650;color:#153A3A}
QLabel#pill{font-size:12px;color:#226C60;font-weight:600;background:#E6F4EF;border-radius:10px;padding:4px 10px}
QLabel#pill[alert="true"]{color:#945C1D;background:#FFF0D9}
QFrame#strip{background:#F3F6F6;border-radius:9px;border:none}
QFrame#snapshot{background:#EFF7F4;border-radius:8px;border:1px solid #D8EBE5}
QPushButton{border-radius:7px;background:#FFFFFF;color:#2C4E4C;padding:6px 13px;border:1px solid #D4E0DE;font-size:13px;font-weight:550}
QPushButton:hover{background:#EDF7F4;border-color:#8DC5B9;color:#07594C}
QPushButton:pressed{background:#DEF1EB}
QPushButton:disabled{color:#93A7A7;background:#F7F9F9;border-color:#E1E9E7}
QPushButton#flat{border:none;background:transparent;color:#3E5E5B;padding:6px 9px}
QPushButton#flat:hover{background:#ECF4F2}
QPushButton#seg{border:1px solid transparent;background:transparent;border-radius:7px;color:#516B6C;font-size:13px;font-weight:500;padding:6px 2px}
QPushButton#seg:hover{background:#E7EFEE}
QPushButton#seg:checked{color:#0A695A;background:#FFFFFF;border-color:#C3DAD6;font-weight:650}
QPushButton#primary{background:#087863;border:1px solid #076F5B;border-radius:9px;color:white;font-size:15px;font-weight:650}
QPushButton#primary:hover{background:#096D5C}
QPushButton#primary:pressed{background:#035245}
QPushButton#primary[stopping="true"]{background:#AC5044;border-color:#AC5044}
QPushButton#primary:disabled{background:#8CABA5;border-color:#8CABA5}
QPushButton#primary[secondary="true"]{background:#FFFFFF;color:#116859;border:1px solid #96BEB4;font-size:14px}
QPushButton#primary[secondary="true"]:hover{background:#EDF7F4}
QPushButton#primary[secondary="true"]:disabled{background:#F7F9F9;color:#889A99;border-color:#DAE3E0}
QPushButton#link{background:transparent;color:#086959;font-weight:600;font-size:13px;border:none;padding:3px 6px}
QPushButton#link:hover{background:#E2F1EC}
QPushButton#link:disabled{color:#849995}
QPushButton#notice{background:#FFF4E3;color:#825016;padding:2px 8px;text-align:left;border:1px solid #F5DFBD;font-size:12px}
QPushButton#notice:hover{background:#FFECCF}
QPushButton#seg:disabled{color:#879C98}
QPushButton:focus, QPushButton#link:focus, QPushButton#seg:focus, QPushButton#flat:focus{border:1px solid #198571}
QLineEdit,QPlainTextEdit,QComboBox,QDateEdit{background:#FFFFFF;color:#1B3334;
 border:1px solid #C9D9D7;border-radius:7px;padding:6px 10px;selection-background-color:#0B7868;font-size:13px}
QLineEdit:focus,QPlainTextEdit:focus,QDateEdit:focus,QComboBox:focus{border:1px solid #128572;background:#FCFFFE}
QLineEdit:disabled,QPlainTextEdit:disabled,QComboBox:disabled,QDateEdit:disabled{background:#F4F7F6;color:#718785;border-color:#E0E8E6}
QComboBox::drop-down{width:24px;border:0}QComboBox::down-arrow{image:none;width:0;height:0}
QComboBox QAbstractItemView{border:1px solid #D8E6E3;outline:0;background:white;color:#163E3A;
selection-background-color:#E4F4ED;selection-color:#176251;padding:3px}
QComboBox QAbstractItemView::item{min-height:28px;padding:3px}
QCheckBox{font-size:13px;color:#294846;spacing:6px;background:transparent}
QCheckBox:disabled{color:#95A3A3}
QProgressBar{background:#E7EFED;border-radius:3px;border:0}
QProgressBar::chunk{background:#159279;border-radius:3px}
QListWidget{border:0;background:transparent;outline:0}
QListWidget::item{border-bottom:1px solid #ECF0EF;padding:0;border-radius:0}
QListWidget::item:hover{background:#F4FAF8}
QListWidget::item:selected{background:#EDF7F5}
QScrollArea{border:0;background:transparent}
QScrollBar:vertical{background:transparent;border:0;width:8px;margin:2px}
QScrollBar::handle:vertical{background:#A7C4BD;min-height:36px;border-radius:3px}
QScrollBar::handle:vertical:hover{background:#679990}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:none}
QToolTip{color:#233F3D;border:1px solid #BED3D0;background:white;padding:5px}
QCalendarWidget QWidget#qt_calendar_navigationbar{background:#0A6F60;color:white}
QCalendarWidget QToolButton{color:white}
"""


def label(text, kind=None, wrap=False):
    w=QLabel(text)
    w.setTextFormat(Qt.PlainText)
    if kind:
        w.setObjectName(kind)
    if wrap:
        w.setWordWrap(True)
    return w


def button(text, name=None, symbol=None):
    b=QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setMinimumHeight(34)
    if name:
        b.setObjectName(name)
    if symbol:
        b.setIcon(icon(symbol,"#FFFFFF" if name=="primary" else "#247669"))
        b.setIconSize(QSize(18,18))
    return b


def frame(kind):
    obj=QFrame()
    obj.setObjectName(kind)
    return obj


def row(*widgets,gap=10):
    layout=QHBoxLayout()
    layout.setContentsMargins(0,0,0,0)
    layout.setSpacing(gap)
    for obj in widgets:
        if obj is None:
            layout.addStretch(1)
        elif isinstance(obj,tuple):
            layout.addWidget(obj[0],obj[1])
        else:
            layout.addWidget(obj)
    return layout


def refresh(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def recovery_buttons(resume,retry,*,failed,pending,sealed,export=False,list_only=False):
    """Share the exact action scope between the result pane and task center."""
    retry.setEnabled(bool(failed and sealed and not export))
    retry.setText(f"只重试失败的 {failed} 篇" if failed and sealed else "只重试失败")
    retry.setToolTip(f"仅处理失败的 {failed} 篇。待处理的 {pending} 篇会保留原状态。" if failed and sealed else
                     "没有可单独重试的失败记录。阅读量或署名未知不会自动重试。")
    if export and sealed:
        text,detail="重新导出","请先关闭占用结果文件的程序，再根据原记录生成报告。"
    elif list_only:
        text,detail="重新读取列表","仅列表任务没有逐篇进度，继续时需要重新查找列表。"
    elif not sealed:
        text,detail="继续查找文章","原清单尚未确定，需要先重新查找，篇数暂时未知。"
    elif failed+pending:
        text=f"继续未完成的 {failed+pending} 篇"
        detail=f"原清单有 {failed} 篇失败、{pending} 篇待处理。沿用原条件并核对已保存的文件。"
    else:
        text,detail="继续整理结果","核对原清单和已完成文件，整理结果。"
    resume.setText(text)
    resume.setToolTip(detail)
    for b in (resume,retry):
        b.setStyleSheet("padding:4px 6px;font-size:13px")


class Combo(QComboBox):
    def __init__(self, labels):
        super().__init__()
        self.addItems(labels)
        self.setFixedHeight(37)
        self.setCursor(Qt.PointingHandCursor)
    def paintEvent(self,event):
        super().paintEvent(event)
        painter=QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#56716E"),1.6,Qt.SolidLine,Qt.RoundCap))
        x=self.width()-16
        y=self.height()//2
        painter.drawLine(x-4,y-2,x,y+2)
        painter.drawLine(x,y+2,x+4,y-2)
        painter.end()
    def wheelEvent(self,event):
        if self.hasFocus() and self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()


class Check(QCheckBox):
    def __init__(self,title,checked=False):
        super().__init__(title)
        self.setChecked(checked)
        self.setMinimumHeight(23)
        self.setCursor(Qt.PointingHandCursor)
    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text())+29,24)
    def minimumSizeHint(self):
        return self.sizeHint()
    def hitButton(self,pos):
        # The painted field is wider than the native indicator and label.
        return self.rect().contains(pos)
    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        active=self.isChecked()
        strong=("#117B68" if self.isEnabled() else "#9DB5B0")
        tint="#1B514B" if self.isEnabled() else "#879995"
        c=QColor(strong if active else "#A6BDB9" if not self.underMouse() else "#348878")
        y=(self.height()-16)//2
        p.setPen(QPen(c,1.3))
        p.setBrush(c if active else QColor("#FFFFFF"))
        p.drawRoundedRect(1,y,15,15,4,4)
        if active:
            p.setPen(QPen(QColor("white"),1.8,Qt.SolidLine,Qt.RoundCap))
            p.drawLine(4,y+8,7,y+11)
            p.drawLine(7,y+11,13,y+5)
        p.setPen(QColor(tint))
        p.drawText(QRect(23,0,self.width()-23,self.height()),Qt.AlignVCenter|Qt.AlignLeft,self.text())
        if self.hasFocus() and self.focusPolicy()!=Qt.NoFocus:
            p.setPen(QPen(QColor("#8EBCAF"),1,Qt.DotLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self.rect().adjusted(0,0,-1,-1))
        p.end()


class SmallText(QLabel):
    def __init__(self,text="",style="muted"):
        super().__init__()
        self.setObjectName(style)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.setMinimumWidth(24)
        self.setTextFormat(Qt.PlainText)
        self.setText(text)
    def setText(self,text):
        self.full_text=str(text)
        self.setToolTip(self.full_text)
        super().setText(self.fontMetrics().elidedText(self.full_text,Qt.ElideRight,max(15,self.width()-1)))
    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.setText(self.full_text)


class ResultWidget(QWidget):
    def __init__(self,data):
        super().__init__()
        main=QHBoxLayout(self)
        main.setContentsMargins(3,6,7,6)
        main.setSpacing(10)
        warning=(data.get("type")=="warning" or data.get("state") in ("未取到可保存正文","保存失败","部分格式失败","配图不全"))
        glyph=label("")
        glyph.setPixmap(icon("info" if warning else "done","#AD6C25" if warning else "#167C65").pixmap(20,20))
        left=QVBoxLayout()
        left.setContentsMargins(0,0,0,0)
        left.setSpacing(3)
        title=SmallText(data.get("title") or data.get("text",""),"label")
        fields=data.get("fields",())
        desc="  ·  ".join(v for v in [data.get("published","")[:10],
                               (("编辑 "+data["editor"]) if data.get("editor") else "未识别到编辑") if (data.get("analysis") and data.get("has_text")) or ("editor" in fields and not warning) else "",
                               ("阅读 "+data["read"]) if data.get("read") and (not fields or "read" in fields) else "",
                               f'配图 {data["images"]}/{data["wanted"]}' if data.get("wanted") and data.get("images") else "",
                               data.get("note","") if data.get("note")!="阅读量未知" else ""] if v)
        if warning and not desc:
            desc="详情见任务结果"
        left.addWidget(title)
        left.addWidget(SmallText(desc,"caption"))
        state=label(data.get("state","提醒"),"accent")
        if warning:
            state.setStyleSheet("color:#A66621")
        main.addWidget(glyph)
        main.addLayout(left,1)
        main.addWidget(state)
        self.setToolTip("\n".join(x for x in (title.full_text,desc) if x))
