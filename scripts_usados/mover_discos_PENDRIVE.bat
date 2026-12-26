@echo off
setlocal
chcp 65001 >nul
rem Ordena los discos (.dsk .mgt .scl .trd) de 01 AÑOS de FE del PENDRIVE en carpetas DISCOS,
rem con las mismas reglas que se aplicaron en C:. Primero simula y pregunta.

cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
rem La carpeta FE se busca con la versión que tenga en el nombre (ZX_vXX.XX_FE)
set "FE="
for %%B in ("P:\TOSEC-ZX" "P:\." "\\Nasflk01\SSDEXT01\TOSEC-ZX") do if not defined FE for /f "usebackq delims=" %%P in (`call "%PY%" versiones.py FE "%%~B"`) do set "FE=%%P"
if not defined FE (
  echo No encuentro la carpeta FE del pendrive.
  goto fin
)
echo Carpeta FE del pendrive: "%FE%"

echo.
echo  === Discos a DISCOS en 01 AÑOS del pendrive (SIMULACION, no se mueve nada) ===
"%PY%" mover_discos_anios.py "%FE%"
if errorlevel 1 goto fin
echo.
set "RESP="
set /p "RESP=Mover estos discos en el pendrive? (S/N): "
if /I not "%RESP%"=="S" (
  echo No se ha tocado nada.
  goto fin
)
"%PY%" mover_discos_anios.py "%FE%" --aplicar

:fin
echo.
pause
endlocal
