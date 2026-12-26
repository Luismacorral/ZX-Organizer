@echo off
setlocal
chcp 65001 >nul
rem Revisa FE y TS en C:, NAS y pendrive:
rem  - carpetas de rango con corchetes duplicadas ([Q-Z] junto a Q-Z): junta el contenido en Q-Z
rem  - archivos sueltos en carpetas repartidas en rangos (p. ej. _SUPER SELECTION\S): los mete en su rango
rem Primero simula y pregunta. Nunca sobrescribe.
cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

echo.
echo  === Revisar rangos en C:, NAS y pendrive (SIMULACION) ===
"%PY%" revisar_rangos.py
echo.
set "RESP="
set /p "RESP=Aplicar estos cambios? (S/N): "
if /I not "%RESP%"=="S" (
  echo No se ha tocado nada.
  goto fin
)
"%PY%" revisar_rangos.py --aplicar
:fin
echo.
pause
endlocal
