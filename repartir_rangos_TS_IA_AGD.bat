@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0backend"
call "%~dp0backend\.venv\Scripts\activate.bat"
set CARPETAS=--carpeta "04 SELECCIONES/_MOTORES & IA/IA" --carpeta "04 SELECCIONES/_MOTORES & IA/AGD"
echo.
echo  === Reparto de IA y AGD en TS (SIMULACION, no se mueve nada) ===
echo.
python repartir_rangos_ts.py %CARPETAS% --rangos 3 %*
echo.
set /p RESP=Aplicar este reparto en LOCAL y NAS? (S/N): 
if /I "%RESP%"=="S" (
  python repartir_rangos_ts.py %CARPETAS% --rangos 3 --aplicar %*
) else (
  echo No se ha tocado nada.
)
pause
endlocal
