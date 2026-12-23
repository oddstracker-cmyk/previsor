"""Contas trimestrais das empresas cotadas nos EUA, lidas na API pública da SEC. Só leitura.

A SEC pede um contacto em cada pedido: vem do segredo SEC_EMAIL. Sem ele, esta fonte
fica desligada e o resto do bot corre na mesma.
"""
import os
import statistics
import threading
import time
from datetime import date, timedelta

import requests

# As empresas mudam de rubrica com os anos: lêem-se todas e fica a mais recente em cada trimestre.
RUBRICAS = {
    "revenue": ("USD", ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
                        "RevenueFromContractWithCustomerIncludingAssessedTax", "RevenuesNetOfInterestExpense")),
    "net income": ("USD", ("NetIncomeLoss",)),
    "operating income": ("USD", ("OperatingIncomeLoss",)),
    "diluted EPS": ("USD/shares", ("EarningsPerShareDiluted",)),
}
PAUSA = 0.15  # a SEC aceita dez pedidos por segundo
_codigos = {}
_tranca = threading.Lock()


def ligada():
    return bool(os.environ.get("SEC_EMAIL"))


def _get(url):
    with _tranca:
        time.sleep(PAUSA)
        r = requests.get(url, timeout=30, headers={"User-Agent": f"previsor {os.environ['SEC_EMAIL']}"})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def codigo(simbolo):
    """Número da empresa na SEC a partir do símbolo na bolsa, ou None."""
    if not _codigos:
        d = _get("https://www.sec.gov/files/company_tickers.json") or {}
        _codigos.update({x["ticker"].upper(): int(x["cik_str"]) for x in d.values()})
    return _codigos.get(simbolo.upper().replace(".", "-"))


def trimestres(factos, ate, derivar=True):
    """{fim do trimestre: (valor, data de entrega, calculado?)}, só com o que já era público em `ate`."""
    ps = {}
    for f in factos:
        if not f.get("start") or f.get("val") is None:
            continue
        ini, fim, dado = (date.fromisoformat(f[k]) for k in ("start", "end", "filed"))
        if dado <= ate:
            ps.setdefault((ini, fim), []).append((dado, float(f["val"])))
    saida = {}
    for (ini, fim), v in ps.items():
        if 80 <= (fim - ini).days <= 100:
            dado, valor = max(v)  # a versão mais recente, já com correções
            if fim not in saida or dado > saida[fim][1]:
                saida[fim] = (valor, dado, False)
    if not derivar:
        return saida
    # O quarto trimestre não é publicado à parte: ano menos nove meses, na versão da altura.
    for (ini, fim), v in ps.items():
        if not 350 <= (fim - ini).days <= 380 or any(abs((fim - x).days) <= 7 for x in saida):
            continue
        dado, ano = min(v)
        nove = [max(x for x in w if x[0] <= dado) for (i, f), w in ps.items()
                if i == ini and 80 <= (fim - f).days <= 100 and min(w)[0] <= dado]
        if nove:
            saida[fim] = (ano - nove[0][1], dado, True)
    return saida


def _homologo(serie, fim):
    """Fim do mesmo trimestre do ano anterior."""
    return next((x for x in serie if 355 <= (fim - x).days <= 375), None)


def contas(simbolo, medida, agora):
    """[(fim, valor, entrega, calculado, crescimento homólogo em %)] do mais antigo para o mais recente."""
    cik = codigo(simbolo)
    if not cik or medida not in RUBRICAS:
        return []
    unidade, nomes = RUBRICAS[medida]
    hoje, serie = agora.date(), {}
    for nome in nomes:
        d = _get(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{nome}.json")
        # Um resultado por ação não se obtém por subtração.
        t = trimestres((d or {}).get("units", {}).get(unidade, []), hoje, unidade == "USD")
        for fim, v in t.items():
            if fim not in serie or v[1] > serie[fim][1]:
                serie[fim] = v
    if len(serie) < 6 or hoje - max(serie) > timedelta(days=200):
        return []  # estrangeiras sem contas trimestrais, ou dados parados
    linhas = []
    for fim in sorted(serie):
        a = _homologo(serie, fim)
        base = serie[a][0] if a else 0
        linhas.append((fim, *serie[fim], 100 * (serie[fim][0] / base - 1) if base > 0 else None))
    return linhas


def texto(simbolo, medida, linhas):
    if not linhas:
        return ""
    div, un = (1, "USD per share") if medida == "diluted EPS" else (1e6, "USD million")
    p = [f"COMPANY FILINGS: {simbolo.upper()}, quarterly {medida} in {un}, GAAP, from the SEC's official data.",
         "quarter end | value | change on the same quarter a year before | filed"]
    for fim, v, dado, calc, cresc in linhas[-12:]:
        p.append(f"{fim} | {v / div:,.2f}{' (full year minus nine months)' if calc else ''} | "
                 f"{'n/a' if cresc is None else f'{cresc:+.1f}%'} | {dado}")
    ritmo = [(b[4] - a[4]) for a, b in zip(linhas, linhas[1:])
             if a[4] is not None and b[4] is not None and (b[0] - a[0]).days <= 100][-12:]
    if len(ritmo) >= 6 and medida == "revenue":
        p.append(f"From one quarter to the next, that yearly growth rate moved by {statistics.median(map(abs, ritmo)):.1f} "
                 f"percentage points (median of the last {len(ritmo)}); the largest move was {max(map(abs, ritmo)):.1f}.")
    p.append("Limits: results announced after the last filing date are missing, so check for a newer press release. "
             "Company guidance and analyst consensus are usually better centres than the past trend. "
             "Adjusted (non-GAAP) figures and product lines are not included."
             + (" Older per-share values may predate a stock split." if medida == "diluted EPS" else ""))
    return "\n".join(p)


def procurar(leitura, agora):
    """Texto para juntar à pergunta; vazio se não se aplicar ou se a SEC falhar."""
    s, m = (leitura or {}).get("company"), (leitura or {}).get("metric")
    if not ligada() or not s or m not in RUBRICAS:
        return ""
    try:
        return texto(s, m, contas(s, m, agora))
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        print(f"::warning::contas da SEC: {type(e).__name__}", flush=True)  # sem pormenores: o registo é público
        return ""
