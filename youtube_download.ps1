# Standalone downloader: use a compatible installed Python, without Studio setup.
param(
    [Parameter(ValueFromRemainingArguments=$true)]
    [string[]]$Arguments
)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$explicitPython = if ($env:DOWNLOADER_PYTHON) { $env:DOWNLOADER_PYTHON } else { $env:WORKBENCH_PYTHON }
$candidates = @()
if ($explicitPython) {
    $candidates += $explicitPython
} else {
    # PATH may contain an activated environment; the probe below rejects it.
    foreach ($name in @('python.exe', 'python3.exe')) {
        $candidates += @(Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue |
            Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\*' } |
            ForEach-Object { $_.Source })
    }
    foreach ($version in @('314', '313', '312', '311', '310')) {
        $candidates += Join-Path $env:LOCALAPPDATA "Programs\Python\Python$version\python.exe"
    }
}
$downloaderPython = $null
foreach ($candidate in ($candidates | Select-Object -Unique)) {
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
    $probe = 'import sys; sys.exit(sys.version_info < (3, 10))'
    if (-not $explicitPython) { $probe += ' if sys.prefix == sys.base_prefix else sys.exit(1)' }
    try {
        & $candidate -X utf8 -c $probe 2>$null
        if ($LASTEXITCODE -eq 0) { $downloaderPython = $candidate; break }
    } catch { continue }
}
if (-not $downloaderPython) {
    Write-Host 'A working Python 3.10+ is required. Set DOWNLOADER_PYTHON to its full executable path.'
    exit 1
}
if ($env:WORKBENCH_CH3_ENTRY -eq '1') {
    if (-not ($Arguments | Where-Object { $_ -in @('-h', '--help', '--list-my-safe-zone', '--playback-stdin', '--set-login') })) {
        $ch3Runtime = Join-Path $PSScriptRoot '.runtime\ch3-downloader'
        $ch3Python = Join-Path $ch3Runtime 'Scripts\python.exe'
        [System.IO.Directory]::CreateDirectory($ch3Runtime) | Out-Null
        try {
            $ch3SetupLock = [System.IO.File]::Open((Join-Path $ch3Runtime '.setup.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
        } catch [System.IO.IOException] {
            Write-Host 'Another CH3+ launcher is preparing the browser dependency. Use its window.'
            exit 1
        }
        try {
            if (-not (Test-Path -LiteralPath $ch3Python -PathType Leaf)) {
                Write-Host 'Preparing the CH3+ browser environment...'
                & $downloaderPython -X utf8 -m venv $ch3Runtime
                if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            }
            $ch3Ready = $false
            try {
                & $ch3Python -X utf8 -c 'import playwright.sync_api' 2>$null
                $ch3Ready = $LASTEXITCODE -eq 0
            } catch { }
            if (-not $ch3Ready) {
                Write-Host 'Installing the CH3+ browser dependency...'
                & $ch3Python -X utf8 -m pip --isolated --disable-pip-version-check install --force-reinstall --index-url https://pypi.org/simple/ 'playwright>=1.50,<2'
                if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            }
        } finally {
            $ch3SetupLock.Dispose()
        }
        $downloaderPython = $ch3Python
    }
    & $downloaderPython -X utf8 (Join-Path $PSScriptRoot 'scripts\ch3_download.py') @Arguments
} else {
    & $downloaderPython -X utf8 (Join-Path $PSScriptRoot 'scripts\downloader.py') @Arguments
}
exit $LASTEXITCODE
