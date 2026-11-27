@echo off
rem ============================================================
rem  WenMo - start the desktop workspace (Windows cmd / double-click)
rem  Requires: the API service is already running (start-api.cmd)
rem  Usage:    start-desktop.cmd
rem ============================================================
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%"

if not exist "%ROOT%.venv\Scripts\python.exe" (
  echo [WenMo] .venv not found.
  echo         See docs\SETUP.md section 2 to create the environment.
  exit /b 2
)

set "PYTHONPATH=%ROOT%src"
echo [WenMo] starting desktop workspace
echo         if the title bar shows "service: not connected", run start-api.cmd first
"%ROOT%.venv\Scripts\python.exe" -m wenmo.desktop %*
exit /b %ERRORLEVEL%
