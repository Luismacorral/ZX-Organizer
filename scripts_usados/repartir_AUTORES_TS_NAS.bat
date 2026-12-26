@echo off
setlocal
chcp 65001 >nul
rem Reparte AUTORES de 03 HOMEBREW (TS) en 123-F, G-O y P-Z en el NAS y en el pendrive,
rem igual que ya esta en C:. Primero simula y pregunta.
cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "ARGS=--carpeta "03 HOMEBREW/AUTORES" --rangos "123-F,G-O,P-Z""

echo.
echo  === Autores homebrew TS en rangos, NAS y pendrive (SIMULACION) ===
"%PY%" aplicar_rangos_nas.py %ARGS%
echo.
set "RESP="
set /p "RESP=Aplicarlo en el NAS y el pendrive? (S/N): "
if /I not "%RESP%"=="S" (
  echo No se ha tocado nada.
  goto fin
)
"%PY%" aplicar_rangos_nas.py %ARGS% --aplicar
:fin
echo.
pause
endlocal
