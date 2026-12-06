@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"
title BIST Analiz Web

".venv\Scripts\python.exe" -c "import pandas, requests" >nul 2>&1
if errorlevel 1 (
    echo Ilk kurulum yapiliyor, birkac dakika surebilir...
    if exist ".venv" rmdir /s /q ".venv"
    python -m venv .venv || (echo Python bulunamadi. python.org adresinden kurun. & pause & exit /b 1)
    ".venv\Scripts\python.exe" -m pip install -q pandas requests PySide6 pytest || (pause & exit /b 1)
)

echo Tarayici aciliyor. Programi kapatmak icin bu pencereyi kapatin.
".venv\Scripts\python.exe" -m bist_analiz.web.server
if errorlevel 1 pause
