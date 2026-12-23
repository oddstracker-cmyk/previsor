from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from previsor import bolsas as B, mercado as M, prever as P
from previsor.distribuicao import Escala
from test_bot import CFG, pergunta, sem_rede, site, verificar  # noqa: F401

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


def leitura(**k):
    return {"applies": True, "form": "ending value", "series": ["^GSPC"], "start": "2027-01-22", "end": "2027-01-22",
            "intraday": False, "side": "none", "threshold": 0, "searches": ["S&P 500"], **k}


BIN = pergunta(8, "binary") | {"title": "Will it close above X?"}


@pytest.mark.parametrize("forma", ["ending value", "maximum", "minimum", "average", "percent change"])
@pytest.mark.parametrize("ultimo", [date(2027, 1, 8), date(2027, 1, 14)])
def test_formas_gerais(monkeypatch, forma, ultimo):
    s = serie(0.01, ultimo=ultimo)
    monkeypatch.setattr(M, "buscar", lambda n: s)
    agora = datetime(ultimo.year, ultimo.month, ultimo.day, 23, tzinfo=timezone.utc)
    p = M.validar(leitura(form=forma, start="2027-01-11", intraday=True), DIF, agora)
    v, _ = M.simular(p, {"^GSPC": s}, agora, np.random.default_rng(0))
    f = s[-1][2]
    centro = {"percent change": 0 if ultimo.day == 8 else 100 * (f / [c for d, _, c in s if d.day == 8 and
              d.year == 2027][0] - 1)}.get(forma, f)
    assert np.isfinite(v).all() and v.std() > 0
    folga = 1 if forma == "percent change" else f * 0.05
    assert abs(np.median(v) - centro) < folga
    if forma == "maximum":
        assert np.median(v) > f
    if forma == "minimum":
        assert np.median(v) < f


def test_limiares(monkeypatch):
    s = serie(0.01)
    monkeypatch.setattr(M, "buscar", lambda n: s)
    f = s[-1][2]
    def p(**k):
        return M.prever_mercado(BIN, None, AGORA, leitura(**k))[0]
    assert p(side="above", threshold=f) == pytest.approx(0.5, abs=0.06)
    assert p(side="above", threshold=f * 1.03) + p(side="below", threshold=f * 1.03) == pytest.approx(1, abs=0.02)
    assert p(form="maximum", start="2027-01-11", side="above", threshold=f * 1.03) > p(side="above", threshold=f * 1.03)
    with pytest.raises(ValueError):
        p(side="above", threshold=f * 1000)
    with pytest.raises(ValueError):
        p(side="none")


def test_o_caminho_binario_junta_o_motor(site, monkeypatch):  # noqa: F811
    s = serie(0.01)
    monkeypatch.setattr(M, "buscar", lambda n: s)
    monkeypatch.setattr(P.triagem, "triar", lambda *a: leitura(side="above", threshold=s[-1][2]))
    envio, texto, etapas = P.prever(BIN, CFG, "completo", AGORA)
    assert 0.25 < envio["binaria"] < 0.45 and "motor" in etapas  # 20% do Claude e 50% do motor


def test_leitura_disparatada_e_ignorada(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(M, "buscar", lambda n: serie(0.01, nivel=5e6))
    monkeypatch.setattr(P.triagem, "triar", lambda *a: leitura())
    q2 = q("What will the level be on January 22, 2027?", "", "Level")
    assert "motor" not in P.prever(q2, CFG, "completo", AGORA)[2]


def test_limite_total_so_usa_o_motor_se_faltar_pouco(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(M, "buscar", lambda n: serie(0.01, semente=len(n)))
    monkeypatch.setenv("FALSO_CLAUDE", "limite")
    longe = DIF | {"scheduled_close_time": (AGORA + timedelta(hours=5)).isoformat()}
    with pytest.raises(P.LimiteAtingido):
        P.prever(longe, CFG, "mercado", AGORA)
    perto = DIF | {"scheduled_close_time": (AGORA + timedelta(minutes=40)).isoformat()}
    assert P.prever(perto, CFG, "mercado", AGORA)[0]["cdf"]


def test_mercados_de_previsao(monkeypatch):
    B._kalshi["quando"] = None
    def get(url, **k):
        if "polymarket" in url:
            return {"events": [{"title": "Fed", "markets": [
                {"question": "Fed rate cut in January?", "outcomes": '["Yes", "No"]', "outcomePrices": '["0.12", "0.88"]',
                 "volume": "90000", "endDate": "2027-01-28T00:00:00Z", "description": "Rules", "active": True, "closed": False},
                {"question": "Fed rate cut in 2020?", "outcomes": '["Yes", "No"]', "outcomePrices": '["0", "1"]', "closed": True}]}]}
        if "kalshi" in url:
            return {"cursor": "", "events": [{"title": "Fed decision in January", "markets": [
                {"status": "active", "yes_sub_title": "Cut 25bps rate", "yes_bid_dollars": "0.1000", "yes_ask_dollars": "0.1200",
                 "volume_fp": "5000.00", "close_time": "2027-01-27T19:00:00Z", "rules_primary": "If..."},
                {"status": "active", "yes_sub_title": "Hike rate", "yes_bid_dollars": "0.0000", "yes_ask_dollars": "0.9900"}]}]}
        raise B.requests.ConnectionError("fora")
    monkeypatch.setattr(B, "_get", get)
    monkeypatch.setattr(B, "FONTES", {"Polymarket": B.polymarket, "Kalshi": B.kalshi, "Manifold": B.manifold})
    c = B.procurar("Will the Fed cut its rate in January 2027?", ["Fed rate cut", "Fed decision January"])
    assert [round(x["preco"], 2) for x in sorted(c, key=lambda x: x["preco"])] == [0.11, 0.12]
    assert "12.0%" in B.texto(c) and "2020" not in B.texto(c) and B.texto([]) == ""
    B._kalshi["quando"] = None


def test_kalshi_abranda_quando_ha_pedidos_a_mais(monkeypatch):
    B._kalshi["quando"] = None
    chamadas = []

    def get(url, **k):
        chamadas.append(k.get("cursor"))
        if len(chamadas) == 2:
            r = B.requests.Response()
            r.status_code = 429
            raise B.requests.HTTPError(response=r)
        i = len(chamadas)
        return {"cursor": "p2" if i == 1 else "", "events": [{"title": f"Fed rate event {i}", "markets": [
            {"status": "active", "yes_sub_title": f"cut {n}", "yes_bid_dollars": "0.10", "yes_ask_dollars": "0.12"}
            for n in range(9)]}]}
    monkeypatch.setattr(B, "_get", get)
    monkeypatch.setattr(B, "PAUSA", 0)
    monkeypatch.setattr(B, "FONTES", {"Kalshi": B.kalshi})
    assert len(B.kalshi("Fed rate cut")) == 18 and chamadas == [None, "p2", "p2"]
    assert len(B.procurar("Fed rate cut event", ["Fed rate cut"])) == 10  # cinco por evento
    B._kalshi["quando"] = None
