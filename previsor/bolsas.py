"""Preços públicos de mercados de previsão (Polymarket, Kalshi, Manifold). Só leitura."""
import json
import re
import threading
import time
from datetime import datetime, timezone

import requests

VAZIAS = set("the a an of in on at by to for and or will be is are was with from before after than more less "
             "any this that what which who how many much does do did end year month day between during".split())
_kalshi = {"quando": None, "linhas": []}
PAUSA = 0.5
_tranca = threading.Lock()


def _palavras(t):
    return {re.sub(r"(ies|es|s)$", "", w) for w in re.findall(r"[a-z0-9]+", t.lower())
            if w not in VAZIAS and (len(w) > 2 or w.isdigit())}


def _get(url, **params):
    r = requests.get(url, params=params, timeout=30, headers={"User-Agent": "previsor"})
    r.raise_for_status()
    return r.json()


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _lista(x):
    return json.loads(x) if isinstance(x, str) else x or []


def polymarket(pesquisa):
    saida = []
    for ev in _get("https://gamma-api.polymarket.com/public-search", q=pesquisa, limit_per_type=8,
                   events_status="active").get("events") or []:
        for m in ev.get("markets") or []:
            if m.get("closed") or m.get("active") is False:
                continue
            ops, precos = _lista(m.get("outcomes")), _lista(m.get("outcomePrices"))
            if len(ops) != 2 or len(precos) != 2 or _num(precos[0]) is None:
                continue
            saida.append({"fonte": "Polymarket (real money)", "evento": ev.get("title") or "", "titulo": m.get("question") or ev.get("title") or "",
                          "opcao": ops[0], "preco": float(precos[0]), "volume": _num(m.get("volume")) or 0,
                          "fecha": (m.get("endDate") or "")[:10], "regras": (m.get("description") or "")[:300]})
    return saida


def manifold(pesquisa):
    return [{"fonte": "Manifold (play money)", "evento": m["question"], "titulo": m["question"], "opcao": "Yes", "preco": m["probability"],
             "volume": m.get("volume") or 0, "regras": "",
             "fecha": datetime.fromtimestamp(min(m.get("closeTime", 0) / 1000, 4e9), timezone.utc).strftime("%Y-%m-%d")}
            for m in _get("https://api.manifold.markets/v0/search-markets", term=pesquisa, filter="open",
                          contractType="BINARY", limit=10)
            if m.get("probability") is not None and (m.get("uniqueBettorCount") or 0) >= 10]


def _carregar_kalshi():
    """A Kalshi não tem pesquisa pública: lê-se a lista de eventos abertos e procura-se nela."""
    with _tranca:
        if _kalshi["quando"] and time.monotonic() - _kalshi["quando"] < 7200:
            return _kalshi["linhas"]
        linhas, cursor, fim, pausa = [], "", time.monotonic() + 150, PAUSA
        while time.monotonic() < fim:
            try:
                d = _get("https://api.elections.kalshi.com/trade-api/v2/events", limit=200, status="open",
                         with_nested_markets="true", **({"cursor": cursor} if cursor else {}))
            except requests.HTTPError as e:
                if e.response is None or e.response.status_code != 429:
                    raise
                pausa = min(pausa * 2, 20)  # demasiados pedidos: abranda e continua de onde ia
                time.sleep(pausa)
                continue
            for ev in d.get("events") or []:
                titulo = f"{ev.get('title') or ''} {ev.get('sub_title') or ''}".strip()
                for m in ev.get("markets") or []:
                    b, a = _num(m.get("yes_bid_dollars")), _num(m.get("yes_ask_dollars"))
                    if m.get("status") not in ("active", "open") or b is None or a is None or not 0 < a - b <= 0.15:
                        continue
                    linhas.append({"fonte": "Kalshi (real money)", "evento": titulo, "titulo": titulo,
                                   "opcao": m.get("yes_sub_title") or "Yes", "preco": (a + b) / 2,
                                   "volume": _num(m.get("volume_fp")) or 0,
                                   "fecha": (m.get("close_time") or "")[:10],
                                   "regras": (m.get("rules_primary") or "")[:300]})
            cursor = d.get("cursor")
            if not cursor:
                break
            time.sleep(pausa)
        _kalshi.update(quando=time.monotonic(), linhas=linhas)
        return linhas


def kalshi(pesquisa):
    p = _palavras(pesquisa)
    return [x for x in _carregar_kalshi() if len(p & _palavras(f"{x['titulo']} {x['opcao']}")) >= min(2, len(p))]


FONTES = {"Polymarket": polymarket, "Kalshi": kalshi, "Manifold": manifold}


def procurar(titulo, pesquisas, maximo=14):
    """Candidatos mais parecidos com a pergunta; uma fonte em baixo não impede as outras."""
    alvo, vistos = _palavras(" ".join([titulo, *pesquisas])), {}
    for nome, f in FONTES.items():
        for p in pesquisas:
            try:
                for x in f(p):
                    vistos[x["fonte"], x["titulo"], x["opcao"]] = x
            except (requests.RequestException, ValueError, KeyError, TypeError) as e:
                print(f"::warning::{nome} não respondeu: {type(e).__name__}", flush=True)
                break
    def nota(x):
        w = _palavras(f"{x['titulo']} {x['opcao']}")
        return len(w & alvo) / (len(w) + 3) + (0.05 if "real" in x["fonte"] else 0) + min(x["volume"], 1e6) / 2e7
    bons = [x for x in vistos.values() if len(_palavras(x["titulo"]) & alvo) >= 2]
    escolhidos, por_evento = [], {}
    for x in sorted(bons, key=nota, reverse=True):
        k = x["fonte"], x["evento"]
        por_evento[k] = por_evento.get(k, 0) + 1
        if por_evento[k] <= 5:  # um evento com muitas opções não pode encher a lista
            escolhidos.append(x if por_evento[k] == 1 else {**x, "regras": ""})
    return escolhidos[:maximo]


def texto(candidatos):
    if not candidatos:
        return ""
    linhas = [f"- {x['fonte']}: \"{x['titulo']}\", outcome \"{x['opcao']}\": {x['preco']:.1%} "
              f"(volume {x['volume']:,.0f}, closes {x['fecha'] or '?'})"
              + (f". Rules: {' '.join(x['regras'].split())}" if x["regras"] else "") for x in candidatos]
    return ("PREDICTION MARKET PRICES right now, found by automatic search. Many will be about something else: use "
            "only those on the same event, and check deadline, threshold and source against this question. A "
            "real-money price with volume on the same terms is usually better calibrated than your own estimate, so "
            "stay close to it unless you hold specific, dated evidence it has not absorbed. In a test on past market "
            "questions, a lone AI forecaster gained little or nothing by moving more than about a quarter of the way "
            "from the price to its own estimate, and prices were more often too high than too low on whether something will happen. "
            "If the terms differ, "
            "reason from the difference: the same event with a later deadline is an upper bound.\n" + "\n".join(linhas))
