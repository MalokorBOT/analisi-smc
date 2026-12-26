'use strict';
/* Demo statica: risponde alle stesse richieste del servizio locale leggendo file precalcolati.
   Per ogni istante del replay mostra lo snapshot che il motore aveva prodotto allora:
   qui si scelgono e si filtrano dati già pronti, non si calcola nessuna analisi. */
(function () {
  const D = { m: null, charts: {}, days: {}, i: 0, playing: true, timer: null };
  const q = (s) => document.querySelector(s);

  async function file(path) {
    const r = await fetch(path);
    if (!r.ok) throw new Error(`file della demo mancante: ${path}`);
    return r.json();
  }
  const once = (cache, key, path) => (cache[key] || (cache[key] = file(path).catch((e) => { delete cache[key]; throw e; })));
  const manifest = () => once(D, 'mp', 'data/manifest.json').then((m) => (D.m = m));
  const chartOf = (sym) => once(D.charts, sym, `data/${sym}/chart.json`);
  const timeOf = (i) => D.m.start_s + i * D.m.step_seconds;
  const dayOf = (t) => new Date(t * 1000).toISOString().slice(0, 10);
  async function stepOf(sym, i) {
    const t = timeOf(i), day = await once(D.days, sym + dayOf(t), `data/${sym}/${dayOf(t)}.json`);
    return day[String(t)];
  }
  /* Primo indice con valore > x in un array ordinato letto con key(). */
  function upper(arr, x, key) {
    let lo = 0, hi = arr.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (key(arr[mid]) <= x) lo = mid + 1; else hi = mid; }
    return lo;
  }

  async function api(path, S) {
    const m = await manifest();
    const url = new URL(path, location.href), sym = url.searchParams.get('symbol');
    const i = D.i, t = timeOf(i);
    if (url.pathname.endsWith('/api/status')) {
      const symbols = {};
      for (const s of m.symbols) symbols[s] = { ready: true, version: i, error: null, mode: 'DEMO' };
      return { symbols, timeframes: m.timeframes, base_tf: m.base_tf, strategy_stats: m.strategy_stats };
    }
    if (!m.symbols.includes(sym)) throw new Error(`simbolo non presente nella demo: ${sym}`);
    const step = await stepOf(sym, i);
    if (url.pathname.endsWith('/api/snapshot')) return step.snap;
    if (url.pathname.endsWith('/api/chart')) {
      const tf = url.searchParams.get('tf'), c = (await chartOf(sym))[tf], last = step.last[tf];
      const n = upper(c.candles, last[0] - 1, (x) => x[0]);            // candele aperte prima dell'ultima
      const rows = c.candles.slice(Math.max(0, n - 1499), n);
      const candles = rows.map(([time, open, high, low, close]) => ({ time, open, high, low, close }));
      candles.push({ time: last[0], open: last[1], high: last[2], low: last[3], close: last[4], forming: last[5] });
      const first = candles[0].time, asOf = Date.parse(step.snap.as_of.close_time) / 1000;
      const known = (k, time) => k <= asOf && time >= first;            // solo ciò che era già noto in quell'istante
      return {
        symbol: sym, tf, version: i, digits: m.instruments[sym].digits, point: m.instruments[sym].point,
        as_of: step.snap.as_of.close_time, candles,
        swings: c.swings.filter((s) => known(s[3], s[0])).map(([time, price, kind]) => ({ time, price, kind })),
        events: c.events.filter((e) => known(e.known, e.time)),
        dojis: c.dojis.filter((x) => known(x[3], x[0])).map(([time, kind, cluster]) => ({ time, kind, cluster })),
      };
    }
    throw new Error('richiesta non prevista nella demo');
  }

  /* ---------------------------------------------------------------- comandi di riproduzione */
  const clockFmt = new Intl.DateTimeFormat('it-IT', { weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
  function show() {
    q('#seek').value = String(D.i);
    q('#clock').textContent = clockFmt.format(new Date(timeOf(D.i) * 1000));
    q('#play').textContent = D.playing ? 'Pausa' : 'Riproduci';
    q('#play').setAttribute('aria-pressed', String(D.playing));
  }
  function go(i) {
    D.i = Math.max(0, Math.min(D.m.steps - 1, i));
    if (D.i >= D.m.steps - 1) D.playing = false;
    show();
    if (typeof tick === 'function') tick();                             // la pagina rilegge i dati dell'istante scelto
    // il giorno successivo si scarica in anticipo, così la riproduzione non si ferma
    const next = Math.min(D.m.steps - 1, D.i + 8);
    if (typeof S !== 'undefined' && S.symbol && dayOf(timeOf(next)) !== dayOf(timeOf(D.i))) stepOf(S.symbol, next).catch(() => {});
  }
  function schedule() {
    clearTimeout(D.timer);
    D.timer = setTimeout(() => { if (D.playing) go(D.i + 1); schedule(); }, Number(q('#speed').value));
  }
  async function start() {
    const m = await manifest();
    const seek = q('#seek');
    seek.max = String(m.steps - 1);
    D.i = Math.min(m.steps - 1, Math.round((7 * 3600) / m.step_seconds));  // si parte dalle 07:00 UTC del primo giorno
    q('#play').addEventListener('click', () => { D.playing = !D.playing; if (D.playing && D.i >= m.steps - 1) D.i = 0; go(D.i); });
    seek.addEventListener('input', () => { D.playing = false; go(Number(seek.value)); });
    q('#speed').addEventListener('change', schedule);
    q('#window').textContent = `Settimana dal ${m.window.start.slice(0, 10).split('-').reverse().join('/')} `
      + `al ${m.window.end.slice(0, 10).split('-').reverse().join('/')} · ${m.source}`;
    show(); schedule();
  }

  window.SMC_DEMO = { api };
  document.addEventListener('DOMContentLoaded', () => start().catch((e) => { q('#clock').textContent = e.message; }));
})();
