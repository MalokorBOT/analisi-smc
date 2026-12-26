# Lezioni di Analisi SMC

Quaderno di chi mantiene l'app: fatti misurati e trappole già pagate. Ogni riga ha una prova: se non si può
provare, non è una lezione.

## Usare

| Quando | Cosa è successo | Regola | Prova |
|---|---|---|---|
| 28/12/2026 | Aggiungere dalla pagina uno strumento mai aperto fermava la pagina 17–20 secondi; dopo la prima correzione ancora 8 | Lo storico di un simbolo nuovo lo fa scaricare `MT5Source.warm_up` in un processo a parte, e finché `LiveService._warming` non è vuoto `refresh` non legge nulla dal terminale | `test_new_instrument_history_is_prepared_aside_and_nothing_is_read_meanwhile`. Col terminale vero: seguire 4 simboli mai aperti e chiedere intanto `/api/status` e `/api/snapshot` 280 volte, la più lenta 0,36 s. → `mestiere`, `app.md` |
| 28/12/2026 | Con 12 seguiti su 12 il menu rifiutava il tredicesimo senza far capire come liberare un posto | I seguiti stanno in cima all'elenco con la scritta «togli», e la riga in alto dice cosa fare quando si è al massimo | Aprire **Strumenti…** con l'elenco pieno: il primo gruppo è «Seguiti · 12» |

## Tecnica

| Trappola | Regola |
|---|---|
| Una chiamata al modulo `MetaTrader5` tiene fermo tutto il processo Python finché non torna, server della pagina compreso. E il terminale, mentre scarica lo storico di un simbolo, mette in coda ogni altra lettura (misurato: una lettura di EURUSD da 6 ms a 16 s) | Mai una chiamata a MT5 dal processo del servizio mentre c'è uno scarico in corso; gli scarichi stanno in un sottoprocesso |
| Le prove automatiche usano una fonte finta, che risponde subito: i tempi del terminale non li vedono | Ogni modifica al collegamento con MT5 si prova anche col terminale vero: `python -m server.app --source mt5 --port 8799 --no-publish` |
| `copy_rates_from_pos` funziona anche senza `symbol_select` e non aggiunge nulla al Market Watch. La prima lettura di un simbolo dura da 1 a 20 secondi, le successive 30–50 ms | I tempi del motore si misurano alla seconda lettura |
| I nomi dei simboli cambiano da broker a broker e hanno punti, cancelletti e suffissi (`EURUSD.r`, `#US30`) | Un nome di simbolo non diventa mai un nome di file così com'è: passa da `file_key` (Python) e `fileKey` (pagina), provati insieme in `test_published_file_names_are_safe_and_the_page_computes_the_same` |
| La classe di uno strumento sta nel gruppo del simbolo (`path`), non nel nome: l'oro può stare sotto «Forex», gli indici sotto «CFD» | Le parole dei gruppi stanno in `catalog.groups` di `config/default.yaml`; i casi degli altri broker in `test_catalog_classifies_other_brokers_groups_and_leaves_out_the_rest` |
| Dopo una festività i dati risultano incompleti per 24 ore: la chiusura conta come candele mancanti | È il comportamento prudente, lasciato così: nel dubbio l'app blocca |
