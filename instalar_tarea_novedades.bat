@echo off
setlocal
chcp 65001 >nul
rem Crea (o actualiza) la tarea programada de Windows que revisa las novedades de itch.io
rem cada 6 horas, en segundo plano, aunque ZX Organizer esté cerrado.
rem Para quitarla:  schtasks /Delete /TN "ZX Organizer - Novedades itch.io" /F
set "PYW=%~dp0backend\.venv\Scripts\pythonw.exe"
if not exist "%PYW%" (
  echo No encuentro %PYW%
  echo Abre antes una vez run_backend.bat para que exista el entorno de Python.
  goto fin
)
set "TN=ZX Organizer - Novedades itch.io"
schtasks /Create /TN "%TN%" /SC HOURLY /MO 6 /ST 09:17 /TR "\"%PYW%\" \"%~dp0backend\novedades_cli.py\"" /F
if errorlevel 1 (
  echo.
  echo No se pudo crear la tarea.
  goto fin
)
echo.
echo Tarea creada: "%TN%" cada 6 horas (09:17, 15:17, 21:17, 03:17).
echo Solo funciona con tu sesion de Windows iniciada (asi puede llegar al NAS y a TEMP).
echo Para probarla ahora:  schtasks /Run /TN "%TN%"
:fin
echo.
pause
endlocal
