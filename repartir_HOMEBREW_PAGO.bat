@echo off
setlocal
chcp 65001 >nul
rem Reparte HOMEBREW PAGO (SELECCIONES\MISCELANEA) en dos rangos, 123-L y M-Z, IGUALES en FE y TS,
rem en C:, el NAS, el pendrive y el disco externo H: (si está). La subcarpeta de discos no se toca.
rem Primero simula y pregunta. Nunca sobrescribe.
cd /d "%~dp0backend"
set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "DFE=05 SELECCIONES/MISCELANEA/HOMEBREW PAGO"
set "DTS=04 SELECCIONES/MISCELANEA/HOMEBREW PAGO"
set "XFE="
set "XTS="
rem H: se busca con la versión que tenga en el nombre (ZX_vXX.XX_FE / _TS)
for /f "usebackq delims=" %%P in (`call "%PY%" versiones.py FE "H:\Spectrum"`) do set XFE=--extra "%%P"
for /f "usebackq delims=" %%P in (`call "%PY%" versiones.py TS "H:\Spectrum"`) do set XTS=--extra "%%P"

echo.
rem Dos rangos de letras enteras (21-12-2026: 123-L 129 archivos, M-Z 136)
set "CORTES=123-L,M-Z"
echo Rangos: %CORTES%
echo.
echo  === FE (SIMULACION, no se mueve nada) ===
"%PY%" repartir_rangos_ts.py --coleccion FE --carpeta "%DFE%" --cortes %CORTES% %XFE%
echo  === TS (SIMULACION, no se mueve nada) ===
"%PY%" repartir_rangos_ts.py --coleccion TS --carpeta "%DTS%" --cortes %CORTES% %XTS%
echo.
set "RESP="
set /p "RESP=Aplicarlo en FE y TS (C:, NAS, pendrive y H:)? (S/N): "
if /I not "%RESP%"=="S" (
  echo No se ha tocado nada.
  goto fin
)
"%PY%" repartir_rangos_ts.py --coleccion FE --carpeta "%DFE%" --cortes %CORTES% %XFE% --aplicar
"%PY%" repartir_rangos_ts.py --coleccion TS --carpeta "%DTS%" --cortes %CORTES% %XTS% --aplicar
echo.
echo Hecho. Reinicia el servidor de ZX Organizer (run_backend.bat).
:fin
echo.
pause
endlocal
