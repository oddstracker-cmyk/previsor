"""Perguntas de mercado do Market Pulse: previsão estatística, sem modelo de linguagem.

Três formas: diferença de retornos entre dois ativos, valor de uma série no fim do
período e máximo do VIX no período. As séries leem-se das ligações que a própria
pergunta indica (Yahoo Finance e FRED). A incerteza vem dos movimentos diários
passados, ajustados à volatilidade atual; não há opinião sobre a direção.
"""
import math
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, unquote

import numpy as np
import requests

# Escolhidos na primeira metade de cada série histórica e julgados na segunda.
LAMBDA, PESO_RECENTE, JANELA_LONGA, PROXIMIDADE_VIX = 0.94, 0.7, 750, 0.25
MEMORIA, AMOSTRAS = 1500, 20000

FERIADOS = {date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26),
            date(2027, 5, 31), date(2027, 6, 18), date(2027, 7, 5), date(2027, 9, 6),
            date(2027, 11, 25), date(2027, 12, 24)}
MESES = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def yahoo(simbolo, anos=8):
    """[(dia, máximo, fecho)]; a última linha pode ser a sessão em curso."""
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(simbolo)}",
                     params={"range": f"{anos}y", "interval": "1d"}, timeout=30,
                     headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    d = r.json()["chart"]["result"][0]
    desvio, q = d["meta"].get("gmtoffset", 0), d["indicators"]["quote"][0]
    linhas = {}
    for t, h, c in zip(d["timestamp"], q["high"], q["close"]):
        if c and h:
            linhas[datetime.fromtimestamp(t + desvio, timezone.utc).date()] = (float(h), float(c))
    # A linha diária mais recente vem por vezes vazia; o último preço está no cabeçalho.
    t, c = d["meta"].get("regularMarketTime"), d["meta"].get("regularMarketPrice")
    if t and c:
        dia = datetime.fromtimestamp(t + desvio, timezone.utc).date()
        if dia not in linhas and dia > max(linhas):
            linhas[dia] = (float(d["meta"].get("regularMarketDayHigh") or c), float(c))
    return [(k, *v) for k, v in sorted(linhas.items())]


def fred(serie):
    r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": serie}, timeout=30)
    r.raise_for_status()
    saida = []
    for linha in r.text.splitlines()[1:]:
        dia, _, v = linha.partition(",")
        try:
            saida.append((date.fromisoformat(dia), float(v), float(v)))
        except ValueError:
            continue  # os feriados vêm sem valor
    return saida


def buscar(nome):
    return fred(nome[5:]) if nome.startswith("FRED:") else yahoo(nome)


def periodo(q):
    """(primeiro dia, último dia) a partir de rótulos como 'Dec 21 - Jan 1'."""
    a = re.findall(r"([A-Z][a-z]{2})[a-z]*\.? (\d{1,2})(?:, \d{4})?\s*[-\u2013\u2014]\s*"
                   r"(?:([A-Z][a-z]{2})[a-z]*\.? )?(\d{1,2})", q.get("label") or q["title"])
    if not a or not q.get("scheduled_resolve_time"):
        return None
    m1, d1, m2, d2 = a[-1]
    m1, m2 = MESES.get(m1.lower()), MESES.get((m2 or m1).lower())
    if not m1 or not m2:
        return None
    ref = datetime.fromisoformat(q["scheduled_resolve_time"].replace("Z", "+00:00")).date()
    fim = min((date(ref.year + k, m2, int(d2)) for k in (-1, 0, 1)), key=lambda x: abs(x - ref))
    ini = date(fim.year - (m1 > m2), m1, int(d1))
    return (ini, fim) if 3 <= (fim - ini).days <= 45 and abs((fim - ref).days) <= 21 else None


def ler(q):
    """Forma, séries e período, ou None se a pergunta não for desta família."""
    p = periodo(q)
    if not p or q["type"] not in ("numeric", "discrete"):
        return None
    texto = " ".join(str(q.get(k) or "") for k in ("resolution_criteria", "fine_print"))
    titulo = q["title"].lower()
    ys = list(dict.fromkeys(unquote(s) for s in re.findall(r"finance\.yahoo\.com/quote/([^/)\s?\"\]]+)", texto)))
    fs = list(dict.fromkeys(re.findall(r"fred\.stlouisfed\.org/series/(\w+)", texto)))
    base = {"inicio": p[0], "fim": p[1]}
    if "exceed" in titulo and "return" in titulo and len(ys) == 2:
        return {**base, "forma": "difference of returns", "series": ys}
    if "maximum" in titulo and "vix" in titulo:
        return {**base, "forma": "maximum", "series": ["^VIX"]}
    if "ending value" in titulo or "closing value" in titulo:
        if len(fs) == 1 and not ys:
            return {**base, "forma": "ending value", "series": ["FRED:" + fs[0]]}
        if len(ys) == 1 and not fs:
            return {**base, "forma": "ending value", "series": ys}
    return None


def dias_uteis(a, b):
    """Dias de negociação em ]a, b]."""
    return sum((a + timedelta(days=i)).weekday() < 5 and a + timedelta(days=i) not in FERIADOS
               for i in range(1, (b - a).days + 1))


def volatilidade(x):
    """Desvio diário conhecido no fim de cada dia; só usa o passado."""
    x2 = np.asarray(x, float) ** 2
    ew = np.empty(len(x2))
    ew[0] = x2[:20].mean()
    for i in range(1, len(x2)):  # um salto isolado conta no máximo 4 desvios
        ew[i] = LAMBDA * ew[i - 1] + (1 - LAMBDA) * min(x2[i], 16 * ew[i - 1])
    c, k = np.r_[0, np.cumsum(x2)], np.arange(1, len(x2) + 1)
    n = np.minimum(k, JANELA_LONGA)
    return np.sqrt(np.maximum(PESO_RECENTE * ew + (1 - PESO_RECENTE) * (c[k] - c[k - n]) / n, 1e-14))


def somas(x, dias, rng):
    """Amostras da soma dos próximos `dias` movimentos (aceita frações de dia)."""
    if dias <= 0:
        return np.zeros(AMOSTRAS)
    s = volatilidade(x)
    z = (x[1:] / s[:-1])[-MEMORIA:]
    k = math.ceil(dias)
    e = rng.choice(z - z.mean(), size=(AMOSTRAS, k))
    e[:, -1] *= math.sqrt(dias - (k - 1))
    return e.sum(1) * s[-1]


def maximos(alto, fecho, salto, dias, rng):
    """Máximo futuro, com mais peso aos dias em que o nível era parecido com o de hoje."""
    lf, n = np.log(fecho), len(fecho) - salto - dias
    r = np.log(np.lib.stride_tricks.sliding_window_view(alto[salto + 1:], dias).max(1)[:n]) - lf[:n]
    p = np.exp(-0.5 * ((lf[:n] - lf[-1]) / PROXIMIDADE_VIX) ** 2) + 1e-4
    return fecho[-1] * np.exp(rng.choice(r, AMOSTRAS, p=p / p.sum()) + rng.normal(0, 0.015, AMOSTRAS))


def _resto_de_hoje(agora):
    """Parte da sessão de hoje ainda por correr (fecho perto das 21h UTC)."""
    return min(max((21 - agora.hour - agora.minute / 60) / 22, 0), 1)


def simular(p, dados, agora, rng):
    """Amostras do resultado e uma nota sobre o que já se sabe."""
    ini, fim, vespera = p["inicio"], p["fim"], p["inicio"] - timedelta(days=1)
    s = [dados[n] for n in p["series"]]
    if p["forma"] == "difference of returns":
        a, b = ({d: c for d, _, c in x if c > 0} for x in s)
        dias = sorted(set(a) & set(b))
        A, B = np.array([a[d] for d in dias]), np.array([b[d] for d in dias])
        visto, n = 0.0, dias_uteis(max(dias[-1], vespera), fim)
        if dias[-1] >= ini:
            i0 = max(i for i, d in enumerate(dias) if d < ini)
            if dias_uteis(dias[i0], vespera):
                raise ValueError("falta o fecho da véspera do período")
            visto = 100 * (A[-1] / A[i0] - B[-1] / B[i0])
            n += _resto_de_hoje(agora) if dias[-1] == agora.date() else 0
        v = visto + 100 * somas(A[1:] / A[:-1] - B[1:] / B[:-1], n, rng)
        return v, f"{visto:+.2f} pp so far in the window, {n:.1f} trading days left"
    dias = [d for d, _, _ in s[0]]
    alto, fecho = (np.array([linha[k] for linha in s[0]]) for k in (1, 2))
    if p["forma"] == "ending value":
        n = dias_uteis(dias[-1], fim) + (_resto_de_hoje(agora) if dias[-1] == agora.date() else 0)
        v = fecho[-1] * np.exp(somas(np.diff(np.log(fecho)), n, rng))
        return v, f"last value {fecho[-1]:g} on {dias[-1]}, {n:.1f} trading days left"
    visto = max((h for d, h in zip(dias, alto) if d >= ini), default=0.0)
    n = dias_uteis(max(dias[-1], vespera), fim)
    v = maximos(alto, fecho, dias_uteis(dias[-1], vespera), n, rng) if n else np.full(AMOSTRAS, visto)
    return np.maximum(v, visto), f"last value {fecho[-1]:g} on {dias[-1]}, window high so far {visto or 'none'}, {n} days left"


def curva(amostras, esc):
    """CDF suavizada das amostras nos pontos da grelha da pergunta."""
    v = np.sort(np.asarray(amostras, float))
    a, b = np.percentile(v, [16, 84])
    larg = max((b - a) / 2 * 0.12, abs(esc.max - esc.min) / esc.resultados * 0.5)
    nos = v[((np.arange(2000) + 0.5) * len(v) / 2000).astype(int)]
    z = (esc.valor(np.linspace(0, 1, esc.n))[:, None] - nos[None, :]) / larg
    return (0.5 * (1 + np.tanh(0.85 * z))).mean(1)


def prever_mercado(q, esc, agora=None):
    """(curva, texto em inglês), ou None se a pergunta não for desta família."""
    p = ler(q)
    if not p:
        return None
    agora = agora or datetime.now(timezone.utc)
    dados = {n: buscar(n) for n in p["series"]}
    for n, d in dados.items():
        if len(d) < 400 or (agora.date() - d[-1][0]).days > 7:
            raise ValueError(f"dados insuficientes ou antigos: {n}")
    v, nota = simular(p, dados, agora, np.random.default_rng(q["id"]))
    pc = ", ".join(f"{x:.4g}" for x in np.percentile(v, [5, 25, 50, 75, 95]))
    return curva(v, esc), (f"Statistical model of the {p['forma']} of {' vs '.join(p['series'])}, "
                           f"{p['inicio']} to {p['fim']}: {nota}. Percentiles 5/25/50/75/95: {pc}. "
                           "Past daily moves rescaled to current volatility, with no view on direction.")
