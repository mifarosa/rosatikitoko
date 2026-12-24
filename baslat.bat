@echo off
rem Starts Rosa Tikitoko on Windows. The first run also installs uv, which brings its own Python.
rem Keep this file ASCII with CRLF line ends, cmd.exe misreads anything else.
setlocal
cd /d "%~dp0"
title Rosa Tikitoko
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if not errorlevel 1 goto start
echo Kurulum paketi iniyor.
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
where uv >nul 2>nul
if not errorlevel 1 goto start
echo uv kurulumu bitmedi. Buradan kur ve tekrar dene: https://docs.astral.sh/uv/
pause
exit /b 1
:start
uv run --quiet --no-project --isolated --python 3.13 tools\start.py %*
if errorlevel 1 pause
