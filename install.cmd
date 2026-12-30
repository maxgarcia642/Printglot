@echo off
rem Double-click this to install Printglot for yourself. It needs no administrator rights.
if not exist "%~dp0scripts\install.ps1" (
    echo Unpack the whole download first: right-click it, choose Extract All, and run this from the new folder.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" %*
pause
