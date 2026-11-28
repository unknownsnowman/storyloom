@echo off
rem ============================================================
rem  WenMo - start the desktop workspace (default entry)
rem
rem  Default: Electron client (electron/). It probes its own backend
rem  first and only starts one when nothing is running yet.
rem  Fallback: Qt desktop (python -m wenmo.desktop) - kept until
rem  the Electron client passes the full capability matrix.
rem
rem  Usage:
rem    start-desktop.cmd                 Electron (falls back to Qt if not built)
rem    start-desktop.cmd --qt            Qt desktop
rem    start-desktop.cmd --electron      force Electron (fail loudly if missing)
rem    start-desktop.cmd --dry-run       print the resolved command, do not launch
rem    start-desktop.cmd --port 8761     extra args are passed through
rem ============================================================
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%"

set "WANT=auto"
set "DRY=0"
set "PASSTHRU="
:parse
if "%~1"=="" goto parsed
if /i "%~1"=="--qt" (
  set "WANT=qt"
  shift
  goto parse
)
if /i "%~1"=="--electron" (
  set "WANT=electron"
  shift
  goto parse
)
if /i "%~1"=="--dry-run" (
  set "DRY=1"
  shift
  goto parse
)
set "PASSTHRU=%PASSTHRU% %~1"
shift
goto parse
:parsed

set "ELECTRON_EXE=%ROOT%electron\node_modules\electron\dist\electron.exe"

if "%WANT%"=="qt" goto run_qt
if "%WANT%"=="electron" goto run_electron
if exist "%ELECTRON_EXE%" goto run_electron
echo [WenMo] Electron runtime not found - falling back to the Qt client.
echo         ^(build it with: cd electron ^&^& npm ci ^&^& npm run build^)
goto run_qt

:run_electron
if not exist "%ELECTRON_EXE%" (
  echo [WenMo] Electron runtime not found: %ELECTRON_EXE%
  echo         See electron\README.md - npm ci in electron\ first.
  exit /b 2
)
if "%DRY%"=="1" (
  echo [WenMo] target: electron
  echo [WenMo] command: "%ELECTRON_EXE%" .%PASSTHRU%
  exit /b 0
)
echo [WenMo] starting Electron client
echo         the client manages its own backend; set WENMO_MANAGED_API=0 to opt out
pushd "%ROOT%electron"
"%ELECTRON_EXE%" .%PASSTHRU%
set "CODE=%ERRORLEVEL%"
popd
exit /b %CODE%

:run_qt
if not exist "%ROOT%.venv\Scripts\python.exe" (
  echo [WenMo] .venv not found.
  echo         See docs\SETUP.md section 2 to create the environment.
  exit /b 2
)
set "PYTHONPATH=%ROOT%src"
if "%DRY%"=="1" (
  echo [WenMo] target: qt
  echo [WenMo] command: "%ROOT%.venv\Scripts\python.exe" -m wenmo.desktop%PASSTHRU%
  exit /b 0
)
echo [WenMo] starting Qt desktop client ^(fallback^)
echo         if the title bar shows "service: not connected", run start-api.cmd first
"%ROOT%.venv\Scripts\python.exe" -m wenmo.desktop%PASSTHRU%
exit /b %ERRORLEVEL%
