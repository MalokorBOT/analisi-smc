@echo off
rem Collega l'app a una pagina PUBBLICA sul proprio account GitHub, per leggere l'analisi dal telefono.
cd /d "%~dp0"
title Analisi SMC - pagina per il telefono
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" tools\setup_phone_page.py
echo.
pause
