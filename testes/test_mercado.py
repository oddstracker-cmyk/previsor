from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from previsor import mercado as M, prever as P
from previsor.distribuicao import Escala
from test_bot import CFG, pergunta, site, verificar  # noqa: F401

AGORA = datetime(2027, 1, 11, 13, tzinfo=timezone.utc)
YF = "[x](https://finance.yahoo.com/quote/{}/history/) "


def serie(dp, n=1500, nivel=100.0, semente=0, ultimo=date(2027, 1, 8)):
    c = nivel * np.exp(np.cumsum(np.random.default_rng(semente).normal(0, dp, n)))
    dias, d = [], ultimo
    while len(dias) < n:
        if d.weekday() < 5:
            dias.append(d)
        d -= timedelta(days=1)
    return [(d, float(v * 1.01), float(v)) for d, v in zip(reversed(dias), c)]


def q(titulo, criterio, rotulo="Jan 11 - Jan 22", mn=-15, mx=15, fim="2027-01-23T00:00:00Z"):
    return pergunta(7, "numeric", label=rotulo, resolution_criteria=criterio,
                    scaling={"range_min": mn, "range_max": mx, "zero_point": None, "inbound_outcome_count": 200},
                    open_lower_bound=True, open_upper_bound=True) | {"title": titulo, "scheduled_resolve_time": fim}


DIF = q("How much will Nasdaq-100 Futures total price returns exceed S&P 500 Futures?",
        YF.format("NQ%3DF") + YF.format("ES%3DF"))


@pytest.mark.parametrize("rotulo,fim,esperado", [
    ("Dec 21 - Jan 1 (wider range)", "2027-01-01T12:00:00Z", (date(2026, 12, 21), date(2027, 1, 1))),
    ("Nov 9-20 (wider range)", "2026-11-21T00:00:00Z", (date(2026, 11, 9), date(2026, 11, 20))),
    ("March 22, 2027 – April 2, 2027", "2027-04-03T00:00:00Z", (date(2027, 3, 22), date(2027, 4, 2))),
    ("Apple", "2027-02-01T00:00:00Z", None)])
def test_periodo(rotulo, fim, esperado):
    assert M.periodo({"label": rotulo, "title": "", "scheduled_resolve_time": fim}) == esperado


def test_reconhece_as_tres_formas():
    assert M.ler(DIF)["series"] == ["NQ=F", "ES=F"]
    f = "https://fred.stlouisfed.org/series/BAMLH0A0HYM2)"
    assert M.ler(q("What will be the ending value of the OAS?", f))["series"] == ["FRED:BAMLH0A0HYM2"]
    assert M.ler(q("What will be the maximum intraday value of the VIX?", ""))["series"] == ["^VIX"]
    assert M.ler(q("What will revenues be?", "", "Apple")) is None
    assert M.ler(q("How much will X's sales be?", YF.format("AAPL"))) is None


def test_diferenca_tem_a_largura_certa(monkeypatch):
    d = {"NQ=F": serie(0.012, semente=1), "ES=F": serie(0.009, semente=2)}
    monkeypatch.setattr(M, "buscar", d.get)
    e = Escala(DIF)
    c, nota = M.prever_mercado(DIF, e, AGORA)
    verificar(P.normalizar(c, e), e)
    x = np.linspace(-15, 15, 201)
    dp = (np.interp(.84, c, x) - np.interp(.16, c, x)) / 2
    assert dp == pytest.approx(100 * np.hypot(.012, .009) * np.sqrt(9), rel=0.25)  # 18/01 é feriado
    assert abs(np.interp(.5, c, x)) < 0.7 and "NQ=F vs ES=F" in nota


def test_o_que_ja_aconteceu_no_periodo_conta():
    a, b = serie(0.01, semente=1, ultimo=date(2027, 1, 21)), serie(0.01, semente=2, ultimo=date(2027, 1, 21))
    p = M.ler(DIF)
    v, _ = M.simular(p, {"NQ=F": a, "ES=F": b}, datetime(2027, 1, 21, 23, tzinfo=timezone.utc), np.random.default_rng(0))
    A, B = {d: c for d, _, c in a}, {d: c for d, _, c in b}
    ini, ult = date(2027, 1, 8), date(2027, 1, 21)
    assert np.median(v) == pytest.approx(100 * (A[ult] / A[ini] - B[ult] / B[ini]), abs=0.2)
    assert v.std() < 2


def test_maximo_nunca_fica_abaixo_do_ja_visto():
    s = serie(0.05, nivel=20, ultimo=date(2027, 1, 15))
    p = M.ler(q("What will be the maximum intraday value of the VIX?", ""))
    v, _ = M.simular(p, {"^VIX": s}, datetime(2027, 1, 17, tzinfo=timezone.utc), np.random.default_rng(0))
    assert v.min() >= max(h for d, h, _ in s if d >= date(2027, 1, 11))


def test_dados_antigos_sao_recusados(monkeypatch):
    monkeypatch.setattr(M, "buscar", lambda n: serie(0.01, ultimo=date(2026, 12, 1)))
    with pytest.raises(ValueError):
        M.prever_mercado(DIF, Escala(DIF), AGORA)


@pytest.mark.parametrize("claude,esperado", [("", True), ("lixo", True)])
def test_preve_mesmo_sem_modelos_de_linguagem(site, monkeypatch, claude, esperado):  # noqa: F811
    monkeypatch.setenv("FALSO_CLAUDE", claude)
    monkeypatch.setattr(M, "buscar", lambda n: serie(0.01, semente=len(n)))
    envio, texto, etapas = P.prever(DIF, CFG, "mercado", AGORA)
    verificar(envio["cdf"], Escala(DIF))
    assert "motor de mercado" in etapas and "Reference model" in texto


def test_motor_avariado_nao_impede_a_previsao(site, monkeypatch, capsys):  # noqa: F811
    def cai(n):
        raise ValueError("sem rede")
    monkeypatch.setattr(M, "buscar", cai)
    envio, _, etapas = P.prever(DIF, CFG, "mercado", AGORA)
    assert "motor" not in etapas and envio["cdf"] and "motor de mercado falhou" in capsys.readouterr().out


def test_yahoo_completa_o_ultimo_dia_com_o_preco_do_cabecalho(monkeypatch):
    def ts(d):
        return int(datetime(2027, 1, d, 15, tzinfo=timezone.utc).timestamp())

    class R:
        def raise_for_status(self): pass

        def json(self):
            return {"chart": {"result": [{
                "meta": {"gmtoffset": -18000, "regularMarketTime": ts(8), "regularMarketPrice": 12.5,
                         "regularMarketDayHigh": 13},
                "timestamp": [ts(6), ts(7), ts(8)],
                "indicators": {"quote": [{"high": [11, 12, None], "close": [10, 11, None]}]}}]}}
    monkeypatch.setattr(M.requests, "get", lambda *a, **k: R())
    assert M.yahoo("X") == [(date(2027, 1, 6), 11.0, 10.0), (date(2027, 1, 7), 12.0, 11.0),
                            (date(2027, 1, 8), 13.0, 12.5)]


def test_sem_o_fecho_da_vespera_nao_ha_conta():
    a, b = (serie(0.01, semente=i, ultimo=date(2027, 1, 13)) for i in (1, 2))
    a = [x for x in a if x[0] != date(2027, 1, 8)]
    with pytest.raises(ValueError):
        M.simular(M.ler(DIF), {"NQ=F": a, "ES=F": b}, AGORA, np.random.default_rng(0))
