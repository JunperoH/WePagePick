"""Entry point for the self-contained desktop application."""
from __future__ import annotations

from argparse import ArgumentParser
import sys
import multiprocessing


def arguments(args):
    cmd=ArgumentParser(prog="拾页")
    cmd.add_argument("--source",choices=("account","wechat","web","local"),default="account")
    cmd.add_argument("--url",action="append")
    cmd.add_argument("--path",action="append")
    cmd.add_argument("--current",action="store_true")
    cmd.add_argument("--account-name", help="核对公众号全名，防止误用同窗的其他主页")
    cmd.add_argument("--reader-window", type=int, default=0, help="限定已选微信阅读窗口，需同时指定 --current 和 --account-name")
    cmd.add_argument("--output")
    cmd.add_argument("--words")
    search=cmd.add_mutually_exclusive_group()
    search.add_argument("--titles",action="store_true")
    search.add_argument("--bylines",action="store_true",help="只在明确署名中查找关键词")
    cmd.add_argument("--related",action="store_true",help="从单一公开文章的正文链接查找同号文章")
    cmd.add_argument("--all-words",action="store_true")
    cmd.add_argument("--period",choices=("全部时间","今天","近一周","近一个月","近一年"))
    cmd.add_argument("--start")
    cmd.add_argument("--end")
    cmd.add_argument("--formats")
    cmd.add_argument("--fields",help="自选明细列，例如 title,editor,read。生成 Excel 和离线表格，不生成单篇文件。")
    media=cmd.add_mutually_exclusive_group()
    media.add_argument("--text-only",action="store_true")
    media.add_argument("--images",action="store_true",help="在 HTML、Markdown 或 PDF 中保存可取得的配图")
    cmd.add_argument("--foreground",action="store_true")
    cmd.add_argument("--resume",action="store_true")
    resume=cmd.add_mutually_exclusive_group()
    resume.add_argument("--continue-task",help="在原保存位置继续指定的 1.4 或更新版任务编号")
    resume.add_argument("--retry-failed",help="在原保存位置只重试指定任务中的失败文章")
    resume.add_argument("--run-queue",action="store_true",help="按加入顺序执行本保存位置的待运行队列")
    cmd.add_argument("--list-only",action="store_true",help="仅导出公众号历史列表，缺少链接，不逐篇打开文章")
    cmd.add_argument("--run",action="store_true")
    cmd.add_argument("--minimized",action="store_true",help="与 --run 一起使用，开始时最小化拾页")
    cmd.add_argument("--exit-when-done",action="store_true")
    opts=cmd.parse_args(args)
    if opts.continue_task or opts.retry_failed or opts.run_queue:
        if (opts.url or opts.current or opts.path or opts.words or opts.account_name or opts.fields or opts.formats
                or opts.period or opts.start or opts.end or opts.resume or opts.reader_window or opts.list_only
                or opts.related or opts.foreground or opts.images or opts.text_only or opts.all_words or opts.bylines or opts.titles):
            cmd.error("任务中心始终使用已存条件，请仅指定任务编号、保存位置或队列。")
        opts.run=True
    return opts


def main():
    from PySide6.QtCore import QLockFile, QStandardPaths, Qt
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtGui import QFont
    from pathlib import Path
    from window import Window
    from artwork import icon
    app=QApplication([sys.argv[0]])
    app.setApplicationName("拾页")
    app.setOrganizationName("Shiye")
    app.setWindowIcon(icon("app"))
    app.setFont(QFont("Microsoft YaHei UI",10))
    app.setStyle("Fusion")
    lock=QLockFile(str(Path(QStandardPaths.writableLocation(QStandardPaths.TempLocation))/"Shiye-Wechat-Desktop-Reader.lock"))
    if not lock.tryLock(120):
        QMessageBox.information(None,"拾页已打开","请使用已经打开的拾页窗口，同一时间只运行一个下载任务。")
        return 2
    try:
        opts=arguments(sys.argv[1:]) if len(sys.argv)>1 else None
        window=Window(opts)
    except (ValueError,OSError) as exc:
        QMessageBox.warning(None,"请检查启动参数",str(exc))
        return 2
    if opts and opts.run and opts.minimized:
        window.setAttribute(Qt.WA_ShowWithoutActivating,True)
        window.showMinimized()
    else:
        window.show()
    rc=app.exec()
    if opts and opts.run and window.last and sys.stdout is not None:
        # Console diagnostics during local checks. The portable GUI has no console.
        result=window.last
        print(result.get("status",""),result.get("fatal") or result.get("message",""),flush=True)
        if result.get("root"):
            print(result["root"],flush=True)
    if opts and opts.run and not (window.last and window.last.get("ok") and not window.queue_errors):
        return 1
    return rc


if __name__=="__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
