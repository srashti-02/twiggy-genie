@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
  echo Run RUN_WINDOWS.bat first to install dependencies.
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
python -m pytest -q
if errorlevel 1 goto failed
python -m compileall -q app import_dataset.py evaluate_intents.py
if errorlevel 1 goto failed
python evaluate_intents.py --limit 40
if errorlevel 1 goto failed
echo.
echo All local project checks passed.
pause
exit /b 0
:failed
echo One or more checks failed. Read the error output above.
pause
exit /b 1
