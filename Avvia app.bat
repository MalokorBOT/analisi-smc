@echo off
rem Avvia il servizio con MetaTrader 5 e apre la pagina nel browser. Per fermarlo: chiudi questa finestra.
cd /d "%~dp0"
title Analisi SMC - servizio (chiudi questa finestra per fermarlo)
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
echo Avvio del servizio... MetaTrader 5 deve essere installato e collegato a un conto.
"%PY%" -m server.app --source mt5 --open
rem 10 = era gia' avviata: la pagina e' stata aperta, questa finestra non serve
if %errorlevel%==10 (
  ping -n 5 127.0.0.1 >nul
  exit /b 0
)
echo.
echo Il servizio si e' fermato. Se e' la prima volta, esegui prima Installa.bat.
pause
