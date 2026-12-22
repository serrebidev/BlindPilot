# Build BlindPilotSapi32.exe (32-bit) into packaging\, where BlindPilot.spec
# picks it up when present. Static C runtime, so the exe ships alone.
# Finds Visual Studio through vswhere; safe to re-run.
$ErrorActionPreference = 'Stop'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = (Resolve-Path (Join-Path $Here '..\..')).Path
$Out = Join-Path $Root 'packaging\BlindPilotSapi32.exe'

$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Test-Path $vswhere)) { throw 'vswhere not found: install Visual Studio Build Tools.' }
$VsPath = (& $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath | Select-Object -First 1)
if (-not $VsPath) { throw 'Visual C++ tools not found via vswhere.' }
$VcVars = Join-Path $VsPath 'VC\Auxiliary\Build\vcvarsall.bat'
if (-not (Test-Path $VcVars)) { throw "vcvarsall.bat not found under $VsPath" }

$Source = Join-Path $Here 'main.cpp'
# vcvarsall sets the environment for this process only through its batch
# file, so run cl inside one cmd invocation and surface its exit code. A
# temporary .bat keeps the quoting simple on every path shape.
$Bat = Join-Path $env:TEMP ('bp-sapi32-' + [guid]::NewGuid().ToString('N') + '.bat')
try {
    @(
        "@echo off",
        # vcvarsall builds `set` lines from PATH; a PATH longer than cmd's
        # line limit makes it fail before cl is ever found. cl needs none of
        # the caller's PATH, so start from the system floor.
        "set PATH=C:\Windows\System32;C:\Windows;C:\Windows\System32\Wbem",
        "call `"$VcVars`" x86 >nul",
        "cl /nologo /utf-8 /EHsc /O2 /MT /W3 /DUNICODE /D_UNICODE /D_WIN32_WINNT=0x0601 `"$Source`" /Fe:`"$Out`" ole32.lib sapi.lib",
        "exit /b %ERRORLEVEL%"
    ) | Set-Content -Encoding ascii -LiteralPath $Bat
    & cmd.exe /c $Bat
    if ($LASTEXITCODE -ne 0) { throw "cl failed with exit code $LASTEXITCODE" }
    if (-not (Test-Path -LiteralPath $Out)) { throw "cl reported success but $Out was not created" }
} finally {
    Remove-Item -LiteralPath $Bat -ErrorAction SilentlyContinue
}
Write-Output "Built $Out"
