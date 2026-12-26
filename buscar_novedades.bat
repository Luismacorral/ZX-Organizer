@echo off
setlocal
chcp 65001 >nul
rem Revisa ahora las novedades de itch.io (lo mismo que hace la tarea programada).
cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" novedades_cli.py %*
echo.
pause
endlocal
