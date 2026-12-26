@echo off
setlocal
chcp 65001 >nul
rem FE, año 2026: pasa de 4 a 6 rangos alfabéticos (123-C, D-F, G-L, M-P, Q-S, T-Z)
rem en C:, el NAS, el pendrive y el disco externo H: (si está conectado).
rem _DISCOS y _READY64 no se tocan. Primero simula y pregunta. Nunca sobrescribe.
cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "EXTRA="
if exist "H:\Spectrum\ZX_v41.11_FE\" set EXTRA=--extra "H:\Spectrum\ZX_v41.11_FE"
set ARGS=--coleccion FE --anio 2026 --rangos 6

echo.
echo  === FE 2026 en 6 rangos (SIMULACION, no se mueve nada) ===
"%PY%" repartir_rangos_ts.py %ARGS% %EXTRA%
echo.
set "RESP="
set /p "RESP=Aplicarlo en C:, NAS, pendrive y H:? (S/N): "
if /I not "%RESP%"=="S" (
  echo No se ha tocado nada.
  goto fin
)
"%PY%" repartir_rangos_ts.py %ARGS% %EXTRA% --aplicar
:fin
echo.
pause
endlocal
