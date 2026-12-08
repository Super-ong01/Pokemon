@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [!] ยังไม่ได้ติดตั้ง - เปิด 1_setup.bat ก่อน
  pause
  exit /b 1
)
.venv\Scripts\python.exe rules_extract.py
echo.
echo ผลลัพธ์: output\rule_listings.csv และ output\rule_report.txt
pause
