@echo off
rem Prepara l'app su questo computer: ambiente Python del progetto, librerie, controllo finale, icona sul desktop.
rem Si puo' rieseguire senza danni (ad esempio dopo un aggiornamento). Opzione: /senza-icona
setlocal
cd /d "%~dp0"
title Analisi SMC - installazione
echo.
echo  Analisi SMC - installazione
echo  ---------------------------
echo.

rem --- 1. Python a 64 bit, dalla 3.11 alla 3.14: per queste versioni esistono le librerie gia' pronte
set "BASEPY="
py -3 -c "import sys; raise SystemExit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) and sys.maxsize > 2**32 else 1)" >nul 2>nul && set "BASEPY=py -3"
if not defined BASEPY (
  python -c "import sys; raise SystemExit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) and sys.maxsize > 2**32 else 1)" >nul 2>nul && set "BASEPY=python"
)
if not defined BASEPY (
  echo  Non trovo Python a 64 bit in una versione dalla 3.11 alla 3.14.
  echo  Scarica Python 3.12 da https://www.python.org/downloads/
  echo  Durante l'installazione spunta "Add python.exe to PATH", poi riesegui Installa.bat.
  goto :fine_errore
)

rem --- 2. Ambiente del progetto: le librerie restano in questa cartella e non toccano il resto del computer
if not exist ".venv\Scripts\python.exe" (
  echo  [1/4] Creo l'ambiente Python del progetto...
  %BASEPY% -m venv %SMC_VENV_OPTS% .venv
  if errorlevel 1 goto :errore_venv
) else (
  echo  [1/4] Ambiente Python gia' presente.
)

echo  [2/4] Installo le librerie ^(serve Internet, puo' richiedere qualche minuto^)...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt > installazione.log 2>&1
if errorlevel 1 (
  echo  Installazione delle librerie non riuscita. I dettagli sono in installazione.log
  goto :fine_errore
)

echo  [3/4] Controllo che tutto funzioni ^(circa un minuto^)...
".venv\Scripts\python.exe" tests\run_tests.py >> installazione.log 2>&1
if errorlevel 1 (
  echo  ATTENZIONE: alcuni controlli non sono passati. I dettagli sono in fondo a installazione.log
  echo  L'app e' installata, ma segnala il problema a chi te l'ha fornita prima di usarla.
) else (
  echo        Controlli superati.
)

if /i "%~1"=="/senza-icona" goto :fatto
echo  [4/4] Creo l'icona "Analisi SMC" sul desktop...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Analisi SMC.lnk')); $s.TargetPath=(Join-Path (Get-Location) 'Avvia app.bat'); $s.WorkingDirectory=(Get-Location).Path; $s.IconLocation=(Join-Path (Get-Location) 'web\favicon.ico'); $s.Save()" >nul 2>nul
if errorlevel 1 echo        Icona non creata: avvia l'app con "Avvia app.bat" in questa cartella.

:fatto
echo.
echo  Installazione completata. Prossimi passi:
echo    1. Installa MetaTrader 5 e accedi a un conto ^(anche demo^), se non l'hai gia' fatto.
echo    2. Doppio clic su "Controlla MetaTrader.bat": elenca gli strumenti e controlla il fuso del tuo broker.
echo    3. Doppio clic su "Avvia app.bat" ^(o sull'icona Analisi SMC sul desktop^).
echo  La guida completa e' in GUIDA.md.
echo.
pause
exit /b 0

:errore_venv
echo  Non sono riuscito a creare l'ambiente Python del progetto.
:fine_errore
echo.
pause
exit /b 1
