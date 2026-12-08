@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [!] ยังไม่ได้ติดตั้ง - เปิด 1_setup.bat ก่อน
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pip install -q -r requirements.txt
if not exist "api_key.txt" (
  echo [!] ยังไม่มีไฟล์ api_key.txt - สร้างไฟล์นี้แล้ววาง API key ลงไป 1 บรรทัด
  pause
  exit /b 1
)
.venv\Scripts\python.exe extract.py pilot
pause
