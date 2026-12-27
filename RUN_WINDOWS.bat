@echo off
setlocal
cd /d "%~dp0"
echo ================================================
echo Twiggy Genie - Windows local setup and run
echo ================================================
py -3.12 --version >nul 2>&1
if errorlevel 1 (
  echo Python 3.12 was not found. Install Python 3.12 and enable "Add Python to PATH".
  pause
  exit /b 1
)
if not exist .venv (
  echo Creating virtual environment...
  py -3.12 -m venv .venv
  if errorlevel 1 goto failed
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
if errorlevel 1 goto failed
pip install -r requirements.txt
if errorlevel 1 goto failed
if not exist .env copy .env.example .env >nul
echo.
echo Opening Twiggy Genie at http://127.0.0.1:8000
echo Press Ctrl+C to stop the server.
python -m uvicorn app.main:app --reload
exit /b 0
:failed
echo Setup failed. Review the error above and check your Python/network installation.
pause
exit /b 1
