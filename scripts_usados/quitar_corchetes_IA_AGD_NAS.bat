@echo off
setlocal
chcp 65001 >nul
rem Quita los corchetes de las carpetas de rango de IA y AGD (TS) en el NAS y en el pendrive.
rem   [123-G] -> 123-G   [H-P] -> H-P   [Q-Z] -> Q-Z   (IA)
rem   [123-D] -> 123-D   [E-N] -> E-N   [O-Z] -> O-Z   (AGD)

set "PY=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "SUB=04 SELECCIONES\_MOTORES & IA"

echo.
echo  === Quitar corchetes de IA y AGD en NAS y pendrive (TS) ===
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
call :uno "%BASE%\IA" "123-G"
call :uno "%BASE%\IA" "H-P"
call :uno "%BASE%\IA" "Q-Z"
call :uno "%BASE%\AGD" "123-D"
call :uno "%BASE%\AGD" "E-N"
call :uno "%BASE%\AGD" "O-Z"
goto :eof

:uno
set "D=%~1"
set "N=%~2"
if not exist "%D%\[%N%]\" (
  if exist "%D%\%N%\" (echo    %N%: ya estaba bien) else (echo    %N%: no existe, nada que hacer)
  goto :eof
)
if not exist "%D%\%N%\" (
  ren "%D%\[%N%]" "%N%" && echo    [%N%] -^> %N%
  goto :eof
)
rem Ya existen las dos: juntar el contenido en la carpeta sin corchetes
robocopy "%D%\[%N%]" "%D%\%N%" /E /MOVE /XO /NFL /NDL /NJH /NJS /NP >nul
if exist "%D%\[%N%]\" rd "%D%\[%N%]" 2>nul
if exist "%D%\[%N%]\" (echo    [%N%]: quedan archivos repetidos dentro, revisalo a mano) else (echo    [%N%] juntada con %N%)
goto :eof
