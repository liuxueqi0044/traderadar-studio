@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
    where uv >nul 2>nul
    if errorlevel 1 (
        py -3.12 -m venv .venv || goto failed
    ) else (
        uv venv --python 3.12 .venv || goto failed
    )
)
".venv\Scripts\python.exe" -c "from importlib.metadata import version; from pathlib import Path; import sys; sys.exit(any(version(n)!=v for n,v in (l.split('==') for l in Path('requirements.txt').read_text().splitlines() if '==' in l)))" >nul 2>nul
if errorlevel 1 (
    where uv >nul 2>nul
    if errorlevel 1 (
        ".venv\Scripts\python.exe" -m ensurepip || goto failed
        ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
    ) else (
        uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt || goto failed
    )
)
".venv\Scripts\python.exe" run.py %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo TradeRadar could not start. Check Python 3.12, dependencies, and the port above.
pause
exit /b 1
