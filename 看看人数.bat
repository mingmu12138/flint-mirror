@echo off
chcp 65001 >nul
title Flint Mirror - DAU
cd /d "%~dp0"
if not exist ".venv313\Scripts\python.exe" (
    echo [!] .venv313 missing next to this file.
    echo     Move this .bat back into the Flint Mirror folder.
    pause
    exit /b 1
)
".venv313\Scripts\python.exe" -X utf8 tool\dau.py
echo.
echo ---------------------------------------------
pause
