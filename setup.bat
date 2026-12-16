@echo off
REM One-time setup for Windows. Needs Python 3.9 to 3.12 (python on PATH).
cd /d "%~dp0"
python -c "import sys; assert (3,9) <= sys.version_info[:2] <= (3,12), 'Python 3.9 to 3.12 required'" || goto :err
python -m venv .venv || goto :err
.venv\Scripts\python -m pip install --quiet --upgrade pip || goto :err
.venv\Scripts\python -m pip install --quiet -r requirements-dev.txt || goto :err
if not exist .env copy .env.example .env >nul
.venv\Scripts\python -m forensibot synth samples || goto :err
echo.
echo Setup done. Next: put your ANTHROPIC_API_KEY in .env, then run run_ui.bat (or run_demo.bat).
echo No API key? Text 0788802171 on WhatsApp to get one.
.venv\Scripts\python -m forensibot doctor
exit /b 0
:err
echo Setup failed. See the message above.
exit /b 1
