@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"

rem Ilk calistirmada veya sanal ortam bozuksa kurulum yap
".venv\Scripts\python.exe" -c "import PySide6, pandas" >nul 2>&1
if errorlevel 1 (
    echo Ilk kurulum yapiliyor, birkac dakika surebilir...
    if exist ".venv" rmdir /s /q ".venv"
    python -m venv .venv || (echo Python bulunamadi. python.org adresinden kurun. & pause & exit /b 1)
    ".venv\Scripts\python.exe" -m pip install -q pandas requests PySide6 pytest || (pause & exit /b 1)
)

start "" ".venv\Scripts\pythonw.exe" -m bist_analiz.ui.main_window
