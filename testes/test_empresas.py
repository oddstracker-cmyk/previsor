from datetime import date, datetime, timedelta, timezone

import pytest
import requests

from previsor import empresas, triagem
from previsor.__main__ import correr

from test_bot import CFG, sem_rede, site  # noqa: F401

AGORA = datetime(2026, 12, 23, tzinfo=timezone.utc)
FINS = [(3, 31), (6, 30), (9, 30), (12, 31)]


def valor(ano, t):
    return (100 + 10 * t) * 1.1 ** (ano - 2022) * 1e6


def facto(ini, fim, v, dias=20):
    return {"start": str(ini), "end": str(fim), "val": v, "filed": str(fim + timedelta(days=dias))}


def factos():
    """Como na SEC: três trimestres, seis e nove meses acumulados, e o ano; nunca o quarto trimestre."""
    fs = []
    for ano in range(2022, 2027):
        ini = date(ano, 1, 1)
        for t, (m, d) in enumerate(FINS):
            fim, soma = date(ano, m, d), sum(valor(ano, k) for k in range(t + 1))
            if t == 3:
                if ano < 2026:
                    fs.append(facto(ini, fim, soma, 45))
                continue
            fs.append(facto(date(ano, 3 * t + 1, 1), fim, valor(ano, t)))
            if t:
                fs.append(facto(ini, fim, soma))
    return fs


@pytest.fixture
def sec(monkeypatch):
    pedidos = []

    def get(url):
        pedidos.append(url)
        if "company_tickers" in url:
            return {"0": {"cik_str": 1065280, "ticker": "NFLX", "title": "N"}, "1": {"cik_str": 7, "ticker": "BRK-B", "title": "B"}}
        if url.endswith("/Revenues.json"):
            return {"units": {"USD": factos()}}
        return None

    monkeypatch.setenv("SEC_EMAIL", "contacto@exemplo.pt")
    monkeypatch.setattr(empresas, "_get", get)
    monkeypatch.setattr(empresas, "_codigos", {})
    return pedidos


def test_trimestres_e_crescimento(sec):
    c = empresas.contas("nflx", "revenue", AGORA)
    assert len(c) == 19 and c[-1][0] == date(2026, 9, 30)
    assert all(abs(x[4] - 10) < 1e-6 for x in c[4:]) and c[0][4] is None
    quarto = next(x for x in c if x[0] == date(2025, 12, 31))
    assert quarto[3] and abs(quarto[1] - valor(2025, 3)) < 1
    assert any("CIK0001065280/us-gaap/Revenues.json" in u for u in sec)
    t = empresas.texto("NFLX", "revenue", c)
    assert "2026-09-30 | 175.69 | +10.0% | 2026-10-20" in t and t.count("full year minus nine months") == 3


def test_so_conta_o_que_ja_era_publico(sec):
    c = empresas.contas("NFLX", "revenue", datetime(2026, 7, 10, tzinfo=timezone.utc))
    assert c[-1][0] == date(2026, 3, 31)


def test_fica_a_versao_corrigida():
    a = facto(date(2026, 1, 1), date(2026, 3, 31), 5.0)
    b = {**a, "val": 6.0, "filed": "2026-08-01"}
    assert empresas.trimestres([b, a], date(2026, 12, 1))[date(2026, 3, 31)][0] == 6.0
    assert empresas.trimestres([b, a], date(2026, 5, 1))[date(2026, 3, 31)][0] == 5.0


def test_resultado_por_acao_nao_se_subtrai():
    assert not any(v[2] for v in empresas.trimestres(factos(), date(2026, 12, 1), derivar=False).values())


def test_dados_parados_desconhecidos_ou_sem_contacto(sec, monkeypatch):
    assert empresas.contas("NFLX", "revenue", AGORA + timedelta(days=200)) == []
    assert empresas.contas("XXXX", "revenue", AGORA) == []
    assert empresas.codigo("brk.b") == 7
    for leitura in (None, {}, {"company": "", "metric": "revenue"}, {"company": "NFLX", "metric": "none"}):
        assert empresas.procurar(leitura, AGORA) == ""
    n = len(sec)
    monkeypatch.delenv("SEC_EMAIL")
    assert empresas.procurar({"company": "NFLX", "metric": "revenue"}, AGORA) == "" and len(sec) == n


@pytest.mark.parametrize("avaria", [False, True])
def test_entra_na_previsao_e_uma_avaria_nao_a_impede(site, sec, monkeypatch, capsys, avaria):  # noqa: F811
    if avaria:
        def cai(url):
            raise requests.HTTPError("403 contacto@exemplo.pt")
        monkeypatch.setattr(empresas, "_get", cai)
    monkeypatch.setattr(triagem, "triar", lambda *a: {"applies": False, "searches": [], "company": "NFLX", "metric": "revenue"})
    assert correr(site["m"], CFG, [{"id": "x", "modo": "completo"}]) == {"feita": 4}
    s = capsys.readouterr().out
    assert ("com contas da SEC" in s) != avaria and "contacto@" not in s
