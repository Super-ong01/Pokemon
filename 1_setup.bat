@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py -3
if defined PY goto :havepy
set PLAT=
for /f "delims=" %%p in ('python -c "import sysconfig;print(sysconfig.get_platform())" 2^>nul') do set PLAT=%%p
if "%PLAT%"=="win-amd64" set PY=python
if "%PLAT%"=="win32" set PY=python
if "%PLAT%"=="win-arm64" set PY=python
if defined PY goto :havepy
echo.
echo [!] ไม่พบ Python ตัวมาตรฐานของ Windows
echo     Python ที่เครื่องนี้ใช้อยู่ (%PLAT%) เป็นแบบ MSYS2/MinGW ซึ่งติดตั้ง Playwright ไม่ได้
echo     ให้ติดตั้ง Python 3.12 จาก https://www.python.org/downloads/windows/
echo     แล้วเปิดไฟล์นี้ใหม่อีกครั้ง
pause
exit /b 1

:havepy
echo ใช้ Python: %PY%
if exist ".venv" rmdir /s /q ".venv"
%PY% -m venv .venv || goto :fail
if not exist ".venv\Scripts\python.exe" goto :fail
.venv\Scripts\python.exe -m pip install --upgrade pip || goto :fail
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto :fail
.venv\Scripts\python.exe -m playwright install chromium || goto :fail
echo.
echo ติดตั้งเสร็จแล้ว ต่อไปเปิด 2_login.bat
pause
exit /b 0

:fail
echo.
echo [!] ติดตั้งไม่สำเร็จ - คัดลอกข้อความด้านบนส่งให้ Claude
pause
exit /b 1
