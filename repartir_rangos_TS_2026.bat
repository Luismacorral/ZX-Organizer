@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0backend"
call "%~dp0backend\.venv\Scripts\activate.bat"
echo.
echo  === Reparto de rangos TS 2026 (SIMULACION, no se mueve nada) ===
echo.
python repartir_rangos_ts.py --anio 2026 --rangos 4 %*
echo.
set /p RESP=Aplicar este reparto en LOCAL y NAS? (S/N): 
if /I "%RESP%"=="S" (
  python repartir_rangos_ts.py --anio 2026 --rangos 4 --aplicar %*
) else (
  echo No se ha tocado nada.
)
pause
endlocal
