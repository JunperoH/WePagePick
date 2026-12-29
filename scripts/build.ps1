param([string]$Destination = "", [switch]$BridgeOnly, [string]$Python = "")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$build = Join-Path $root ".build-env"
if(-not $Destination) { $Destination = Join-Path $build "dist" }
$fx = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319"
$wpf = Join-Path $fx "WPF"
$src = Join-Path $root 'src'
$readerSource = Join-Path $src 'reader'
if (-not $Python) { $Python = Join-Path $build 'Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Missing Python environment. See docs/build.md." }
$Python = (Get-Item -LiteralPath $Python).FullName
[void][IO.Directory]::CreateDirectory($build)
$component = if ($BridgeOnly) { $build } else { Join-Path $build "bundle-input" }
if (-not (Test-Path -LiteralPath $component)) {
    New-Item -Path $component -ItemType Directory -Force | Out-Null
}
$reader = Join-Path $component "WechatReader.exe"
$icon = Join-Path $build "Shiye.ico"
& "$fx\csc.exe" /nologo /target:exe /optimize+ /platform:x64 /codepage:65001 /out:"$reader" /reference:"$wpf\UIAutomationClient.dll" /reference:"$wpf\UIAutomationTypes.dll" /reference:"$wpf\WindowsBase.dll" /reference:"$fx\System.Web.Extensions.dll" /reference:"$fx\System.Web.dll" /reference:"$fx\Accessibility.dll" "$readerSource\Desktop.cs" "$readerSource\PublicMedia.cs" "$readerSource\QuietAction.cs" "$readerSource\ReadingWindow.cs" "$readerSource\FocusGuard.cs" "$readerSource\WechatReader.cs"
if($LASTEXITCODE -ne 0) { throw "Reader build failed." }
if($BridgeOnly){return}
$previous = $env:PYINSTALLER_CONFIG_DIR
$previousBytecode = $env:PYTHONDONTWRITEBYTECODE
try {
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $build "pyinstaller-cache"
    $env:PYTHONDONTWRITEBYTECODE = "1"
    & $Python -X utf8 -B "$src\make_icon.py" $icon
    if($LASTEXITCODE -ne 0){throw "Could not create application icon."}
    & $Python -X utf8 -B -m PyInstaller --onefile --windowed --noupx --noconfirm --log-level WARN --name "拾页内容分析版" --icon $icon --version-file "$PSScriptRoot\version.txt" --distpath $Destination --workpath "$build\work" --specpath $build --paths $src --add-binary "$reader;." --exclude-module tkinter --exclude-module PySide6.QtWebEngineWidgets --exclude-module webview --hidden-import reportlab.pdfbase._fontdata_enc_winansi --hidden-import PIL.JpegImagePlugin --hidden-import PIL.WebPImagePlugin --hidden-import PIL.AvifImagePlugin "$src\main.py"
    if($LASTEXITCODE -ne 0){throw "Packaging failed."}
    Get-Item -LiteralPath (Join-Path $Destination "拾页内容分析版.exe") | Select-Object FullName,Length,LastWriteTime
} finally {
    $env:PYINSTALLER_CONFIG_DIR = $previous
    $env:PYTHONDONTWRITEBYTECODE = $previousBytecode
}
