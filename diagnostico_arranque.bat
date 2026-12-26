@echo off
rem Arranca el servidor guardando todo lo que dice en registros\ARRANQUE.txt (para ver por que falla).
cd /d "%~dp0backend"
if not exist "%~dp0registros" mkdir "%~dp0registros"
echo Arrancando... (si se queda abierto, ciérralo a los 20 segundos)
set PYTHONIOENCODING=utf-8
"%~dp0backend\.venv\Scripts\python.exe" -X faulthandler "%~dp0backend\app.py" > "%~dp0registros\ARRANQUE.txt" 2>&1
echo.
echo Terminado. Salida guardada en registros\ARRANQUE.txt
pause
