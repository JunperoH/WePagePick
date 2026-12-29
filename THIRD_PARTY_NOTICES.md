# 第三方组件与许可声明

拾页 1.5.0 Windows x64 便携包使用了下列第三方软件。相应代码、库、插件及商标的权利属于各自的权利人，分别按上游条款提供。项目根目录的 MITNC-1.0 仅适用于拾页的原创部分。第三方软件不因随本程序分发而增加 MITNC-1.0 的限制。

## Qt 和 Qt for Python

本程序使用 The Qt Company Ltd. 及其他贡献者的 **Qt 6.12.1、PySide6 Essentials 6.12.1 和 Shiboken6 6.12.1**。发行包使用官方 Python 轮子提供的动态库及插件，未修改其源代码。所使用的 LGPL 组件按 **GNU Lesser General Public License version 3** 提供。随包提供 [LGPL v3 全文](licenses/LGPL-3.0-only.txt) 和 [GPL v3 全文](licenses/GPL-3.0-only.txt)。

- 对应版本的 [Qt 6.12.1 官方源码目录](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/) 包含 Qt Base、Qt SVG、Qt Image Formats、Qt Translations 等模块。可在该目录下载 `qtbase`、`qtsvg`、`qtimageformats`、`qttranslations` 对应的 `-everywhere-src-6.12.1` 源码包。
- [Qt for Python 6.12.1 官方源码目录](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/) 提供 PySide6 与 Shiboken6 对应版本的源码和构建文件。
- [Qt 第三方组件与署名](https://doc.qt.io/qt-6/licenses-used-in-qt.html) · [Qt for Python 许可说明](https://doc.qt.io/qtforpython-6/licenses.html) · [Qt LGPL 说明](https://www.qt.io/development/open-source-lgpl-obligations)

用户可以按适用许可修改及替换这些库，亦可为调试相关修改进行逆向工程。便携包启动时将动态库释放到临时目录。要持久使用修改后的库，可取用[与此版本对应的应用源码](https://github.com/JunperoH/WePagePick/tree/v1.5.0)，在兼容的 Python 环境中替换库后直接运行或重新生成便携程序。具体命令见[运行与构建说明](docs/build.md)。

## Python、文档输出与打包

| 组件 | 版本 | 本包所附许可及声明 |
| --- | --- | --- |
| [CPython](https://www.python.org/) | 3.11.8 | [PSF 及随附组件条款](licenses/Python.txt) |
| [Beautiful Soup](https://pypi.org/project/beautifulsoup4/) | 4.15.0 | [MIT](licenses/beautifulsoup4.txt) |
| [Soup Sieve](https://pypi.org/project/soupsieve/) | 4.1.6 | [MIT](licenses/soupsieve.txt) |
| [typing_extensions](https://pypi.org/project/typing-extensions/) | 4.16.0 | [Python 许可](licenses/typing_extensions.txt) |
| [charset-normalizer](https://pypi.org/project/charset-normalizer/) | 3.5.3 | [MIT](licenses/charset-normalizer.txt) |
| [Pillow](https://pypi.org/project/pillow/) | 13.0.0 | [Pillow、PIL 与随附图像库许可](licenses/pillow.txt) |
| [ReportLab](https://pypi.org/project/reportlab/) | 5.2.0 | [BSD 类许可](licenses/reportlab.txt) |
| [XlsxWriter](https://pypi.org/project/xlsxwriter/) | 3.3.7 | [BSD 2-Clause](licenses/xlsxwriter.txt) |
| [PyInstaller](https://pyinstaller.org/en/stable/license.html) | 6.22.3 | [引导程序和打包例外条款](licenses/pyinstaller.txt) |

CPython 运行环境使用 [SQLite](https://www.sqlite.org/copyright.html)、[OpenSSL](https://github.com/openssl/openssl/blob/openssl-3.0/LICENSE.txt) 和 libffi 等组件。相应声明可参阅上游资料和所附的 Python 许可文件。Windows 版所带的 Microsoft Visual C++ 运行库与 Universal CRT 等适用 Microsoft 各自的条款。

微信及相关服务的商标归相应权利人所有。拾页是独立项目，便携包不包含微信客户端、任何第三方公众号下载程序或真实公众号文章。
