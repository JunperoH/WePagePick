# 从源码运行、测试和打包

普通用户可直接[下载 1.5.0 便携包](https://github.com/JunperoH/WePagePick/releases/download/v1.5.0/WePagePick-v1.5.0-windows-x64.zip)。下面的步骤供需要修改或检查代码的人使用。命令在项目根目录的 **PowerShell 7** 窗口运行。

## 准备环境

使用 64 位 Windows 和 64 位 CPython 3.11。1.5.0 使用 Python 3.11.8、PySide6 Essentials 6.12.1 和 PyInstaller 6.22.3 构建。读取组件调用系统 .NET Framework 4.x 的 C# 编译器、WPF 与 UI Automation 库。若以下检查返回 False，请先检查系统的 .NET Framework 安装。

```powershell
Test-Path "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
Test-Path "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\WPF\UIAutomationClient.dll"
py -3.11 -m venv .build-env
$py = ".\.build-env\Scripts\python.exe"
& $py -m pip install -r requirements.txt
```

首次安装依赖需要访问相应的 Python 包源。已有独立 Python 环境时，可将 `$py` 设为该环境的 `python.exe` 完整路径。构建脚本会把生成文件放在项目内的 `.build-env`，无需全局安装。

## 测试与启动

```powershell
& .\scripts\test.ps1 -Python $py
& .\scripts\build.ps1 -BridgeOnly -Python $py
& $py -X utf8 .\src\main.py
```

- 测试脚本编译并运行读取组件的离线检查，再运行 Python 单元测试。测试使用模拟内容和临时文件，无需微信登录。
- `-BridgeOnly` 生成 `.build-env\WechatReader.exe`，源码模式通过它读取微信窗口。启动界面后可先用「本地存档」验证导出。
- 同一时间只运行一个拾页实例。需要验证真实微信时，请选用自己获准保存的公开文章。

## 构建 Windows 便携包

关闭用来测试的拾页窗口，再运行下面两行。构建与发布分开执行，脚本不会上传文件。

```powershell
& .\scripts\build.ps1 -Python $py
& $py -X utf8 .\scripts\package.py
```

第一个命令编译独立读取组件，生成图标，将程序打包为 `.build-env\dist\拾页内容分析版.exe`。第二个命令在 `dist` 下创建 `WePagePick-v1.5.0-windows-x64.zip` 和 `SHA256SUMS.txt`。打包输入限定为指定程序、离线说明、许可及第三方声明。可用 `--app` 指定已测试过的程序，`--destination` 指定发行文件夹。请用新的空目录保存另一份发行包。

在下载文件所在目录打开 PowerShell，可以按以下方法检查文件。若显示 False，请重新核对下载来源和版本。

```powershell
$expected = ((Get-Content -LiteralPath .\SHA256SUMS.txt -Raw) -split '\s+')[0]
$actual = (Get-FileHash -LiteralPath .\WePagePick-v1.5.0-windows-x64.zip -Algorithm SHA256).Hash
$actual -eq $expected
```

校验值对应指定版本实际发布的 ZIP。重新编译时，组件时间戳、模块标识符与压缩条目次序可能改变，因此重建文件的哈希值可能不同。

## 项目结构

| 位置 | 用途 |
| --- | --- |
| `src/main.py`、`src/window.py` | 桌面入口、命令行参数、主窗口 |
| `src/reader/` | Windows 微信公开界面的读取与窗口恢复 |
| `src/sources.py`、`src/public_web.py` | 电脑微信、公开网页与本地存档 |
| `src/engine.py`、`src/batch.py`、`src/taskstore.py` | 逐篇处理、任务队列和进度保存 |
| `src/bylines.py`、`src/columns.py`、`src/insights.py` | 公开署名、字段组合和统计口径 |
| `src/publish.py`、`src/reports.py`、`src/corpus.py` | 文章文件、Excel 与离线页面 |
| `tests/`、`scripts/` | 离线测试、构建和便携包生成 |
| `docs/`、`licenses/` | 图文说明与第三方许可文本 |

## 使用修改过的 Qt 库

1. 在独立环境安装其余依赖，在同一环境用兼容的自行构建版本替换 `PySide6_Essentials`、`shiboken6` 及相应 Qt 动态库和插件。保持 Python 版本、体系结构、导出符号和目录结构兼容。
2. 可直接在这个环境中运行 `src/main.py`。需要重新打包时，把 `-Python` 指向这个环境的解释器，运行前面的测试与构建命令。不要再用原始依赖文件覆盖已经修改的库。
3. 对应的上游源码、许可证和替换说明见[第三方声明](../THIRD_PARTY_NOTICES.md)。替换时请一并维护所分发组件的许可、源码和版本信息。

## 提交前检查

只提交应用代码、构建配置、合成测试、说明和许可证。请人工核对 `git diff --cached --stat` 以及实际变更内容。不要提交真实公众号存档、私人文章库、任务数据库、配置、调试日志或本机虚拟环境。二进制便携包通过 GitHub Releases 单独提供。
