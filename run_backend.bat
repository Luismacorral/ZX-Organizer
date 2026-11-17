@echo off
setlocal
cd /d "%~dp0backend"
call "%~dp0backend\.venv\Scripts\activate.bat"
python "%~dp0backend\app.py"
pause
endlocal
