@echo off
rem Windows Task Scheduler entry for the strength alerts.
rem Set RC_PYTHON before calling this file to choose another interpreter.
setlocal
chcp 65001 >nul

set "MODE=run"
if /i "%~1"=="--check" set "MODE=check"
call :run >>"%~dp0strength_alert_task.log" 2>&1
exit /b %errorlevel%

:run
echo [%date% %time%] START %~nx0 mode=%MODE%
cd /d "%~dp0" || exit /b 1

if "%RC_PYTHON%"=="" (
  if exist "venv\Scripts\python.exe" (
    set "RC_PYTHON=venv\Scripts\python.exe"
  ) else if exist "%LocalAppData%\Programs\Python\Python310\python.exe" (
    set "RC_PYTHON=%LocalAppData%\Programs\Python\Python310\python.exe"
  ) else (
    set "RC_PYTHON=D:\projects\.venv\Scripts\python.exe"
  )
)

rem Read NTFY_TOPIC and optional NTFY_TOKEN from .env via envconf.py.
set "NOTIFY_BACKEND=ntfy"
set "NTFY_SERVER=https://ntfy.sh"
set "NTFY_PRIORITY=high"

set "PYTHONIOENCODING=utf-8"
set "MPLBACKEND=Agg"

echo Python="%RC_PYTHON%"
set RUNNER="%~dp0strength_mail.py"
if "%MODE%"=="check" set RUNNER=-c "import sys, strength, strength_mail; p=strength.build_parser(); [print(p.parse_args(strength_mail.parse_command(c))) for c in sys.argv[1:]]"
"%RC_PYTHON%" -u %RUNNER% ^
  "python strength.py --pillar 化工 --mid 2 --freq 30m --window 3d --recent 1d" ^
  "python strength.py --pillar 焦煤钢矿 --mid 2 --freq 30m --window 3d --recent 1d" ^
  "python strength.py --pillar 能源 --mid 2 --freq 30m --window 3d --recent 1d" ^
  "python strength.py --pillar2 化工 --freq 30m --window 3d --recent 1d" ^
  "python strength.py --pillar2 焦煤钢矿 --freq 30m --window 3d --recent 1d" ^
  "python strength.py --pillar2 能源 --freq 30m --window 3d --recent 1d"

set "EXIT_CODE=%ERRORLEVEL%"
echo [%date% %time%] END exit_code=%EXIT_CODE%
exit /b %EXIT_CODE%
