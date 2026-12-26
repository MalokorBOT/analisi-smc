"""Test di M4: sintesi a frasi fisse, controllo sul testo dell'LLM, cache e API (nessuna chiamata reale)."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

from engine.config import load_config
from llm import Explainer, check, facts_text
from llm.explain import FALLBACK_BETA, SYSTEM
from server.app import make_handler
from tests.test_live import _service

LLM = {**load_config()["llm"], "enabled": True}      # i test provano la funzione accesa, comunque sia la configurazione


def _snap():
    svc, src, ts, k = _service()
    svc.refresh("EURUSD")
    return svc, svc.snapshot("EURUSD")


class FakeClient:
    """Stessa forma della risposta dell'SDK: content a blocchi, stop_reason, usage."""

    def __init__(self, text="", stop_reason="end_turn", error=None):
        self.text, self.stop_reason, self.error, self.calls = text, stop_reason, error, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        return SimpleNamespace(
            stop_reason=self.stop_reason, model=kw["model"],
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=self.text)],
            usage=SimpleNamespace(input_tokens=900, output_tokens=180))


def test_briefing_is_in_snapshot_and_uses_only_snapshot_values():
    _, snap = _snap()
    keys = [b["key"] for b in snap["briefing"]]
    assert keys == ["verdetto", "topdown", "livelli", "setup", "news", "mercato"]
    text = facts_text(snap)
    nd = 5
    assert f"{snap['as_of']['price']:.{nd}f}".replace(".", ",") in text, "prezzi con la virgola decimale"
    assert "NO TRADE" in text and "non può essere VALIDO" in text, "senza calendario la sintesi lo dice"
    for tf in ("1D", "4H", "1H"):
        assert f"{tf} " in text
    assert "generated_at" not in text and snap["generated_at"] not in text, "niente orologio reale: lo stesso stato dà lo stesso testo"


def test_check_rejects_invented_numbers_verdicts_and_advice():
    _, snap = _snap()
    price = f"{snap['as_of']['price']:.5f}"
    good = (f"Il verdetto è NO TRADE: manca un calendario news verificato. Il prezzo è {price} "
            "e sul 4H il quadro resta quello descritto dal motore.")
    assert check(good, snap) == []
    assert check(good.replace(price, price.replace(".", ",")), snap) == [], "stesso numero con la virgola decimale"
    rounded = good.replace(price, price[:-1])
    assert any("numeri non presenti" in p for p in check(rounded, snap)), "un arrotondamento è già un calcolo"
    assert any("numeri non presenti" in p for p in check(good + " Mancano circa 37 pip al livello.", snap))
    assert any("verdetto diverso" in p for p in check(good + " In pratica il setup è VALIDO.", snap))
    assert check(good + " Il segnale non è valido finché manca il calendario.", snap) == [], "la parola comune non è un verdetto"
    assert any("operativa" in p for p in check(good + " Conviene aspettare e poi vendere.", snap))
    assert check("   ", snap) == ["testo vuoto"]
    assert any("troppo lungo" in p for p in check(good + " parola" * 600, snap))


def test_explainer_sends_only_briefing_and_caches_per_state():
    _, snap = _snap()
    ok_text = "Il verdetto è NO TRADE perché manca un calendario news verificato."
    client = FakeClient(ok_text)
    ex = Explainer(LLM, client=client)
    r = ex.explain(snap)
    assert r["status"] == "OK" and r["text"] == ok_text and r["cached"] is False
    assert r["usage"] == {"input_tokens": 900, "output_tokens": 180} and r["as_of"] == snap["as_of"]["close_time"]
    sent = client.calls[0]
    assert sent["model"] == "claude-opus-5-6" and sent["system"] == SYSTEM
    assert sent["betas"] == [FALLBACK_BETA] and sent["fallbacks"] == "default"
    assert sent["output_config"] == {"effort": LLM["effort"]}
    assert "thinking" not in sent and "temperature" not in sent, "parametri che questo modello rifiuta"
    user = sent["messages"][0]["content"]
    assert facts_text(snap) in user
    for raw in ("schema_version", "fill_pct", "confirmed_at", '"levels"'):
        assert raw not in user, "all'LLM non arrivano i dati grezzi, solo le frasi del motore"

    assert ex.explain(snap)["cached"] is True and len(client.calls) == 1, "stesso stato: nessuna seconda richiesta"
    other = json.loads(json.dumps(snap))
    other["briefing"][0]["text"] += " (candela successiva)"
    assert ex.explain(other)["cached"] is False and len(client.calls) == 2


def test_explainer_discards_bad_text_and_reports_failures():
    _, snap = _snap()
    bad = Explainer(LLM, client=FakeClient("Il prezzo salirà del 12% entro domani, compra ora."))
    r = bad.explain(snap)
    assert r["status"] == "SCARTATA" and r["text"] is None and len(r["problems"]) == 2
    refused = Explainer(LLM, client=FakeClient("", stop_reason="refusal")).explain(snap)
    assert refused["status"] == "ERRORE" and "declinato" in refused["error"]
    cut = Explainer(LLM, client=FakeClient("Il verdetto è", stop_reason="max_tokens")).explain(snap)
    assert cut["status"] == "ERRORE" and cut["text"] is None, "una risposta troncata non si mostra"
    down = FakeClient(error=OSError("rete assente"))
    ex = Explainer(LLM, client=down)
    assert ex.explain(snap)["status"] == "ERRORE"
    ex.explain(snap)
    assert len(down.calls) == 2, "un errore non resta in cache: si può riprovare"
    nologin = Explainer(LLM, client=FakeClient(error=TypeError('"Could not resolve authentication method. Expected one of api_key"')))
    assert "nessun accesso ad Anthropic" in nologin.explain(snap)["error"], "messaggio chiaro quando manca l'accesso"
    broke = Explainer(LLM, client=FakeClient(error=RuntimeError("400 Your credit balance is too low to access the Anthropic API.")))
    assert "non ha crediti API" in broke.explain(snap)["error"], "messaggio chiaro quando mancano i crediti"
    off = Explainer({**LLM, "enabled": False}, client=FakeClient("x"))
    assert off.info()["enabled"] is False and off.explain(snap)["status"] == "NON_DISPONIBILE"
    # il verdetto del motore non dipende mai dall'LLM
    assert snap["verdict"]["state"] == "NO_TRADE"


def test_explain_api_needs_local_page_header():
    svc, snap = _snap()
    client = FakeClient("Il verdetto è NO TRADE perché manca un calendario news verificato.")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_port
    httpd.RequestHandlerClass = make_handler(svc, {}, port, Explainer(LLM, client=client))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        def call(path, method="POST", headers=None):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"" if method == "POST" else None,
                                         method=method, headers=headers or {})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:     # il primo import di anthropic può durare molti secondi
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        assert call("/api/explain?symbol=EURUSD")[0] == 403, "senza l'intestazione della pagina: rifiutata"
        assert call("/api/explain?symbol=EURUSD", headers={"X-SMC": "1", "Origin": "https://evil.example"})[0] == 403
        assert call("/api/explain?symbol=EURUSD", method="GET", headers={"X-SMC": "1"})[0] == 404, "mai con una GET"
        assert client.calls == [], "nessuna richiesta rifiutata ha raggiunto l'LLM"
        code, body = call("/api/explain?symbol=EURUSD", headers={"X-SMC": "1", "Origin": f"http://127.0.0.1:{port}"})
        assert code == 200 and body["status"] == "OK" and len(client.calls) == 1
        assert call("/api/explain?symbol=XXX", headers={"X-SMC": "1"})[0] == 404
        code, st = call("/api/status", method="GET")
        assert st["llm"] == {"enabled": True, "installed": True, "model": "claude-opus-5-6"}
        assert st["symbols"]["EURUSD"]["news_status"] == "DATI_ASSENTI"
    finally:
        httpd.shutdown()
        httpd.server_close()
