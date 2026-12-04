@echo off
setlocal
chcp 65001 >nul
rem Interactive launcher. Call scripts\x_download.py directly for CLI arguments.
if defined DOWNLOADER_PYTHON (
    "%DOWNLOADER_PYTHON%" -X utf8 "%~dp0scripts\x_download.py"
) else if defined WORKBENCH_PYTHON (
    "%WORKBENCH_PYTHON%" -X utf8 "%~dp0scripts\x_download.py"
) else (
    py.exe -3 -X utf8 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
    if errorlevel 1 (
        python.exe -X utf8 "%~dp0scripts\x_download.py"
    ) else (
        py.exe -3 -X utf8 "%~dp0scripts\x_download.py"
    )
)
set "DOWNLOAD_RESULT=%ERRORLEVEL%"
if not defined WORKBENCH_NO_PAUSE pause
exit /b %DOWNLOAD_RESULT%
