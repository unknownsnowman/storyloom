@echo off
rem ============================================================
rem  WenMo - start the API service (Windows cmd / double-click)
rem  Requires: PostgreSQL already running (see docs\SETUP.md)
rem  Usage:    start-api.cmd [--port 8760] [--reload]
rem ============================================================
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%"

if not exist "%ROOT%.venv\Scripts\python.exe" (
  echo [WenMo] .venv not found.
  echo         See docs\SETUP.md section 2 to create the environment.
  exit /b 2
)

if not exist "%ROOT%.env" (
  echo [WenMo] .env not found. Copy .env.example to .env and fill it in.
  exit /b 2
)

set "PYTHONPATH=%ROOT%src"
echo [WenMo] starting API (default http://127.0.0.1:8760, override with --port ^<n^>)
"%ROOT%.venv\Scripts\python.exe" -m wenmo.api %*
exit /b %ERRORLEVEL%
