# Uses isolated offline fixtures.
param([string]$Python = "")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$build = Join-Path $root ".build-env"
$src = Join-Path $root 'src'
$readerSource = Join-Path $src 'reader'
$tests = Join-Path $root 'tests'
if (-not $Python) { $Python = Join-Path $build 'Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Missing Python environment. See docs/build.md." }
$Python = (Get-Item -LiteralPath $Python).FullName
[void][IO.Directory]::CreateDirectory($build)
$fx = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319"
$wpf = Join-Path $fx "WPF"
$test = Join-Path $build "TestReader.exe"
& "$fx\csc.exe" /nologo /target:exe /optimize+ /platform:x64 /main:TestReader /codepage:65001 /out:"$test" /reference:"$wpf\UIAutomationClient.dll" /reference:"$wpf\UIAutomationTypes.dll" /reference:"$wpf\WindowsBase.dll" /reference:"$fx\System.Web.Extensions.dll" /reference:"$fx\System.Web.dll" /reference:"$fx\Accessibility.dll" "$readerSource\Desktop.cs" "$readerSource\WechatReader.cs" "$readerSource\PublicMedia.cs" "$readerSource\QuietAction.cs" "$readerSource\ReadingWindow.cs" "$readerSource\FocusGuard.cs" "$tests\test_reader.cs"
if($LASTEXITCODE -ne 0){throw "Could not build reader checks."}
& $test
if($LASTEXITCODE -ne 0){throw "Reader checks failed."}
$previous = $env:PYTHONPATH
try {
    # The isolated crash-recovery test starts a second Python interpreter.
    $env:PYTHONPATH = $src
    & $Python -B -X utf8 -m unittest discover -s "$tests" -p 'test_*.py'
    if ($LASTEXITCODE -ne 0) { throw "Python checks failed." }
} finally {
    $env:PYTHONPATH = $previous
}
