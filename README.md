# Analisi SMC

Analisi top-down Smart Money Concepts / Price Action su cambi, indici e materie prime, con MetaTrader 5
come fonte dei prezzi e dell'elenco degli strumenti (stessi nomi del terminale). Legge soltanto: **non invia ordini e non è un servizio di segnali**.

**Per installarla** (Windows): scarica la cartella (su GitHub: pulsante verde **Code**, poi **Download ZIP**),
scompattala e fai doppio clic su `Installa.bat`. Tutti i passi sono in [GUIDA.md](GUIDA.md).

Il resto di questa pagina sono i dettagli tecnici. Tutti i livelli e i pattern sono calcolati dal codice
su candele OHLC; nessun calcolo è affidato a un LLM.

- **M1**: dati da CSV, motore, strategie A/B/D, backtest.
- **M2**: fonte live (terminale MetaTrader 5 o replay dei CSV), servizio locale e grafico.
- **M3**: calendario news reale (Forex Factory), con cache, scadenza e fonte di riserva.
- **M4**: sintesi a frasi fisse nello snapshot, spiegazione facoltativa di Claude controllata dal codice, pannello completo.
- **Telefono**: pagina pubblica su GitHub (facoltativa), aggiornata dal PC a ogni candela.

Le strategie A, B e D sono **sperimentali**: sui 6 anni misurati non mostrano un vantaggio
(vedi `reports\ESITO_VERIFICA.md`). L'app serve a leggere il contesto, non a dare segnali.

## Installazione

Windows 10/11 a 64 bit, Python dalla 3.11 alla 3.14, MetaTrader 5 collegato a un conto (anche demo).

1. `Installa.bat`: crea l'ambiente `.venv` nella cartella, installa le librerie alle versioni di
   `requirements.txt`, esegue i test e crea l'icona sul desktop (`/senza-icona` per non crearla).
2. `Controlla MetaTrader.bat` (`tools/check_mt5.py`): elenca gli strumenti che l'app trova nel terminale, i gruppi
   del broker lasciati fuori, e verifica il fuso del server; se serve stampa la riga per `config/local.yaml`.
3. `Avvia app.bat`.

Le impostazioni di chi installa stanno in `config/local.yaml` (modello: `config/local.example.yaml`): prevale
sui file del progetto, non è nel repository e un aggiornamento non lo tocca. Nel progetto non ci sono account,
indirizzi o chiavi di nessuno: la pagina per il telefono è spenta finché chi installa non la collega al
proprio account con `Configura pagina telefono.bat`.

## Comandi

Dalla cartella del progetto, con l'ambiente creato da `Installa.bat` (`.venv\Scripts\python.exe` al posto di `python`):

```powershell
python tests/run_tests.py
python -m server.app --source replay
python -m server.app --source mt5
python -m server.calendar_service
python -m server.app --source replay --start 2026-12-23T12:50:00Z --calendar data\calendar\archive
python -m backtest.run_all --symbols EURUSD GBPUSD NAS100 US30 --no-news-filter
python -m engine.pipeline --csv data\EURUSD_5m.csv --feed dukascopy_csv --symbol EURUSD --at 2025-03-14T14:35:00Z
python tools/download_dukascopy.py --symbols EURUSD --start 2024-01-01 --end 2026-12-24
```

Il backtest scrive `reports\<SIMBOLO>_trades.csv` e `reports\<SIMBOLO>_summary.json`.

## Grafico live (M2)

Doppio clic su `Avvia app.bat`: avvia il servizio con MetaTrader 5 e apre la pagina. Oppure avvia il servizio
a mano e apri `http://127.0.0.1:8765`. Il servizio ascolta solo su questo computer.

- `--source replay`: riproduce i CSV di `data\` come se fossero live, con un orologio simulato
  (`--speed 60` = un minuto simulato al secondo, `--start 2026-11-02T08:00:00Z` per scegliere da dove).
  Serve a provare l'app senza un terminale collegato. Non mostra mai candele future.
- `--source mt5`: legge le candele dal terminale MetaTrader 5 aperto e collegato a un conto.
  Il connettore legge soltanto: non invia ordini.
  - Gli strumenti sono quelli del terminale, con i suoi nomi (vedi "Strumenti" più sotto).
  - Il fuso del server va in `config/local.yaml` (`feeds.mt5_live.source_tz`, tipico `NY+7`).
    Se è sbagliato l'ultimo tick risulta nel futuro e l'app si ferma con un errore chiaro.
  - I valori del progetto vengono da un server demo di MetaQuotes (provato il 26/12/2026: fuso `NY+7` confermato
    sullo storico aprile–dicembre 2026, anche a cavallo dell'ora legale; indici come `USTEC` e `US30`).
    Con un altro broker il fuso va ricontrollato: lo fa `Controlla MetaTrader.bat`. Nomi, spread e pause li
    legge o li misura l'app.
  - Se il terminale viene chiuso e riaperto l'app si ricollega da sola.
  - Le candele ricevute si accumulano in `data\store\`.
- `--open`: apre la pagina nel browser appena il servizio è pronto.
- Avviata due volte, la seconda riconosce il servizio già attivo e apre solo la pagina; se la porta è di un
  altro programma lo dice (`--port` per cambiarla).
- Con `--source mt5` il computer non va in sospensione automatica finché il servizio gira (`live.keep_awake`,
  `server/power.py`): vale solo per la durata del processo, lo schermo può spegnersi.

Regole del live:

- L'analisi usa solo candele chiuse; la candela in formazione viene scartata.
- Senza calendario news verificato lo stato è `DATI_ASSENTI` e il verdetto non è mai `VALIDO`.
- Con `--source mt5` il calendario si scarica da solo; con `--source replay` serve `--calendar` (storico).
- Feed fermo da più di 3 candele a mercato aperto: verdetto `NO_TRADE` con motivo `FEED_FERMO`.
- Mercato chiuso adesso (fine settimana, rollover): verdetto `NO_TRADE` con `MERCATO_CHIUSO`, anche se
  l'ultima candela era stata presa a mercato aperto.
- Fonte in errore (terminale chiuso, rete assente): l'ultima analisi resta visibile ma il verdetto è
  `NO_TRADE` con `FONTE_IN_ERRORE` finché la fonte non torna.
- Il grafico disegna solo ciò che il motore ha calcolato (`/api/snapshot`, `/api/chart`).

Trend 1D e storia: lo stato del trend dipende da dove comincia la serie. Con i soli 6 mesi di candele a
5 minuti tenuti in analisi il trend 1D cambiava secondo la finestra (misurato: fino a 5 casi su 10 su GBP/USD
rispetto a due anni di storia). Per questo swing e struttura del 1D si calcolano su candele giornaliere
native chieste alla fonte (`live.daily_history_bars`, MT5 ne dà anni; nel replay vengono da tutto il CSV).
Verificato: con la storia giornaliera il trend 1D di una finestra corta coincide con quello calcolato su
tutta la storia, e le giornaliere di MT5 coincidono con quelle ricostruite dai 5 minuti. Lo snapshot dice
su quanti giorni poggia (`htf.1D.history_days`) e la pagina avvisa se sono pochi. 4H e 1H non ne hanno bisogno.

Pause: `quiet_hours_ny`, una fascia `[inizio, fine]` in ora di New York o un elenco di fasce. Lì le candele
possono mancare senza che i dati risultino incompleti, e un feed fermo vale "mercato chiuso" e non "feed rotto".

Spread: `spread_typical` è il riferimento del live (il controllo blocca oltre `spread_mult` volte quel valore);
`spread_backtest` è il costo ipotizzato nei backtest quando lo storico non ha lo spread. Sono separati apposta.

### Strumenti

Con `--source mt5` l'elenco viene da `symbols_get()` del terminale (`connectors/live/mt5_catalog.py`):

- **Classi**: Forex, indici, materie prime. La classe si decide dal gruppo del simbolo nel terminale, con le
  parole di `catalog.groups` in `config/default.yaml` (prima le esclusioni: azioni, ETF, obbligazioni, cripto).
  Oro, argento, platino e palladio contano come materie prime ovunque il broker li metta. Un simbolo senza
  gruppo riconosciuto entra come cambio solo se è fatto di due valute vere.
- **Nomi**: quelli del terminale, senza traduzioni. `config/instruments.yaml` resta l'elenco del backtest e del
  replay, e presta pause e costi di backtest agli strumenti che il terminale chiama allo stesso modo
  (o come dice `mt5_symbol`).
- **Seguiti**: si analizzano solo gli strumenti seguiti (`live.max_followed`, 12). Misurato: circa 1,2 s per
  strumento alla chiusura di una candela su 40.000 barre, 50 ms quando non cambia nulla. La scelta si fa dalla
  pagina (`/api/catalog`, `POST /api/follow`, `POST /api/unfollow`) e si salva in `data/seguiti.json`.
  Al primo avvio: i nomi del progetto che il terminale ha, altrimenti il Market Watch, altrimenti i primi cambi.
  `--symbols` impone un elenco per quella sessione.
- **Storico nuovo**: finché scarica lo storico di un simbolo mai aperto, il terminale mette in coda ogni altra
  lettura (misurato: 16 s), e una lettura in coda terrebbe ferma anche la pagina. Per questo lo scarico parte in
  un processo a parte e in quei secondi il servizio non legge nulla dal terminale.
- **Valori misurati** alla prima analisi, se nessuno li ha impostati: `spread_typical` è il 75° percentile
  degli spread delle candele; `quiet_hours_ny` sono le fasce (almeno 30 minuti) in cui negli ultimi 30 giorni
  c'è stata una candela in meno di un giorno su quattro. Se il terminale non dà lo spread il verdetto si blocca
  (`SPREAD_NON_VERIFICABILE`): nessun controllo, nessun via libera.
- **News**: valute di base e di quotazione per i cambi (CNH vale CNY); valuta di quotazione per gli indici;
  valuta di quotazione più USD per le materie prime. Una valuta fuori dal calendario dà `VALUTA_NON_COPERTA`,
  quindi quello strumento resta sempre `NO_TRADE`.
- **Correzioni**: `instruments:` in `config/local.yaml`, con il nome del terminale. Prevale su tutto;
  `type` fa entrare un simbolo che le regole lasciano fuori.
- Lo snapshot (schema 1.5) porta il blocco `instrument`: classe, descrizione, valute delle news, spread normale
  e sua origine (`MISURATO` o `IMPOSTATO`), pause.
- Sulla pagina pubblicata i nomi dei file usano `file_key` (un punto diventa `~2e~`), uguale in
  `server/publisher.py` e `web/published.js`: i nomi dei broker hanno spesso punti e suffissi.

Telefono: la pagina ha icona e manifest, quindi dal browser del telefono si può aggiungere alla schermata Home
e si apre a tutto schermo. Le icone si rigenerano con `python tools/make_icons.py`.

## Pagina pubblica per il telefono

Facoltativa e **spenta di fabbrica** (`publish.enabled: false`, nessun repository indicato). Con `--source mt5`
e la pubblicazione accesa, il servizio invia l'analisi a un repository GitHub pubblico di chi usa l'app, e una
pagina GitHub la mostra (dal telefono: apri l'indirizzo, poi "Aggiungi a schermata Home").

Per attivarla: Git e GitHub CLI installati, `gh auth login`, poi `Configura pagina telefono.bat`
(`tools/setup_phone_page.py`). Legge l'account collegato a `gh`, chiede conferma, crea il repository pubblico,
scrive `publish.repo` e `publish.github_user` in `config/local.yaml`, invia la pagina e attiva GitHub Pages.
Non chiede né conserva password o token.

- GitHub ospita solo file: non può interrogare MetaTrader. È il PC a inviare, a ogni candela chiusa, gli stessi
  dati che dà alla pagina locale (stato, analisi, grafici dei 6 timeframe). Il PC deve restare acceso, con
  MetaTrader 5 collegato e il servizio avviato.
- **Tutto ciò che viene inviato è pubblico**: chiunque abbia l'indirizzo vede grafici e analisi. Non parte nessun
  dato personale; i testi d'errore interni vengono sostituiti da un testo generico (`server/publisher.py`); i
  commit portano il nome dell'account e il suo indirizzo `noreply`, mai nome ed email del git locale.
- Ritardo, misurato il 26/12/2026: l'invio parte entro 5–10 secondi dalla chiusura della candela e dura circa
  2,5 secondi; dopo 1 secondo i dati sono leggibili su GitHub. La pagina chiede a GitHub ogni 2 minuti se c'è
  un invio nuovo (GitHub concede 60 richieste l'ora per rete, e tiene la risposta in cache 1 minuto): in
  pratica 1–3 minuti dopo la chiusura della candela. Se quel limite è esaurito la pagina legge il ramo, che
  GitHub tiene in cache 5 minuti (fino a 7–8 minuti di ritardo), e lo scrive nella scheda Dati.
- **Invii fermi = nessun via libera.** Ogni 5 minuti parte un invio anche senza novità. Se la pagina non ne
  riceve da più di 15 minuti (PC spento, rete assente) mostra `PUBBLICAZIONE FERMA`, il verdetto diventa
  `NO_TRADE` con `PUBBLICAZIONE_FERMA` e la sintesi vecchia sparisce. È un controllo della pagina, sul telefono.
- Il ramo `data` del repository ha sempre un solo commit, sovrascritto: non accumula storia. Il ramo `main`
  contiene la pagina e viene inviato solo quando cambia.
- L'invio usa l'account indicato in `publish.github_user`, chiedendo l'accesso a GitHub CLI (`gh`), che lo tiene
  nel portachiavi del sistema. Serve perché sul PC possono esserci più accessi a GitHub e quello attivo può
  non avere i permessi sul repository. Nessun token viene scritto nei file.
- Per non pubblicare: `--no-publish` all'avvio, oppure `publish.enabled: false` in `config/local.yaml`.
  Col replay non si pubblica mai. Un invio fallito non tocca l'analisi locale: si vede nella scheda Dati e si riprova.

API locali: `/api/status`, `/api/snapshot?symbol=EURUSD`, `/api/chart?symbol=EURUSD&tf=15m&limit=1500`,
`POST /api/explain?symbol=EURUSD` (spiegazione di Claude, a pagamento).

## Sintesi e spiegazione di Claude (M4)

Ogni snapshot contiene `briefing`: sei blocchi di testo (verdetto, top-down, livelli, setup, news, mercato)
scritti da `engine/briefing.py` con frasi fisse riempite con i valori dello snapshot. Nessun modello linguistico.

La spiegazione di Claude è facoltativa e parte solo dal pulsante nella pagina (`llm/explain.py`):

- Claude riceve solo le frasi di `briefing`, mai candele o dati grezzi.
- Il verdetto lo mostra sempre il motore. Il testo di Claude è un commento.
- Il testo viene mostrato solo se supera il controllo del codice: ogni numero deve comparire nei fatti forniti
  (un arrotondamento è già un errore), non può nominare un verdetto diverso da quello del motore e non può
  contenere indicazioni operative. Altrimenti viene scartato e resta la sintesi a frasi fisse.
- Lo stesso stato dell'analisi non viene mai pagato due volte (cache in memoria).
- L'API `/api/explain` accetta solo richieste POST della pagina servita da questo servizio.

Limite del controllo: verifica cifre, verdetti e alcune parole; non può verificare numeri scritti in lettere
né il senso di una frase. Per questo il testo è sempre etichettato come commento.

È **spenta** in `config/default.yaml` (`llm.enabled: false`): l'app è completa anche senza. Per attivarla servono
crediti API nella Claude Console (l'abbonamento claude.ai da solo non basta), poi `llm.enabled: true` in
`config/local.yaml` e:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-claude.txt
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Modello e impegno in `config/default.yaml` (`llm.model`, `llm.effort`). Il modello predefinito, Claude Opus 5.6,
richiede la conservazione dei dati a 30 giorni sull'account. È attivo il modello di riserva lato server
(`fallbacks: "default"`): se il modello declina la richiesta, risponde quello di riserva.

## Dati

- Candele a 5 minuti (o più fini: vengono aggregate a 5m). Prezzi bid.
- `--feed dukascopy_csv`: export Dukascopy con colonna `Gmt time`, `Local time` o `timestamp`.
- `--feed mt5_csv`: export di MetaTrader 5; il fuso del server va in `config/feeds.yaml`
  (`NY+7` è quello tipico: mezzanotte del server = 17:00 di New York).
- Calendario: CSV con colonne `datetime_utc,currency,impact,title`, oppure la cartella dell'archivio Forex Factory.
- 4H e 1D sono costruiti dal 5m con confine alle 17:00 di New York.

## Filtro news (M3)

Tre stati, decisi dal codice: `VERIFICATO_OK`, `BLOCCATO_NEWS`, `DATI_ASSENTI`.
Blocca una news ad alto impatto sulle valute dello strumento, da 30 minuti prima a 30 minuti dopo.

Fonte: file settimanale pubblico di Forex Factory (`nfs.faireconomy.media/ff_calendar_thisweek.json`),
gratuito, senza chiave. Copre solo la settimana in corso e il sito limita le richieste: il file si
scarica al massimo ogni 30 minuti e resta in `data\calendar\`. Ogni settimana vista viene archiviata in
`data\calendar\archive\`, così col tempo si forma uno storico usabile in replay e backtest (`--calendar`).

Lo stato è `DATI_ASSENTI`, mai un via libera, quando:

| Motivo | Quando |
|---|---|
| `FEED_ASSENTE` | nessun calendario scaricato |
| `FEED_SCADUTO` | ultimo scarico riuscito più vecchio di 4 ore (`news.max_age_min`) |
| `FRESCHEZZA_SCONOSCIUTA` | non si sa quando è stato scaricato |
| `VALUTA_NON_COPERTA` | la fonte non copre una valuta dello strumento |
| `FINESTRA_NON_COPERTA` | il file non copre da 30 minuti fa alle prossime 2 ore (es. file della settimana scorsa) |
| `VALUTE_STRUMENTO_NON_CONFIGURATE` | lo strumento non ha valute in `config/instruments.yaml` |

Altre regole di prudenza: un evento illeggibile invalida tutto il file; un impatto sconosciuto vale come alto;
dopo un errore di rete i tentativi sono distanziati di 10 minuti e intanto vale la copia vecchia finché non scade.

Limiti noti: dalla domenica alle 22:00 circa fino al nuovo file settimanale la finestra può risultare non coperta;
il file non riporta gli orari "provvisori" né le news annunciate all'ultimo momento.
Riserva manuale: `data\calendar\manuale.csv` (`datetime_utc,currency,impact,title`), valido 4 ore dal salvataggio.

Nel backtest, senza calendario nessun trade passa. Per misurare le strategie senza filtro serve
`--no-news-filter`, e il report lo dichiara (`news_filter: NON_APPLICATO`).

## Configurazione

- `config/default.yaml`: tutte le soglie del motore, delle strategie e del live.
- `config/instruments.yaml`: gli strumenti del backtest e del replay (valute per le news, spread, pause).
  Con MetaTrader 5 l'elenco viene dal terminale: vedi "Strumenti".
- `config/feeds.yaml`: fonti dei dati e fuso orario di ciascuna.
- `config/local.yaml` (non nel repository): le impostazioni di chi installa. Stessa struttura di `default.yaml`,
  più le sezioni `instruments:` e `feeds:` per gli altri due file. I test lo ignorano.

## Struttura

- `connectors/` lettura file e fonti live (`connectors/live/`), `normalizers/` schema canonico UTC, resample, sessioni
- `engine/` swing, struttura, FVG, order block, liquidità, doji, news, kill-switch, snapshot
- `engine/strategies/` A, B, D
- `backtest/` simulazione dei trade e metriche in R
- `server/` servizio live, servizio calendario e API locali, `web/` pagina del grafico
- `llm/` spiegazione di Claude e controllo del testo
- `tools/` controllo di MetaTrader, configurazione della pagina per il telefono, download dello storico,
  diagnosi e verifica delle strategie
