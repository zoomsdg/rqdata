@echo off
rem Windows Task Scheduler entry for the strength alerts.
rem Set RC_PYTHON before calling this file to choose another interpreter.
setlocal
chcp 65001 >nul

call :run "%~1" >>"%~dp0strength_mail_task.log" 2>&1
exit /b %errorlevel%

:run
echo [%date% %time%] START %~nx0 %~1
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
if /i "%~1"=="--check" (
  "%RC_PYTHON%" -c "import strength_mail, strength, sys; print('Imports OK:', sys.executable)"
) else (
  "%RC_PYTHON%" -u "%~dp0strength_mail.py"
)

set "EXIT_CODE=%ERRORLEVEL%"
echo [%date% %time%] END exit_code=%EXIT_CODE%
exit /b %EXIT_CODE%
