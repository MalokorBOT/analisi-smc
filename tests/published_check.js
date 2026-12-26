'use strict';
/* Prova dell'adattatore della pagina pubblicata (web/published.js) con rete e orologio finti.
   Stampa un JSON che tests/test_publish.py controlla. */
const pub = require('../web/published.js');

const CFG = { repo: 'u/r', branch: 'data', poll_ms: 120000, stale_after_s: 900 };
const T0 = Date.parse('2026-12-28T10:00:00Z');
const iso = (ms) => new Date(ms).toISOString().replace('.000', '');
const net = { now: T0, sha: 'aaa', apiDown: false, offline: false, published: T0 - 30000, branchPublished: null, calls: [] };

const statusAt = (ms) => ({
  published_at: iso(ms), stale_after_s: 900, timeframes: ['5m'],
  symbols: { EURUSD: { ready: true, version: 7, error: null, last_close: '2026-12-28T09:55:00Z', verdict: 'VALIDO' } },
});
const SNAP = {
  symbol: 'EURUSD', verdict: { state: 'VALIDO', reasons: [] }, briefing: [],
  setups: [{ id: 'a', state: 'VALIDO', blocking_reasons: [] }, { id: 'b', state: 'IN_ATTESA' }],
};
async function fetchFn(url) {
  net.calls.push(url);
  const reply = (code, body) => ({ ok: code === 200, status: code, json: async () => body });
  if (net.offline) throw new Error('rete assente');
  if (url.startsWith('https://api.github.com/')) return net.apiDown ? reply(403, {}) : reply(200, { object: { sha: net.sha } });
  const viaBranch = url.includes('/u/r/data/');
  if (url.includes('status.json')) return reply(200, statusAt(viaBranch && net.branchPublished != null ? net.branchPublished : net.published));
  if (url.includes('snapshot/EURUSD.json')) return reply(200, SNAP);
  return reply(404, {});
}

(async () => {
  const out = {};
  const page = pub.create(CFG, fetchFn, () => net.now);

  // 1. invio recente: dati letti dal commit, niente viene toccato
  let st = await page.api('/api/status');
  let snap = await page.api('/api/snapshot?symbol=EURUSD');
  out.fresh = { published: st.published, verdict: st.symbols.EURUSD.verdict, version: st.symbols.EURUSD.version,
    snapVerdict: snap.verdict, untouched: snap === SNAP, urls: net.calls.slice() };

  // 2. entro l'intervallo di controllo non si richiede nulla a GitHub
  net.calls = []; net.now += 60000;
  await page.api('/api/status'); await page.api('/api/snapshot?symbol=EURUSD');
  out.quiet = net.calls.length;

  // 3. il PC di casa smette di inviare: dopo la soglia tutto è bloccato
  net.now = T0 + 16 * 60000; net.calls = [];
  st = await page.api('/api/status'); snap = await page.api('/api/snapshot?symbol=EURUSD');
  out.stale = { published: st.published, verdict: st.symbols.EURUSD.verdict, snapVerdict: snap.verdict,
    setups: snap.setups.map((s) => [s.state, (s.blocking_reasons || []).slice(-1)[0]]), flag: snap.published_stale === true,
    originalIntact: SNAP.verdict.state === 'VALIDO' && SNAP.setups[0].state === 'VALIDO' };

  // 4. arriva un invio nuovo: si riparte
  net.published = net.now - 20000; net.sha = 'bbb'; net.now += 130000; net.calls = [];
  st = await page.api('/api/status'); snap = await page.api('/api/snapshot?symbol=EURUSD');
  out.recovered = { stale: st.published.stale, verdict: snap.verdict.state, urls: net.calls.slice() };

  // 5. GitHub nega il riferimento (limite di richieste): si legge il ramo, e lo si dice
  net.apiDown = true; net.branchPublished = net.published; net.now += 130000; net.calls = [];
  st = await page.api('/api/status');
  out.cache = { mode: st.published.mode, urls: net.calls.slice() };

  // 6. una copia in cache più vecchia non riporta indietro la pagina
  const newest = st.published.at;
  net.branchPublished = T0 - 3600000; net.now += 130000;
  st = await page.api('/api/status');
  out.noBackwards = st.published.at === newest;

  // 7. senza rete resta l'ultima copia, e l'età la fa scadere
  net.offline = true; net.now += 20 * 60000;
  st = await page.api('/api/status');
  out.offline = { stale: st.published.stale, verdict: st.symbols.EURUSD.verdict };

  // 8. senza rete e senza nessuna copia: errore chiaro, mai dati inventati
  const empty = pub.create(CFG, fetchFn, () => net.now);
  out.unreachable = await empty.api('/api/status').then(() => 'nessun errore', (e) => e.message);

  // 9. funzioni pure
  out.pure = {
    clockBehind: pub.freshness(iso(T0), 900, T0 - 5000),
    noDate: pub.freshness(undefined, 900, T0),
    edge: [pub.freshness(iso(T0), 900, T0 + 900000).stale, pub.freshness(iso(T0), 900, T0 + 901000).stale],
    chartFile: pub.fileOf('/api/chart?symbol=NAS100&tf=15m&limit=1500'),
    oddSymbol: pub.fileOf('/api/snapshot?symbol=../x'),      // nessun segno resta com'è: non si esce dalla cartella
    badSymbol: (() => { try { pub.fileOf('/api/snapshot?symbol='); return 'accettato'; } catch (e) { return 'rifiutato'; } })(),
    badTf: (() => { try { pub.fileOf('/api/chart?symbol=EURUSD&tf=../x'); return 'accettato'; } catch (e) { return 'rifiutato'; } })(),
  };
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
