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
echo ดึง 200 โพสต์ล่าสุดพร้อมรูปขนาดเต็ม (ใช้เวลาประมาณ 1-2 ชั่วโมง)
echo ** ต้องปิดหน้าต่าง 5_run_every_30min ก่อน **
.venv\Scripts\python.exe fb_scraper.py pilot 200
pause
