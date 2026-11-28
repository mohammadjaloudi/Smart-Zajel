@echo off
setlocal
cd /d "%~dp0"
if not exist .env copy .env.example .env >nul
set "VENV_PYTHON=.venv\Scripts\python.exe"
if exist "%VENV_PYTHON%" goto install

set "PYTHON_OPTION="
if defined ZAJEL_PYTHON (
  "%ZAJEL_PYTHON%" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
  if not errorlevel 1 goto create
  echo ZAJEL_PYTHON must point to a working Python 3.10 or later executable.
  goto failed
)
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
  set "ZAJEL_PYTHON=py"
  set "PYTHON_OPTION=-3"
  goto create
)
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
  set "ZAJEL_PYTHON=python"
  goto create
)
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
  if exist "%%~fD\python.exe" (
    "%%~fD\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
    if not errorlevel 1 (
      set "ZAJEL_PYTHON=%%~fD\python.exe"
      goto create
    )
  )
)
echo Python 3.10 or later is required. Install Python or set ZAJEL_PYTHON to its executable.
goto failed

:create
"%ZAJEL_PYTHON%" %PYTHON_OPTION% -m venv .venv
if errorlevel 1 goto failed

:install
call :check_port
if errorlevel 11 goto failed
if errorlevel 10 exit /b 0
"%VENV_PYTHON%" -m pip --disable-pip-version-check install -r requirements.txt
if errorlevel 1 goto failed
"%VENV_PYTHON%" -m uvicorn app:app --host 127.0.0.1 --port 8000
if not errorlevel 1 exit /b 0
call :check_port
if errorlevel 11 goto failed
if errorlevel 10 exit /b 0
goto failed

:check_port
"%VENV_PYTHON%" "%~dp0check_running.py"
exit /b %errorlevel%

:failed
pause
exit /b 1
