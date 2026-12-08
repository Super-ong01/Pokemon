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
echo อ่านชื่อการ์ดบนรูป (OCR) - ครั้งแรกอาจใช้เวลาหลายนาที ครั้งต่อไปจะอ่านเฉพาะรูปใหม่
.venv\Scripts\python.exe card_match.py ocr
echo ระบุการ์ดใบไหนเป๊ะๆ (ชุด+เลขการ์ด) โดยเทียบรูปกับรูปต้นฉบับ - ครั้งแรกโหลดรูปต้นฉบับ อาจใช้ 10-20 นาที
.venv\Scripts\python.exe make_viewer.py 20
start "" "%~dp0viewer.html"
