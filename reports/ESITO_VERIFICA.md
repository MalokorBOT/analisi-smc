# Esito della verifica delle strategie A, B e D

Data: 25 dicembre 2026
Strumenti: EUR/USD, GBP/USD, NAS100, US30 — candele a 5 minuti Dukascopy (prezzi bid)
Periodi: 2024–2026 (misura e diagnosi) e 2021–2023 (verifica finale)

## Esito in breve

Nessuna delle tre strategie, così come è definita, mostra un vantaggio misurabile su 6 anni di dati.

| Strategia | Giudizio |
|---|---|
| A (trend 4H + order block con FVG + conferma LTF) | Non distinguibile da zero: troppo pochi trade per dire se funziona o perde |
| B (accumulo, sweep, inversione) | Perde sul 2024–2026; la variante provata peggiora |
| D (doji contestuale, 1R fisso) | Perde in modo solido: −0,09 R per trade su 1.445 trade |

Le due varianti che sembravano promettenti sono state verificate una sola volta su dati mai guardati (2021–2023), con il criterio scritto prima di scaricarli. Entrambe sono state **respinte**.

## 1. Prima misura: 2024–2026, parametri di default

| Strategia | Trade | Win rate | Win rate di pareggio | Expectancy | Profit factor | Drawdown max |
|---|---|---|---|---|---|---|
| A | 78 | 24,4% | 32,0% | −0,23 R | 0,68 | 27 R |
| B | 138 | 20,3% | 27,2% | −0,26 R | 0,68 | 54 R |
| D | 714 | 46,9% | 51,7% | −0,10 R | 0,82 | 82 R |

Il win rate di pareggio è quello che servirebbe con i guadagni e le perdite medie reali, spread incluso.

## 2. Diagnosi: tre varianti sul primo 70%, controllate sull'ultimo 30%

Expectancy in R ± errore standard, 4 strumenti insieme.

| Strategia | Versione | Trade 70% | Expectancy 70% | Trade 30% | Expectancy 30% |
|---|---|---|---|---|---|
| A | base | 52 | −0,39 ± 0,17 | 26 | +0,08 ± 0,34 |
| A | target fisso 2R | 78 | −0,07 ± 0,15 | 27 | −0,06 ± 0,27 |
| B | base | 95 | −0,31 ± 0,15 | 43 | −0,16 ± 0,30 |
| B | box ≤ 3 ATR | 13 | −0,71 ± 0,31 | 3 | non misurabile |
| D | base | 490 | −0,06 ± 0,05 | 224 | −0,19 ± 0,07 |
| D | solo livelli di timeframe alto | 199 | −0,08 ± 0,07 | 88 | −0,20 ± 0,11 |

Sul primo 70% era emerso un indizio: D sembrava positiva quando la doji toccava i massimi/minimi della sessione asiatica (+0,12 ± 0,09 su 113 trade) o PDH/PDL (+0,18 ± 0,23 su 20 trade). Era la riga migliore scelta tra nove, quindi andava verificata su dati nuovi.

## 3. Verifica finale: 2021–2023, lanciata una volta sola

Criterio dichiarato prima di scaricare i dati, sul totale dei 4 strumenti:

- **Confermata**: expectancy positiva, almeno 2 errori standard sopra zero, almeno 100 trade
- **Indizio debole**: expectancy positiva ma sotto quella soglia
- **Respinta**: expectancy zero o negativa

| Strategia | Versione | Trade | Win rate | Expectancy | Profit factor | Esito |
|---|---|---|---|---|---|---|
| A | base | 73 | 35,6% | +0,12 ± 0,21 | 1,19 | (riferimento) |
| A | target fisso 2R | 96 | 34,4% | −0,10 ± 0,13 | 0,85 | **Respinta** |
| D | base | 731 | 47,3% | −0,09 ± 0,04 | 0,84 | (riferimento) |
| D | solo Asia e PDH/PDL | 288 | 47,2% | −0,09 ± 0,06 | 0,84 | **Respinta** |

Le varianti per strumento:

| Strumento | A a 2R: trade | A a 2R: expectancy | D Asia/PDH: trade | D Asia/PDH: expectancy |
|---|---|---|---|---|
| EUR/USD | 25 | −0,55 | 66 | −0,13 |
| GBP/USD | 30 | +0,16 | 84 | −0,03 |
| NAS100 | 19 | +0,28 | 64 | +0,03 |
| US30 | 22 | −0,25 | 74 | −0,23 |

Le varianti per anno:

| Anno | A a 2R: trade | A a 2R: expectancy | D Asia/PDH: trade | D Asia/PDH: expectancy |
|---|---|---|---|---|
| 2021 | 35 | −0,48 | 94 | −0,28 |
| 2022 | 35 | +0,14 | 103 | +0,07 |
| 2023 | 26 | +0,10 | 91 | −0,07 |

## 4. Quadro su 6 anni

| Strategia | Trade | Expectancy | Lettura |
|---|---|---|---|
| D base | 1.445 | −0,09 R | Oltre 3 errori standard sotto zero: perde davvero |
| A base | 151 | −0,06 R | Positiva nel 2021–2023, negativa nel 2024–2026: compatibile con zero |
| A a 2R | 201 | −0,08 R | Stabile intorno al pareggio meno i costi in tre periodi diversi |
| B base | 138 (solo 2024–2026) | −0,26 R | Perde; non riverificata sul 2021–2023 |

## 5. Cosa concludo

1. **Smetto di tarare.** Tutti e 6 gli anni sono ormai stati guardati: ogni nuova variante sarebbe adattata al passato, senza più un periodo pulito per verificarla.
2. **L'indizio su D era caso.** Sui dati nuovi la variante fa esattamente come la base.
3. **Il motore funziona ed è verificato.** Livelli, struttura, FVG, order block e liquidità sono calcolati dal codice senza guardare il futuro (test dedicato superato).
4. **Come usare l'app.** Come strumento di analisi del contesto. I setup A, B e D vanno mostrati come sperimentali, con queste statistiche accanto, non come segnali.

## 6. Limiti di questa misura

- **Filtro news spento**: manca uno storico del calendario economico. Il risultato reale con il filtro potrebbe essere diverso.
- **Spread segnaposto**: valori tipici messi a mano in `config/instruments.yaml`, non quelli di un broker reale.
- **Prezzi Dukascopy**: le shadow di un altro broker sono leggermente diverse, soprattutto su NAS100 e US30.
- **Definizioni**: il risultato vale per queste regole, tradotte in codice con queste soglie. Non dice nulla su SMC applicato a mano con discrezionalità.

## 7. File

| Cosa | Dove |
|---|---|
| Dati 2024–2026 | `data\<SIMBOLO>_5m.csv` |
| Dati 2021–2023 | `data\2021_2023\<SIMBOLO>_5m.csv` |
| Backtest base, per strumento | `reports\<SIMBOLO>_summary.json`, `reports\<SIMBOLO>_trades.csv` |
| Diagnosi | `reports\diagnosis.json`, `reports\diagnosis_trades.csv` |
| Verifica finale | `reports\verify_2021_2023.json`, `reports\verify_2021_2023_trades.csv` |
| Per rifare i conti | `python -m backtest.run_all`, `python tools/diagnose.py`, `python tools/verify.py` |

## Aggiornamento del 26/12/2026

Backtest 2024–2026 rilanciati dopo una correzione al controllo "dati incompleti" sugli indici: la pausa
giornaliera 16:15–17:00 di New York veniva contata come candele mancanti e scartava segnali senza motivo.
Costo ipotizzato invariato. EUR/USD e GBP/USD: risultati identici al centesimo. NAS100 e US30: 8 trade in più
in tutto, nessuna strategia cambia segno in modo utile. La conclusione resta la stessa: nessun vantaggio verificato.

| Strumento | Strategia | Prima (trade, R medio) | Dopo (trade, R medio) |
|---|---|---|---|
| NAS100 | A | 16, −0,307 | 17, −0,348 |
| NAS100 | D | 138, −0,018 | 140, −0,004 |
| US30 | B | 18, −0,268 | 19, −0,068 |
| US30 | D | 187, −0,075 | 191, −0,074 |

Il periodo 2021–2023 non è stato rilanciato: era una verifica da leggere una volta sola.

