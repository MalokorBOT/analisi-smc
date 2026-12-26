# Analisi SMC — guida

L'app legge i cambi, gli indici e le materie prime del tuo MetaTrader 5, con gli stessi nomi che vedi lì,
li analizza con le regole Smart Money Concepts e dice se c'è un setup, se manca una conferma o se è meglio stare fermi. Tutti i calcoli li fa il codice sulle
candele vere del tuo MetaTrader 5. **Non invia ordini e non è un servizio di segnali**: le tre strategie,
misurate su 6 anni, non mostrano un vantaggio (dettagli in `reports\ESITO_VERIFICA.md`). Serve a leggere
il contesto, non a decidere al posto tuo.

## Che cosa serve

| Cosa | Note |
|---|---|
| PC con Windows 10 o 11 a 64 bit | deve restare acceso mentre usi l'app |
| Python 3.12 | da python.org; durante l'installazione spunta "Add python.exe to PATH". Vanno bene dalla 3.11 alla 3.14 |
| MetaTrader 5 | installato e collegato a un conto, anche demo. È la fonte dei prezzi |
| Connessione a Internet | per le librerie (solo la prima volta), i prezzi e il calendario delle news |

Circa 1 GB di spazio libero. Niente va installato come amministratore.

## Installazione

1. Scarica l'app (su GitHub: pulsante verde **Code**, poi **Download ZIP**) e scompatta la cartella dove vuoi,
   ad esempio in Documenti.
2. Doppio clic su **`Installa.bat`**. Crea l'ambiente Python dentro la cartella dell'app, scarica le librerie,
   controlla che tutto funzioni e mette l'icona **Analisi SMC** sul desktop. Dura qualche minuto.
   Se qualcosa va storto i dettagli sono in `installazione.log`. Si può rieseguire senza danni.
3. Apri MetaTrader 5 e accedi al tuo conto.
4. Doppio clic su **`Controlla MetaTrader.bat`**. Elenca gli strumenti che l'app trova nel tuo terminale
   (cambi, indici, materie prime, con i nomi del tuo broker) e controlla il fuso orario del server: se è
   diverso da quello impostato ti scrive la riga da mettere in `config\local.yaml` (vedi "Impostazioni"
   più sotto). Rifallo a mercato aperto: il fuso orario si può verificare solo allora.

Se Windows mostra "PC protetto" al primo doppio clic su un file `.bat` scaricato: "Ulteriori informazioni",
poi "Esegui comunque".

## Avviarla

1. Doppio clic su **Analisi SMC** sul desktop (oppure su `Avvia app.bat`).
2. Si apre una finestra nera: è il servizio, lasciala aperta. MetaTrader 5 parte da solo se è chiuso.
3. Si apre la pagina nel browser: `http://127.0.0.1:8765`.

Per fermarla chiudi la finestra nera. Se fai doppio clic quando è già avviata, si apre solo la pagina.
Mentre l'app gira il computer non va in sospensione da solo (lo schermo può spegnersi); su un portatile
non chiudere il coperchio.

## Scegliere gli strumenti

L'app prende l'elenco da MetaTrader 5: tutti i cambi (Forex), gli indici e le materie prime che il tuo broker
offre, con lo stesso nome che hanno nel terminale. Azioni, ETF, obbligazioni e criptovalute restano fuori.

In alto nella pagina ci sono gli strumenti che **segui**: solo quelli vengono analizzati. Per cambiarli premi
**Strumenti…**: si apre l'elenco completo, con la ricerca per nome o descrizione ("gold", "dax", "yen").
Un tocco su uno strumento lo aggiunge, un tocco su uno dei seguiti (in cima all'elenco) lo toglie.
La scelta resta salvata anche dopo il riavvio.

- Ne puoi seguire **12 insieme**: ognuno costa circa un secondo di calcolo a ogni candela. Il limite si
  cambia in `config\local.yaml` (`live: max_followed`), ma più ne segui più l'analisi arriva tardi.
- La prima volta che aggiungi uno strumento MetaTrader ne scarica lo storico: può volerci mezzo minuto,
  e in quei secondi gli altri restano fermi all'ultima analisi.
- Spread normale e pause giornaliere di ogni strumento l'app li misura da sola sulle candele del terminale.
  Li vedi nelle schede "Mercato e news" e "Dati".
- **News**: il calendario copre USD, EUR, GBP, JPY, AUD, NZD, CAD, CHF e CNY. Uno strumento che dipende
  da un'altra valuta (USDTRY, USDSEK, un indice in rand…) si può guardare, ma il verdetto resta sempre
  NO TRADE: senza news verificate l'app non dà mai il via libera.
- Gli strumenti poco scambiati, con molte candele mancanti, restano spesso su "dati incompleti": è voluto.
- L'elenco si sceglie dal computer. La pagina del telefono mostra gli strumenti seguiti in quel momento.

## Dal telefono (facoltativo)

L'app può inviare l'analisi a una pagina su GitHub, da aprire dal telefono ovunque. Di fabbrica è spenta.

Serve un account GitHub (gratuito) e due programmi: Git (git-scm.com) e GitHub CLI (cli.github.com).
Dopo averli installati, apri un terminale ed esegui `gh auth login`, poi doppio clic su
**`Configura pagina telefono.bat`**: crea la pagina sul **tuo** account, dopo averti chiesto conferma,
e ti dà l'indirizzo. Dal telefono aprilo e scegli "Aggiungi a schermata Home".

- La pagina è **pubblica**: chiunque abbia l'indirizzo vede grafici e analisi. Non contiene dati personali
  né dati del conto. Controlla che il tuo broker permetta di ripubblicare i suoi prezzi.
- Funziona solo se il PC è acceso e l'app è avviata: è il PC a inviare i dati, a ogni candela.
- Sul telefono vedi l'analisi con 1–3 minuti di ritardo.
- Se il PC smette di inviare per più di 15 minuti la pagina lo dice (PUBBLICAZIONE FERMA) e blocca il verdetto.
- Per smettere di pubblicare: `publish.enabled: false` in `config\local.yaml`.

## Leggere la pagina

In alto a destra c'è lo stato dei dati:

| Scritta | Significato |
|---|---|
| LIVE / ONLINE · candela 14:35 | dati aggiornati; ONLINE è la pagina del telefono |
| mercato chiuso | fine settimana, festivo o pausa giornaliera: l'analisi è ferma all'ultima candela |
| FEED FERMO | mercato aperto ma non arrivano candele da più di 15 minuti |
| FONTE IN ERRORE | MetaTrader è chiuso o scollegato |
| PUBBLICAZIONE FERMA | solo sul telefono: il PC non invia da più di 15 minuti |

Il **verdetto** ha tre stati:

| Verdetto | Significato |
|---|---|
| VALIDO | un setup ha tutte le condizioni, conferma compresa, e nessun filtro lo blocca |
| IN ATTESA | c'è un setup ma manca la conferma sul timeframe basso |
| NO TRADE | nessun setup, oppure un filtro blocca (il motivo è scritto sotto) |

I filtri che bloccano: news ad alto impatto vicina, calendario news non disponibile, mercato chiuso,
spread anomalo o non verificabile, gap di apertura, candele mancanti, feed fermo, fonte in errore. Nel dubbio l'app blocca:
senza calendario news verificato il verdetto non è mai VALIDO.

Sotto trovi la sintesi in parole, i setup con la lista delle condizioni (✓ e ✗), il contesto dei timeframe
alti, mercato e news, e lo stato dei dati. I pulsanti in alto accendono e spengono i livelli sul grafico.

## Impostazioni

Le tue impostazioni stanno in **`config\local.yaml`**: un file solo tuo, che gli aggiornamenti dell'app non
toccano. Per crearlo copia `config\local.example.yaml`, rinominalo `local.yaml` e tieni solo le righe che
ti servono. Le più comuni:

```yaml
feeds:
  mt5_live:
    source_tz: NY+7          # fuso del server del broker: lo propone `Controlla MetaTrader.bat`
live:
  max_followed: 12           # quanti strumenti si possono seguire insieme
instruments:
  US30:                      # il nome è quello del tuo MetaTrader
    spread_typical: 1.5      # spread normale deciso da te, al posto di quello misurato dall'app
```

Di solito la sezione `instruments` non serve: nomi, spread e pause arrivano dal terminale.

Dopo una modifica chiudi e riavvia l'app.

## Se qualcosa non va

| Cosa vedi | Cosa fare |
|---|---|
| `Installa.bat`: "Non trovo Python" | installa Python 3.12 da python.org spuntando "Add python.exe to PATH", poi riesegui |
| "Terminale MT5 non raggiungibile" | apri MetaTrader 5 e controlla che sia collegato al conto; l'app si ricollega da sola |
| "il simbolo ... non esiste nel terminale" | il broker non lo offre più: toglilo e scegline un altro da **Strumenti…** |
| "Segui già 12 strumenti" | togline uno dai seguiti, in cima all'elenco di **Strumenti…**, poi aggiungi quello nuovo |
| Uno strumento manca dall'elenco | `Controlla MetaTrader.bat` mostra i gruppi del broker lasciati fuori; un simbolo si può far entrare da `config\local.yaml` (esempio in `local.example.yaml`) |
| "MetaTrader scarica lo storico…" | è la prima volta per quello strumento: aspetta mezzo minuto |
| SPREAD NON VERIFICABILE | il terminale non dà lo spread di quello strumento: l'app non può controllarlo e blocca |
| "l'ultimo tick risulta ... nel futuro" | il fuso del server è diverso: `Controlla MetaTrader.bat` propone quello giusto |
| SPREAD ANOMALO | lo spread è oltre 3 volte quello normale dello strumento (misurato sulle sue candele): succede a mercato sottile o intorno alle news |
| News: dati assenti | il calendario non si è scaricato; l'app riprova da sola e nel frattempo blocca |
| PUBBLICAZIONE FERMA sul telefono | il PC è spento o l'app è chiusa: va riavviata |
| "Pagina pubblica: invio fallito" nella scheda Dati | manca la rete o l'accesso a GitHub (`gh auth login`); l'app riprova ogni minuto |
| La finestra nera mostra un errore e si ferma | leggi il messaggio: di solito manca l'installazione o MetaTrader 5 non è collegato |

## Aggiornare e disinstallare

- **Aggiornare**: scompatta la versione nuova sopra la cartella esistente (o `git pull` se l'hai scaricata
  con Git) e riesegui `Installa.bat`. `config\local.yaml` resta com'è.
- **Disinstallare**: chiudi l'app, cancella la cartella e l'icona sul desktop. L'app non scrive altrove.

## Da sapere

- L'app legge soltanto: non può aprire, modificare o chiudere operazioni, e non legge i dati del conto.
- Non è consulenza finanziaria. Le decisioni e i rischi restano tuoi.
- La spiegazione scritta da Claude è spenta e facoltativa: l'app è completa anche senza (dettagli in `README.md`).
- I dettagli tecnici sono in `README.md`.
