"""Segunda fonte de notícias, independente da pesquisa do Claude. Só leitura.

AskNews se houver chave (ASKNEWS_API_KEY; gratuito para quem concorre à Metaculus, só
para as competições). Sem chave, ou se falhar, o índice aberto GDELT, que não exige registo.
"""
import os
import threading
import time
from datetime import datetime

import requests

PAUSA_GDELT = 6  # o GDELT pede no máximo um pedido de cinco em cinco segundos
ESPERAS = (10, 20, 40, 60)  # os endereços do GitHub são partilhados e o GDELT recusa-os muitas vezes
_tranca = threading.Lock()
_ultimo = {"gdelt": 0.0}


def asknews(titulo, pesquisas):
    """Últimas 48 horas (1 crédito) e arquivo de 60 dias (5 créditos), por significado e por palavras."""
    saida = []
    for estrategia, n in (("latest news", 6), ("news knowledge", 10)):
        r = requests.get("https://api.asknews.app/v1/news/search", timeout=60,
                         headers={"Authorization": f"Bearer {os.environ['ASKNEWS_API_KEY']}"},
                         params={"query": titulo[:400], "n_articles": n, "return_type": "dicts",
                                 "strategy": estrategia})
        r.raise_for_status()
        for a in r.json().get("as_dicts") or []:
            saida.append({"titulo": a.get("eng_title") or "", "url": str(a.get("article_url") or ""),
                          "dia": str(a.get("pub_date") or "")[:10], "resumo": a.get("summary") or ""})
    return saida


def _gdelt(pesquisa):
    for espera in ESPERAS:
        with _tranca:
            time.sleep(max(0, _ultimo["gdelt"] + PAUSA_GDELT - time.monotonic()))
            r = requests.get("https://api.gdeltproject.org/api/v2/doc/doc", timeout=40, headers={"User-Agent": "previsor"},
                             params={"query": f"{pesquisa} sourcelang:english", "mode": "ArtList", "format": "json",
                                     "maxrecords": 25, "timespan": "3w", "sort": "HybridRel"})
            _ultimo["gdelt"] = time.monotonic()
        if r.status_code != 429 and r.text.lstrip().startswith("{"):
            return r.json().get("articles") or []
        if r.status_code != 429 and r.ok:  # pesquisa recusada: a explicação vem em texto simples
            return []
        time.sleep(espera)
    raise ValueError(f"GDELT: {r.status_code}")


def gdelt(titulo, pesquisas):
    saida = []
    for p in pesquisas[:2]:
        p = " ".join("".join(c if c.isalnum() or c in " -" else " " for c in p).split())
        for a in _gdelt(p) if len(p) > 4 else []:
            d = a.get("seendate") or ""
            saida.append({"titulo": " ".join((a.get("title") or "").split()), "url": a.get("url") or "",
                          "dia": f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 else "", "resumo": ""})
    return saida


def procurar(titulo, pesquisas, maximo=16):
    """(nome da fonte, artigos sem repetições); ("", []) se nada responder."""
    fontes = ([("AskNews", asknews)] if os.environ.get("ASKNEWS_API_KEY") else []) + [("GDELT", gdelt)]
    for nome, f in fontes:
        try:
            vistos, bons = set(), []
            for a in f(titulo, pesquisas):
                k = a["titulo"].lower()[:60]
                if a["titulo"] and a["url"].startswith("http") and k not in vistos:
                    vistos.add(k)
                    bons.append(a)
            if bons:
                return nome, bons[:maximo]
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"::warning::{nome} não respondeu: {type(e).__name__} {e if nome == 'GDELT' and isinstance(e, ValueError) else ''}", flush=True)
    return "", []


def texto(nome, artigos):
    if not artigos:
        return ""
    linhas = [f"- {a['dia'] or '?'} | {a['titulo'][:200]} | {a['url']}"
              + (f"\n  {' '.join(a['resumo'].split())[:600]}" if a["resumo"] else "") for a in artigos]
    return (f"NEWS LEADS from a second, independent search engine ({nome}), found automatically. Many may be "
            "irrelevant. Dates are when the article was seen, not when the event happened. Use them to check that "
            "your own search missed nothing recent; open the ones that matter before relying on them.\n"
            + "\n".join(linhas))
