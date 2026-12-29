@echo off
rem Windows Task Scheduler entry: run daily at 17:30 and 09:00 (Asia/Shanghai).
rem Set KONGJUN_PYTHON to choose the interpreter; defaults to venv\Scripts\python.exe, then python.
setlocal
cd /d "%~dp0"
if "%KONGJUN_PYTHON%"=="" (
  if exist "venv\Scripts\python.exe" (set "KONGJUN_PYTHON=venv\Scripts\python.exe") else (set "KONGJUN_PYTHON=python")
)
set PYTHONIOENCODING=utf-8
"%KONGJUN_PYTHON%" -m kongjun_signals produce %*
exit /b %ERRORLEVEL%
