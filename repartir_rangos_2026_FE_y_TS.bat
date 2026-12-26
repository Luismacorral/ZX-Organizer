@echo off
setlocal
chcp 65001 >nul
rem Año 2026: pasa de 4 a 6 rangos alfabéticos, IGUALES en FE y en TS:
rem    123-C, D-F, G-L, M-P, Q-S, T-Z
rem FE: carpeta del año (no se tocan _DISCOS ni _READY64).
rem TS: dentro de cada tipo que ya tenga rangos (TAPs...).
rem Se aplica en C:, el NAS, el pendrive y el disco externo H: (si está conectado).
rem Primero simula y pregunta. Nunca sobrescribe.
cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set CORTES=--cortes 123-C,D-F,G-L,M-P,Q-S,T-Z
set "XFE="
set "XTS="
rem H: se busca con la versión que tenga en el nombre (ZX_vXX.XX_FE / _TS)
for /f "usebackq delims=" %%P in (`call "%PY%" versiones.py FE "H:\Spectrum"`) do set XFE=--extra "%%P"
for /f "usebackq delims=" %%P in (`call "%PY%" versiones.py TS "H:\Spectrum"`) do set XTS=--extra "%%P"

echo.
echo  === FE 2026 (SIMULACION, no se mueve nada) ===
"%PY%" repartir_rangos_ts.py --coleccion FE --anio 2026 %CORTES% %XFE%
echo.
echo  === TS 2026 (SIMULACION, no se mueve nada) ===
"%PY%" repartir_rangos_ts.py --coleccion TS --anio 2026 %CORTES% %XTS%
echo.
set "RESP="
set /p "RESP=Aplicarlo en FE y TS (C:, NAS, pendrive y H:)? (S/N): "
if /I not "%RESP%"=="S" (
  echo No se ha tocado nada.
  goto fin
)
"%PY%" repartir_rangos_ts.py --coleccion FE --anio 2026 %CORTES% %XFE% --aplicar
"%PY%" repartir_rangos_ts.py --coleccion TS --anio 2026 %CORTES% %XTS% --aplicar
echo.
echo Hecho. Reinicia el servidor de ZX Organizer (run_backend.bat).
:fin
echo.
pause
endlocal
