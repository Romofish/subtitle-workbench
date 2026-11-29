@echo off
setlocal
chcp 65001 >nul
title CH3+ Downloader
set "WORKBENCH_CH3_ENTRY=1"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0youtube_download.ps1" %*
set "DOWNLOAD_RESULT=%ERRORLEVEL%"
if not defined WORKBENCH_NO_PAUSE (
    if "%~1"=="" (
        pause
    ) else if not "%DOWNLOAD_RESULT%"=="0" (
        pause
    )
)
exit /b %DOWNLOAD_RESULT%
