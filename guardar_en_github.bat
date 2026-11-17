@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo  === Guardar ZX Organizer en GitHub ===
echo.
where git >nul 2>nul
if errorlevel 1 goto singit
for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD') do set "RAMA=%%b"
if /I not "%RAMA%"=="main" goto otrarama

git add -A
git diff --cached --quiet
if not errorlevel 1 goto sincambios
echo Cambios que se van a guardar:
git diff --cached --stat
echo.
set "MSG="
set /p "MSG=Describe brevemente el cambio (o pulsa Enter): "
if "%MSG%"=="" set "MSG=Copia del %date% %time:~0,5%"
git commit -q -m "%MSG%"
if errorlevel 1 goto errorcommit
echo Cambios guardados.
goto subir

:sincambios
echo No hay cambios nuevos que guardar.

:subir
echo.
echo Subiendo a GitHub...
git push -u origin main
if errorlevel 1 goto errorpush
echo.
echo Listo: GitHub tiene la ultima version.
goto fin

:singit
echo Git no esta instalado en este ordenador.
echo Descargalo de https://git-scm.com/download/win , instalalo con las opciones
echo por defecto y vuelve a ejecutar este archivo.
goto fin

:otrarama
echo Estas en la rama "%RAMA%" y no en "main". No se sube nada.
echo Pidele ayuda a Claude.
goto fin

:errorcommit
echo No se han podido guardar los cambios. Pidele ayuda a Claude.
goto fin

:errorpush
echo.
echo No se ha podido subir a GitHub. Si es la primera vez, puede que se abra una
echo ventana para iniciar sesion en GitHub: hazlo y vuelve a ejecutar este archivo.

:fin
echo.
pause
endlocal
