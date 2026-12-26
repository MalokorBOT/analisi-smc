@echo off
rem Elenca gli strumenti del terminale e verifica il fuso del server del proprio broker. Legge soltanto, non invia ordini.
cd /d "%~dp0"
title Analisi SMC - controllo di MetaTrader 5
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" tools\check_mt5.py
echo.
pause
