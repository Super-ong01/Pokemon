@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [!] ยังไม่ได้ติดตั้ง หรือติดตั้งไม่สำเร็จ - เปิด 1_setup.bat ก่อน
  pause
  exit /b 1
)
set /p URL=วางลิงก์โพสต์ Facebook แล้วกด Enter: 
.venv\Scripts\python.exe fb_scraper.py post "%URL%"
pause
