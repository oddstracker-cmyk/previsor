import pytest
import requests

from previsor import noticias, prever, triagem
from previsor.__main__ import correr
from previsor.claude import GASTO

from test_bot import CFG, sem_rede, site  # noqa: F401


class R:
    def __init__(self, d, st=200, t=None):
        self.d, self.status_code, self.text, self.ok = d, st, t if t is not None else "{", st < 400

    def json(self): return self.d

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError(str(self.status_code))


ART = {"articles": [{"title": "Fed  holds rates", "url": "https://a.com/1", "seendate": "20261222T101500Z"},
                    {"title": "Fed holds rates", "url": "https://b.com/2", "seendate": "20261222T111500Z"}]}
ASK = {"as_dicts": [{"eng_title": "Fed signals", "article_url": "https://c.com/3", "pub_date": "2026-12-21T09:00:00Z",
                     "summary": "Officials\nsaid."}]}
GDELT = noticias.gdelt


@pytest.fixture
def rede(monkeypatch):
    s = {"pedidos": [], "gdelt": [R(ART)], "ask": R(ASK)}

    def get(url, params, **k):
        s["pedidos"].append((url, params, k["headers"]))
        if "asknews" in url:
            return s["ask"]
        return s["gdelt"].pop(0) if len(s["gdelt"]) > 1 else s["gdelt"][0]
    monkeypatch.setattr(noticias.requests, "get", get)
    monkeypatch.setattr(noticias, "gdelt", GDELT)
    monkeypatch.setattr(noticias, "PAUSA_GDELT", 0)
    monkeypatch.setattr(noticias, "ESPERAS", (0, 0, 0))
    return s


def test_sem_chave_usa_o_gdelt(rede):
    nome, a = noticias.procurar("T", ['Fed "rate" cut'])
    assert nome == "GDELT" and len(a) == 1 and a[0]["dia"] == "2026-12-22"
    assert rede["pedidos"][0][1]["query"] == "Fed rate cut sourcelang:english"
    assert "https://a.com/1" in noticias.texto(nome, a)


def test_com_chave_usa_o_asknews_e_recua_se_falhar(rede, monkeypatch, capsys):
    monkeypatch.setenv("ASKNEWS_API_KEY", "segredo")
    nome, a = noticias.procurar("T", ["Fed rate cut"])
    assert nome == "AskNews" and len(a) == 1 and "Officials said." in noticias.texto(nome, a)
    assert [p[1]["strategy"] for p in rede["pedidos"]] == ["latest news", "news knowledge"]
    rede["ask"] = R({}, 403)
    assert noticias.procurar("T", ["Fed rate cut"])[0] == "GDELT"
    assert "segredo" not in capsys.readouterr().out


def test_gdelt_abranda_e_aceita_recusas(rede):
    rede["gdelt"] = [R(None, 429, "Please limit requests"), R(ART)]
    assert noticias.procurar("T", ["Fed rate cut"])[0] == "GDELT"
    rede["gdelt"] = [R(None, 200, "Your query was too short")]
    assert noticias.procurar("T", ["Fed rate cut"]) == ("", [])
    rede["gdelt"] = [R(None, 429, "Please limit requests")]
    assert noticias.procurar("T", ["Fed rate cut"]) == ("", [])


def test_as_noticias_vao_so_para_a_investigacao_e_o_revisor_pensa_mais(site, rede, monkeypatch, capsys):  # noqa: F811
    vistos = []
    original = prever.perguntar

    def espia(pedido, **k):
        vistos.append(("NEWS LEADS" in pedido, bool(k.get("web")), "last reviewer" in pedido, k["esforco"]))
        return original(pedido, **k)
    monkeypatch.setattr(prever, "perguntar", espia)
    monkeypatch.setattr(triagem, "triar", lambda *a: {"applies": False, "searches": ["Fed rate cut"]})
    assert correr(site["m"], CFG, [{"id": "x", "modo": "completo", "revisao": "max"}]) == {"feita": 4}
    assert {v[1:] for v in vistos if v[0]} == {(True, False, "medium")}
    assert {v[3] for v in vistos if v[2]} == {"max"} and sum(v[2] for v in vistos) == 4
    assert {v[3] for v in vistos if not v[0] and not v[2]} == {"high"}
    s = capsys.readouterr().out
    assert "1 notícias (GDELT)" in s and "Consumo desde o arranque" in s


@pytest.mark.parametrize("minutos,nivel", [(40, "high"), (90, "max")])
def test_com_o_fecho_perto_nao_se_arrisca(site, monkeypatch, minutos, nivel):  # noqa: F811
    from datetime import datetime, timedelta, timezone
    for q in site["q"].values():
        q["scheduled_close_time"] = (datetime.now(timezone.utc) + timedelta(minutes=minutos)).isoformat()
    niveis, original = [], prever.perguntar
    monkeypatch.setattr(prever, "perguntar", lambda p, **k: (niveis.append(k["esforco"]) if "last reviewer" in p else None,
                                                              original(p, **k))[1])
    assert correr(site["m"], CFG, [{"id": "x", "modo": "completo", "revisao": "max"}]) == {"feita": 4}
    assert set(niveis) == {nivel}


@pytest.mark.parametrize("gasto,torneio,repetir,nivel,previsoes", [
    (0, {"revisao": "max"}, False, {"max"}, "5/5"), (0, {}, False, {"high"}, "5/5"),
    (0, {"revisao": "max"}, True, {"high"}, "5/5"), (99, {"revisao": "max"}, False, {"high"}, "5/5"),
    (99, {"modo_poupado": "leve"}, False, set(), "3/3")])
def test_o_esforco_maximo_e_so_para_concursos_e_ha_teto(site, monkeypatch, capsys, tmp_path, gasto, torneio, repetir, nivel, previsoes):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    niveis, original = [], prever.perguntar
    monkeypatch.setitem(GASTO, "usd", gasto)
    monkeypatch.setattr(prever, "perguntar", lambda p, **k: (niveis.append(k["esforco"]) if "last reviewer" in p else None,
                                                              original(p, **k))[1])
    assert correr(site["m"], CFG, [{"id": "x", "modo": "completo", **torneio}], repetir) == {"feita": 4}
    assert set(niveis) == nivel and f"previsões {previsoes}" in capsys.readouterr().out
