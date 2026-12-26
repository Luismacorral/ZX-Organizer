@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
rem Que Git nunca abra su visor de texto (se comia las teclas del mensaje y no guardaba nada)
set "GIT_PAGER=cat"
set "PAGER=cat"
echo.
echo  === Guardar ZX Organizer en GitHub ===
echo.

rem --- Encontrar Git aunque Windows no lo tenga en el PATH ---
where git >nul 2>nul
if not errorlevel 1 goto hay_git
if exist "%ProgramFiles%\Git\cmd\git.exe" set "PATH=%ProgramFiles%\Git\cmd;%PATH%"
if exist "%LocalAppData%\Programs\Git\cmd\git.exe" set "PATH=%LocalAppData%\Programs\Git\cmd;%PATH%"
where git >nul 2>nul
if errorlevel 1 goto singit
:hay_git

rem --- Primera vez: permitir esta carpeta y poner el nombre de autor ---
set "CARPETA=%CD:\=/%"
git config --global --get-all safe.directory 2>nul | findstr /I /X /C:"%CARPETA%" >nul
if errorlevel 1 git config --global --add safe.directory "%CARPETA%"
git config user.name >nul 2>nul
if errorlevel 1 for /f "delims=" %%n in ('git log -1 "--format=%%an"') do git config user.name "%%n"
git config user.email >nul 2>nul
if errorlevel 1 for /f "delims=" %%e in ('git log -1 "--format=%%ae"') do git config user.email "%%e"

for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD') do set "RAMA=%%b"
if /I not "%RAMA%"=="main" goto otrarama

git add -A
git diff --cached --quiet
if not errorlevel 1 goto sincambios
echo Cambios que se van a guardar:
git --no-pager diff --cached --stat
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
rem Usa el gestor de credenciales actual de Git ("manager"); el antiguo "manager-core" ya no existe
git -c credential.helper= -c credential.helper=manager push -u origin main
if errorlevel 1 goto errorpush
echo.
echo Listo: GitHub tiene la ultima version.
goto fin

:singit
echo No encuentro Git en este ordenador.
echo Si acabas de instalarlo, cierra esta ventana y vuelve a abrir este archivo.
echo Si sigue sin encontrarlo, descargalo de https://git-scm.com/download/win
echo e instalalo con las opciones por defecto.
goto fin

:otrarama
echo Estas en la rama "%RAMA%" y no en "main". No se sube nada.
echo Pidele ayuda a Claude.
goto fin

:errorcommit
echo No se han podido guardar los cambios. Copia lo que sale arriba y pasaselo a Claude.
goto fin

:errorpush
echo.
echo No se ha podido subir a GitHub. Lo normal es que se abra una ventana o el navegador
echo para iniciar sesion en GitHub: hazlo y vuelve a ejecutar este archivo.
echo Si no se abre nada, copia lo que sale arriba y pasaselo a Claude.

:fin
echo.
pause
endlocal
