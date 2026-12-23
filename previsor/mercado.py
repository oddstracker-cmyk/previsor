"""Perguntas sobre preços e taxas: previsão estatística, sem modelo de linguagem.

Formas: valor numa data, máximo, mínimo ou média num período, variação percentual e
diferença de retornos entre dois ativos; também "acima/abaixo de X". No Market Pulse
a pergunta lê-se por regras fixas; nas outras, a leitura vem da triagem (triagem.py)
e é validada aqui contra os dados. A incerteza vem dos movimentos diários passados,
ajustados à volatilidade atual; não há opinião sobre a direção.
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


def dias_uteis(a, b, todos=False):
    """Dias de negociação em ]a, b]; `todos` para ativos que negoceiam ao fim de semana."""
    return len(datas(a, b, todos))


def datas(a, b, todos=False):
    ds = (a + timedelta(days=i) for i in range(1, (b - a).days + 1))
    return [d for d in ds if todos or (d.weekday() < 5 and d not in FERIADOS)]


def variancias(x):
    """(recente, longa) conhecidas no fim de cada dia; só usam o passado."""
    x2 = np.asarray(x, float) ** 2
    ew = np.empty(len(x2))
    ew[0] = x2[:20].mean()
    for i in range(1, len(x2)):  # um salto isolado conta no máximo 4 desvios
        ew[i] = LAMBDA * ew[i - 1] + (1 - LAMBDA) * min(x2[i], 16 * ew[i - 1])
    c, k = np.r_[0, np.cumsum(x2)], np.arange(1, len(x2) + 1)
    n = np.minimum(k, JANELA_LONGA)
    return ew, (c[k] - c[k - n]) / n


def passos(x, dias, rng, primeiro=1.0, extra=None):
    """Matriz (amostras, dias) de movimentos futuros; `primeiro` é a parte de hoje por correr.

    `extra` são valores do mesmo dia histórico (p. ex. máximo/fecho), sorteados em conjunto.
    """
    ew, lg = variancias(x)
    s = np.sqrt(np.maximum(PESO_RECENTE * ew + (1 - PESO_RECENTE) * lg, 1e-14))
    z = (x[1:] / s[:-1])[-MEMORIA:]
    i = rng.integers(0, len(z), (AMOSTRAS, dias))
    dp = np.full(dias, s[-1])
    dp[:1] *= math.sqrt(primeiro)
    m = (z - z.mean())[i] * dp
    return m if extra is None else (m, extra[1:][-MEMORIA:][i])


def analogos(valores, fecho, salto, dias, rng, f=np.max):
    """Para o VIX, que volta ao normal: o que se seguiu aos dias em que o nível era parecido.

    f resume os `valores` da janela que começa `salto` dias depois e dura `dias`.
    """
    lf, n = np.log(fecho), len(fecho) - salto - dias
    r = np.log(f(np.lib.stride_tricks.sliding_window_view(valores[salto + 1:], dias), axis=1)[:n]) - lf[:n]
    p = np.exp(-0.5 * ((lf[:n] - lf[-1]) / PROXIMIDADE_VIX) ** 2) + 1e-4
    return fecho[-1] * np.exp(rng.choice(r, AMOSTRAS, p=p / p.sum()) + rng.normal(0, 0.015, AMOSTRAS))


def _resto_de_hoje(agora):
    """Parte da sessão de hoje ainda por correr (fecho perto das 21h UTC)."""
    return min(max((21 - agora.hour - agora.minute / 60) / 22, 0), 1)


def _futuro(ultimo, fim, agora, todos):
    """(datas por simular, fração do primeiro dia). Hoje conta se a sessão ainda corre."""
    ds = datas(ultimo, fim, todos)
    resto = _resto_de_hoje(agora) if ultimo == agora.date() and ultimo <= fim else 0
    return ([ultimo] + ds, resto) if resto > 0 else (ds, 1.0)


def _diferenca(p, dados, agora, rng):
    ini, fim, vespera = p["inicio"], p["fim"], p["inicio"] - timedelta(days=1)
    a, b = ({d: c for d, _, c in dados[n] if c > 0} for n in p["series"])
    dias = sorted(set(a) & set(b))
    A, B = np.array([a[d] for d in dias]), np.array([b[d] for d in dias])
    visto = 0.0
    if dias[-1] >= ini:
        i0 = max(i for i, d in enumerate(dias) if d < ini)
        if dias_uteis(dias[i0], vespera):
            raise ValueError("falta o fecho da véspera do período")
        visto = 100 * (A[-1] / A[i0] - B[-1] / B[i0])
    ds, resto = _futuro(dias[-1], fim, agora, False)
    ds = [d for d in ds if d >= ini]
    v = np.full(AMOSTRAS, visto)
    if ds:
        v = v + 100 * passos(A[1:] / A[:-1] - B[1:] / B[:-1], len(ds), rng, resto).sum(1)
    return v, f"{visto:+.2f} pp so far in the window, {len(ds)} trading days left"


def simular(p, dados, agora, rng):
    """Amostras do resultado e uma nota sobre o que já se sabe."""
    if p["forma"] == "difference of returns":
        return _diferenca(p, dados, agora, rng)
    ini, fim, forma = p["inicio"], p["fim"], p["forma"]
    s = dados[p["series"][0]]
    dias = [d for d, _, _ in s]
    alto, fecho = (np.array([linha[k] for linha in s]) for k in (1, 2))
    todos = any(d.weekday() >= 5 for d in dias[-30:])
    ds, resto = _futuro(dias[-1], fim, agora, todos)
    dentro = np.array([d >= ini for d in dias])
    nota = f"last value {fecho[-1]:g} on {dias[-1]}, {len(ds)} trading days left"
    if forma == "maximum" and p["series"] == ["^VIX"]:
        visto, n = alto[dentro].max() if dentro.any() else 0.0, len([d for d in ds if d >= ini and d > dias[-1]])
        v = analogos(alto, fecho, len([d for d in ds if dias[-1] < d < ini]), n, rng) if n else np.full(AMOSTRAS, visto)
        return np.maximum(v, visto), nota + (f", window high so far {visto:g}" if visto else "")
    if forma == "ending value" and p["series"] == ["^VIX"]:
        n = len([d for d in ds if d > dias[-1]])
        return analogos(fecho, fecho, n - 1, 1, rng) if n else np.full(AMOSTRAS, fecho[-1]), nota
    if fecho.min() <= 0:
        raise ValueError("série com valores negativos")
    razao = np.log(np.maximum(alto, fecho) / fecho)[1:]
    if ds:
        m, h = passos(np.diff(np.log(fecho)), len(ds), rng, resto, razao)
        niveis = fecho[-1] * np.exp(np.cumsum(m, 1))
        altos = niveis * np.exp(h) if p.get("intradia") else niveis
        k = np.array([d >= ini for d in ds])
    else:
        niveis = altos = np.full((AMOSTRAS, 1), fecho[-1])
        k = np.array([False])
    # Hoje, se a sessão ainda corre, o valor em curso não é fecho: só conta para máximos e mínimos.
    fechado = dentro & np.array([not (ds and d == ds[0]) for d in dias])
    if forma == "ending value":
        return niveis[:, -1], nota
    if forma == "percent change":
        antes = [i for i, d in enumerate(dias) if d < ini]
        if dias[-1] >= ini - timedelta(days=1) or dias_uteis(dias[-1], ini - timedelta(days=1), todos) == 0:
            base = fecho[antes[-1]]
        else:  # o período ainda não começou: a base também é incerta
            base = niveis[:, max((~k).sum() - 1, 0)]
        return 100 * (niveis[:, -1] / base - 1), nota
    if forma == "average":
        soma, n = fecho[fechado].sum(), fechado.sum()
        if not n + k.sum():
            raise ValueError("período sem dias")
        return (soma + niveis[:, k].sum(1)) / (n + k.sum()), nota + f", {n} days of the window already known"
    if forma in ("maximum", "minimum"):
        maior = forma == "maximum"
        # Sem mínimos intradiários nos dados, o mínimo intradiário usa a amplitude do máximo.
        fut = altos if maior or not p.get("intradia") else niveis * np.exp(-h) if ds else niveis
        f = np.max if maior else np.min
        v = f(fut[:, k], 1) if k.any() else np.full(AMOSTRAS, -np.inf if maior else np.inf)
        if dentro.any():
            visto = f((alto if maior and p.get("intradia") else fecho)[dentro])
            v = (np.maximum if maior else np.minimum)(v, visto)
            nota += f", window {forma} so far {visto:g}"
        if not np.isfinite(v).all():
            raise ValueError("período sem dias")
        return v, nota
    raise ValueError(f"forma desconhecida: {forma}")


def curva(amostras, esc):
    """CDF suavizada das amostras nos pontos da grelha da pergunta."""
    v = np.sort(np.asarray(amostras, float))
    a, b = np.percentile(v, [16, 84])
    larg = max((b - a) / 2 * 0.12, abs(esc.max - esc.min) / esc.resultados * 0.5)
    nos = v[((np.arange(2000) + 0.5) * len(v) / 2000).astype(int)]
    z = (esc.valor(np.linspace(0, 1, esc.n))[:, None] - nos[None, :]) / larg
    return (0.5 * (1 + np.tanh(0.85 * z))).mean(1)


FORMAS = ("ending value", "maximum", "minimum", "average", "percent change", "difference of returns")


def validar(p, q, agora):
    """Aceita a leitura da triagem só se for coerente; senão levanta ValueError."""
    ini, fim = (date.fromisoformat(p[k]) for k in ("start", "end"))
    series = [x.strip() for x in p["series"] if x.strip()]
    if p["form"] not in FORMAS or len(series) != (2 if p["form"] == "difference of returns" else 1):
        raise ValueError("leitura incompleta")
    if p["form"] == "ending value":
        ini = fim
    if ini > fim or not 0 <= (fim - agora.date()).days <= 200 or (fim - ini).days > 200:
        raise ValueError("datas fora do alcance")
    if q["type"] == "binary" and p["side"] not in ("above", "below"):
        raise ValueError("falta o lado")
    return {"forma": p["form"], "series": series, "inicio": ini, "fim": fim, "intradia": bool(p["intraday"]),
            "limiar": float(p["threshold"]), "lado": p["side"]}


def prever_mercado(q, esc, agora=None, leitura=None):
    """(curva ou probabilidade, texto em inglês), ou None se não for uma pergunta de preços."""
    agora = agora or datetime.now(timezone.utc)
    p = ler(q) or (validar(leitura, q, agora) if leitura and leitura.get("applies") else None)
    if not p or q["type"] not in ("binary", "numeric", "discrete"):
        return None
    dados = {n: buscar(n) for n in p["series"]}
    for n, d in dados.items():
        espaco = np.median([(b[0] - a[0]).days for a, b in zip(d[-60:], d[-59:])]) if len(d) >= 400 else 99
        if espaco > 3 or (agora.date() - d[-1][0]).days > 7:
            raise ValueError(f"dados insuficientes, antigos ou não diários: {n}")
    v, nota = simular(p, dados, agora, np.random.default_rng(q["id"]))
    pc = ", ".join(f"{x:.4g}" for x in np.percentile(v, [5, 25, 50, 75, 95]))
    texto = (f"Statistical model of the {p['forma']} of {' vs '.join(p['series'])}, "
             f"{p['inicio']} to {p['fim']}: {nota}. Percentiles 5/25/50/75/95: {pc}. ")
    if esc is None:
        if not 0.02 < np.mean(v > p["limiar"]) < 0.98 and abs(np.log(abs(np.median(v) / p["limiar"]))) > 1:
            raise ValueError("limiar noutra escala")
        prob = float(np.mean(v >= p["limiar"]) if p["lado"] == "above" else np.mean(v <= p["limiar"]))
        prob = min(max(prob, 0.01), 0.99)
        return prob, texto + (f"Implied probability of {p['lado']} {p['limiar']:g}: {prob:.3f}. "
                              "No view on direction.")
    folga = abs(esc.max - esc.min)
    if not esc.min - folga < np.median(v) < esc.max + folga:
        raise ValueError("valores noutra escala")
    return curva(v, esc), texto + ("Past daily moves rescaled to current volatility, with no view on direction.")
