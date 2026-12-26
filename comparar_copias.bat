@echo off
setlocal
chcp 65001 >nul
rem Compara FE y TS de C: con el NAS (\\Nasflk01\retro\TOSEC-ZX).
rem No mira el pendrive del NAS ni H:/E:.
rem SOLO LEE: no mueve, no copia y no borra nada.
rem El resumen sale en pantalla; el detalle, en registros\COMPARAR_COPIAS_*.txt
cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
echo.
echo  Comparando C: con el NAS (puede tardar unos minutos por la red)...
"%PY%" comparar_copias.py
echo.
set "RESP="
set /p "RESP=Abrir el registro con el detalle? (S/N): "
if /I "%RESP%"=="S" (
  for /f "delims=" %%F in ('dir /b /o-d "%~dp0registros\COMPARAR_COPIAS_*.txt"') do (
    start "" notepad "%~dp0registros\%%F"
    goto fin
  )
)
:fin
endlocal
