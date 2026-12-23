@echo off
rem Windows: double-click to start. Needs Python 3.11+ from python.org
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if not exist .venv py -3 -m venv .venv || goto end
.venv\Scripts\pip install -q --disable-pip-version-check -r requirements.txt || goto end
.venv\Scripts\python zentap.py %*
:end
pause
