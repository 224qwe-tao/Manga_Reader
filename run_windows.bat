@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Installing / checking Pillow...
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Failed to install dependencies. Please check that Python is installed.
  pause
  exit /b 1
)
echo.
echo Starting NAI Manga Reader...
python manga_reader_desktop.py
pause
