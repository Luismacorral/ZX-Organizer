@echo off
setlocal
chcp 65001 >nul
rem Renombra DISCOS -> _DISCOS en IA y AGD (TS) en el NAS y en el pendrive,
rem para que aparezca la primera de la lista.

set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "SUB=04 SELECCIONES\_MOTORES & IA"

echo.
echo  === DISCOS -^> _DISCOS en IA y AGD, NAS y pendrive (TS) ===
echo.
call :sitio "\\Nasflk01\retro\TOSEC-ZX" "NAS"
call :sitio "\\Nasflk01\SSDEXT01\TOSEC-ZX" "PENDRIVE"
echo.
echo Terminado.
pause
exit /b

:sitio
rem la carpeta TS se busca con la versión que tenga en el nombre
set "TSB="
for /f "usebackq delims=" %%P in (`call "%PY%" "%~dp0backend\versiones.py" TS "%~1"`) do set "TSB=%%P"
set "BASE=%TSB%\%SUB%"
if not defined TSB set "BASE=%~1\(sin carpeta ZX_vXX_TS)"
echo [%~2] "%BASE%"
if not exist "%BASE%\" (
  echo    No se encuentra la carpeta: se omite. ^(¿esta encendido el NAS?^)
  goto :eof
)
call :uno "%BASE%\IA" "IA"
call :uno "%BASE%\AGD" "AGD"
goto :eof

:uno
set "D=%~1"
if not exist "%D%\DISCOS\" (
  if exist "%D%\_DISCOS\" (echo    %~2: ya tenia _DISCOS) else (echo    %~2: no hay carpeta DISCOS)
  goto :eof
)
if not exist "%D%\_DISCOS\" (
  ren "%D%\DISCOS" "_DISCOS" && echo    %~2: DISCOS -^> _DISCOS
  goto :eof
)
rem Ya existen las dos: juntar el contenido en _DISCOS
robocopy "%D%\DISCOS" "%D%\_DISCOS" /E /MOVE /XO /NFL /NDL /NJH /NJS /NP >nul
if exist "%D%\DISCOS\" rd "%D%\DISCOS" 2>nul
if exist "%D%\DISCOS\" (echo    %~2: en DISCOS quedan archivos repetidos, revisalo a mano) else (echo    %~2: DISCOS juntada con _DISCOS)
goto :eof
