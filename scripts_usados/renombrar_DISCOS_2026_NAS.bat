@echo off
setlocal
chcp 65001 >nul
rem FE, año 2026: renombra DISCOS a _DISCOS en el NAS, el pendrive y el disco externo H:
rem (en C: ya está hecho). Primero simula y pregunta.
cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "EXTRA="
for /f "usebackq delims=" %%P in (`call "%PY%" versiones.py FE "H:\Spectrum"`) do set EXTRA=--extra "%%P"

echo.
echo  === DISCOS a _DISCOS en 2026 (SIMULACION) ===
"%PY%" renombrar_discos_anio.py 2026 %EXTRA%
echo.
set "RESP="
set /p "RESP=Aplicarlo? (S/N): "
if /I not "%RESP%"=="S" (
  echo No se ha tocado nada.
  goto fin
)
"%PY%" renombrar_discos_anio.py 2026 %EXTRA% --aplicar
:fin
echo.
pause
endlocal
