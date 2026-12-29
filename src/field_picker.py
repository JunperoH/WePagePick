"""Choose the data columns separately from the regular article file formats."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QGridLayout, QScrollArea, QVBoxLayout, QWidget,
                               QInputDialog, QMessageBox, QSizePolicy, QComboBox)

from columns import GROUPS, PRESETS, SPECS, TRIO, labels
from widgets import Check, Combo, SmallText, button, frame, label, row
from taskstore import Store, database
from manager import ERRORS, ask


class FieldPicker(QDialog):
    def __init__(self, parent, selected=(), unavailable=()):
        super().__init__(parent)
        self.unavailable=set(unavailable)
        self.setWindowTitle("自选字段 · 拾页")
        self.setStyleSheet("""
            QDialog, QWidget#choices {background:white}
            QPushButton:focus {border:2px solid #19745F}
            QPushButton[active="true"] {color:#096453;background:#E8F5F0;border:1px solid #75B3A2}
            QLabel#context {color:#496361;font-size:13px}
        """)
        self.setMinimumSize(465,400)
        self.resize(565,min(655,self.screen().availableGeometry().height()-50))
        layout=QVBoxLayout(self)
        layout.setContentsMargins(23,20,23,19)
        layout.setSpacing(12)
        layout.addLayout(row(label("选择导出字段","title"),None,label("Excel 明细  ·  离线表格","context")))
        self.presets=[]
        shortcuts=[]
        for name,keys in PRESETS:
            b=button(name)
            b.setAutoDefault(False)
            if self.unavailable.intersection(keys):
                b.setEnabled(False)
                b.setToolTip("旧结果没有保存此预设所需的全部字段。")
            b.clicked.connect(lambda checked=False,cols=keys:self.set_keys(cols))
            self.presets.append((b,keys))
            shortcuts.append(b)
        layout.addLayout(row(*shortcuts,None,gap=7))
        self.template=Combo(["我的模板"])
        self.template.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.template.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self.template.setAccessibleName("已保存的字段模板")
        self.template.setToolTip("选择模板即可套用。模板随「保存到」目录保留。")
        self.template.activated.connect(self.use_template)
        self.save_as=button("保存为模板")
        self.save_as.clicked.connect(self.save_template)
        self.remove=button("删除模板","flat")
        self.remove.clicked.connect(self.remove_template)
        for ctl in (self.remove,self.save_as): ctl.setAutoDefault(False)
        layout.addLayout(row((self.template,1),self.save_as,self.remove,gap=7))
        self.templates={}
        self.load_templates()
        layout.addWidget(frame("line"))
        area=QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        panel=QWidget()
        panel.setObjectName("choices")
        area.setWidget(panel)
        layout.addWidget(area,1)
        grid=QGridLayout(panel)
        grid.setContentsMargins(1,0,5,1)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.checks={}
        n=0
        for title,items in GROUPS:
            if n:
                grid.setRowMinimumHeight(n,3)
                n+=1
            grid.addWidget(label(title,"label"),n,0,1,3)
            n+=1
            for i,(key,caption,_) in enumerate(items):
                ch=Check(caption)
                ch.setAccessibleName(caption)
                if key in self.unavailable:
                    ch.setEnabled(False)
                    ch.setToolTip("旧结果中没有保存该字段。")
                ch.toggled.connect(self.update_choice)
                self.checks[key]=ch
                grid.addWidget(ch,n+i//3,i%3)
            n+=(len(items)+2)//3
        self.checks["editor"].setToolTip("优先保留原文编辑。仅有责任编辑时，在姓名后注明该角色。")
        self.checks["body"].setToolTip("只在表格中保留正文文字，不生成逐篇文件或下载配图。")
        self.checks["raw"].setToolTip("文章公开标明的署名片段，可能包含多个角色。")
        grid.setRowStretch(n,1)
        for col in range(3):
            grid.setColumnStretch(col,1)
        if self.unavailable:
            layout.addWidget(label("灰色字段未保存在这份旧结果里。","context",True))
        layout.addWidget(frame("line"))
        self.preview=SmallText("","accent")
        self.hint=label("","context",True)
        self.hint.setMinimumHeight(37)
        layout.addWidget(self.preview)
        layout.addWidget(self.hint)
        self.toggle=button("全选","flat")
        self.toggle.setAutoDefault(False)
        self.toggle.clicked.connect(lambda:self.set_keys(tuple(SPECS)))
        clear=button("清空","flat")
        clear.setAutoDefault(False)
        clear.clicked.connect(lambda:self.set_keys(()))
        back=button("取消")
        back.setAutoDefault(False)
        back.clicked.connect(self.reject)
        self.apply=button("应用字段","primary")
        self.apply.setDefault(True)
        self.apply.setMinimumHeight(38)
        self.apply.clicked.connect(self.accept)
        layout.addLayout(row(self.toggle,clear,None,back,self.apply,gap=6))
        self.set_keys(selected or TRIO)

    def template_base(self):
        if not self.parent() or not hasattr(self.parent(),"dest"):
            raise ValueError("请在主窗口中设置保存位置。")
        return self.parent().dest()

    def load_templates(self,chosen=""):
        try:
            base=self.template_base()
            if database(base).is_file():
                with Store(base) as store: self.templates=store.templates()
        except ERRORS:
            self.template.setToolTip("请检查主窗口的保存位置。")
        self.template.clear()
        self.template.addItem("选择我的模板" if self.templates else "还没有自定义模板")
        for name,keys in self.templates.items():
            self.template.addItem(name)
            self.template.setItemData(self.template.count()-1,labels(keys),Qt.ToolTipRole)
        self.template.setCurrentIndex(max(0,self.template.findText(chosen)))
        self.template.setEnabled(bool(self.templates))
        self.remove.setEnabled(self.template.currentIndex()>0)

    def use_template(self,index):
        self.remove.setEnabled(index>0)
        if index<=0: return
        keys=self.templates[self.template.itemText(index)]
        if self.unavailable.intersection(keys):
            QMessageBox.information(self,"缺少字段","原结果缺少部分字段。请选择其他模板或手动选择。")
            self.template.setCurrentIndex(0)
            self.remove.setEnabled(False)
            return
        self.set_keys(keys)

    def save_template(self):
        prompt=QInputDialog(self)
        prompt.setWindowTitle("保存字段组合")
        prompt.setLabelText("模板名（最多 30 字），例如「编辑周报」")
        prompt.setOkButtonText("保存")
        prompt.setCancelButtonText("取消")
        if self.template.currentIndex()>0: prompt.setTextValue(self.template.currentText())
        if prompt.exec()!=QDialog.Accepted: return
        name=prompt.textValue().strip()
        if name in self.templates and not ask(self,"更新模板","替换已有模板「"+name+"」的字段？"): return
        try:
            with Store(self.template_base()) as store: store.save_template(name,self.keys())
            self.load_templates(name)
        except ERRORS as exc: QMessageBox.information(self,"模板未保存",str(exc))

    def remove_template(self):
        name=self.template.currentText()
        if self.template.currentIndex()<=0 or not ask(self,"删除模板","只删除字段模板「"+name+"」？已创建的任务不受影响。"): return
        try:
            with Store(self.template_base()) as store: store.remove_template(name)
            self.load_templates()
        except ERRORS as exc: QMessageBox.information(self,"未删除模板",str(exc))

    def keys(self):
        return tuple(k for k,c in self.checks.items() if c.isChecked())

    def set_keys(self,keys):
        for k,c in self.checks.items():
            c.blockSignals(True)
            c.setChecked(k in keys and k not in self.unavailable)
            c.blockSignals(False)
        self.update_choice()

    def update_choice(self,*args):
        keys=self.keys()
        self.apply.setEnabled(bool(keys))
        self.save_as.setEnabled(bool(keys))
        if self.template.currentIndex()>0 and set(keys)!=set(self.templates.get(self.template.currentText(),())):
            self.template.setCurrentIndex(0)
            self.remove.setEnabled(False)
        self.toggle.setEnabled(len(keys)<len(SPECS)-len(self.unavailable))
        self.preview.setText(f"已选 {len(keys)} 列　"+labels(keys) if keys else "请选择至少一个字段")
        if "body" in keys:
            hint="正文将随所选字段写入表格。需要逐篇保存文件时，请使用常规下载。"
        elif "editor" in keys or "responsible_editor" in keys:
            hint="提取署名时会读取原文，不保存正文。未找到的署名和阅读量会标为「未知」。"
        else:
            hint="仅输出勾选的字段，不保存正文或配图。缺少的信息会标为「未知」。"
        self.hint.setText(hint)
        for b,cols in self.presets:
            b.setProperty("active",keys==cols)
            b.style().unpolish(b)
            b.style().polish(b)
            b.update()
