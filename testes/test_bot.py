import json
import os
import stat
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np
import pytest

from previsor import __main__ as app, bolsas, claude, noticias
from previsor.distribuicao import (PERCENTIS, Escala, curva_de_massas,
                                   curva_de_percentis, normalizar)
from previsor.metaculus import Metaculus
from previsor.prever import juntar, ler

FALSO = '''#!%s
import json, os, sys
a = sys.argv
pedido = sys.stdin.read()
modo = os.environ.get("FALSO_CLAUDE", "")
assert "METACULUS_TOKEN" not in os.environ, "a chave da Metaculus chegou ao Claude"
assert a[a.index("--tools") + 1] in ("", "WebSearch,WebFetch")
if modo == "limite":
    print(json.dumps({"is_error": True, "result": "You've hit your limit"})); sys.exit(1)
if modo == "opus_esgotado" and a[a.index("--model") + 1] == "opus":
    print(json.dumps({"is_error": True, "result": "You've hit your Opus limit \u00b7 resets 3:45pm"})); sys.exit(1)
if modo.startswith("revisor") and "You are the last reviewer" in pedido:
    print(json.dumps({"is_error": True, "result": "You've hit your session limit"})); sys.exit(1)
if "--json-schema" not in a:
    if modo == "sem_pesquisa":
        print(json.dumps({"is_error": True, "result": "overloaded"})); sys.exit(1)
    print(json.dumps({"is_error": False, "result": "Brief."})); sys.exit()
if modo == "lixo":
    print(json.dumps({"is_error": False, "result": "no idea"})); sys.exit()
if modo == "sem_pesquisa":
    assert a[a.index("--tools") + 1], "sem dossiê, a previsão tem de poder pesquisar"
p = json.loads(a[a.index("--json-schema") + 1])["properties"]
r = {"reasoning": "Because."}
if "applies" in p:
    r = {"applies": False, "searches": ["one two"]}
if "probability" in p: r["probability"] = 0.2
if "probabilities" in p:
    n = p["probabilities"]["minItems"]; r["probabilities"] = [1 / n] * n
if "below" in p: r["below"] = 0; r["above"] = 0.05
if "percentiles" in p: r["percentiles"] = [20 + 5 * i for i in range(13)]
print(json.dumps({"is_error": False, "result": "", "structured_output": r}))
''' % sys.executable


def pergunta(i, tipo, **kw):
    return {"id": 1000 + i, "title": f"Q{i}", "type": tipo, "status": "open",
            "scheduled_close_time": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
            "resolution_criteria": "R", "fine_print": "", "description": "D", **kw}


def escala(baixo=True, cima=True, n=200, mn=0, mx=100, zero=None):
    return Escala({"scaling": {"range_min": mn, "range_max": mx, "zero_point": zero,
                               "inbound_outcome_count": n},
                   "open_lower_bound": baixo, "open_upper_bound": cima})


def verificar(c, e):
    c = np.array(c)
    assert len(c) == e.n
    d = np.diff(c)
    k = e.n - 1
    assert d.min() >= 0.01 / k - 1e-9
    assert d.max() <= 0.2 * 200 / k + 1e-9
    assert (c[0] >= 0.001) if e.aberto_baixo else (c[0] == 0)
    assert (c[-1] <= 0.999) if e.aberto_cima else (c[-1] == 1)


@pytest.mark.parametrize("baixo", [True, False])
@pytest.mark.parametrize("cima", [True, False])
@pytest.mark.parametrize("mn,mx,zero", [(0, 100, None), (1, 1e6, 0), (-50, 50, None)])
def test_curvas_respeitam_as_regras(baixo, cima, mn, mx, zero):
    rng = np.random.default_rng(0)
    e = escala(baixo, cima, 200, mn, mx, zero)
    for _ in range(100):
        centro, larg = rng.uniform(-0.1, 1.1), 10 ** rng.uniform(-5, 0)
        x = centro + larg * np.linspace(-2, 2, 13)
        v = e.valor(x)
        verificar(normalizar(curva_de_percentis(dict(zip(PERCENTIS, v)), e), e), e)


def test_mediana_fica_no_sitio():
    e = escala()
    c = np.array(normalizar(curva_de_percentis(dict(zip(PERCENTIS, np.linspace(20, 44, 13))), e), e))
    assert abs(np.interp(0.5, c, np.linspace(0, 100, 201)) - 32) < 0.5


def test_discreta():
    e = escala(False, True, 5, -0.5, 4.5)
    assert np.allclose(e.valores_discretos(), [0, 1, 2, 3, 4])
    c = normalizar(curva_de_massas([0.5, 0.3, 0.1, 0.05, 0], 0.2, 0.05, e), e)
    verificar(c, e)
    assert abs(c[1] - 0.5) < 0.02 and abs(1 - c[-1] - 0.05) < 0.01


def test_respostas_invalidas_sao_recusadas():
    e = escala()
    q = {"type": "numeric"}
    for v in ([1] * 12, list(range(13, 0, -1)), [1e9 + i for i in range(13)]):
        with pytest.raises(ValueError):
            ler(q, e, {"percentiles": v})
    with pytest.raises(ValueError):
        ler({"type": "binary"}, None, {"probability": 35})


def test_juntar():
    p = juntar({"type": "binary"}, None, [0.0, 0.0], [1, 1])[0]["binaria"]
    assert p == 0.02
    o = juntar({"type": "multiple_choice", "options": ["a", "b", "c"]}, None,
               [np.array([1, 0, 0.])] * 2, [1, 1])[0]["opcoes"]
    assert abs(sum(o.values()) - 1) < 1e-9 and min(o.values()) >= 0.0099


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch):
    monkeypatch.setattr(bolsas, "FONTES", {})
    monkeypatch.delenv("ASKNEWS_API_KEY", raising=False)
    monkeypatch.setattr(noticias, "gdelt", lambda t, p: [])


@pytest.fixture
def site(tmp_path, monkeypatch):
    f = tmp_path / "claude"
    f.write_text(FALSO)
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("METACULUS_TOKEN", "segredo")
    s = {"q": {1: pergunta(1, "binary"),
               2: pergunta(2, "multiple_choice", options=["x", "y", "z"]),
               3: pergunta(3, "numeric", scaling={"range_min": 0, "range_max": 100, "zero_point": None,
                           "inbound_outcome_count": None}, open_lower_bound=False, open_upper_bound=True, unit="%"),
               4: pergunta(4, "discrete", scaling={"range_min": -0.5, "range_max": 6.5, "zero_point": None,
                           "inbound_outcome_count": 7}, open_lower_bound=False, open_upper_bound=True)},
         "prev": [], "com": [], "falhar": 0}

    def grupo():
        qs = [{**q, "title": f"Q{i}", "label": f"Q{i}", "resolution_criteria": ""}
              for i, q in s["q"].items()]
        return {"id": 900, "title": "Shared title", "group_of_questions": {
            "resolution_criteria": "Shared criteria", "fine_print": "F", "questions": qs}}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def resp(self, d, st=200):
            b = json.dumps(d).encode()
            self.send_response(st); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            assert self.headers["Authorization"] == "Token segredo"
            u = urlparse(self.path)
            if u.path == "/posts/":
                if parse_qs(u.query)["tournaments"] == ["nao-existe"]:
                    return self.resp({"detail": "no"}, 404)
                if parse_qs(u.query)["tournaments"] == ["grupo"]:
                    assert "forecast_type" not in parse_qs(u.query)
                    return self.resp({"next": None, "results": [grupo()]})
                return self.resp({"next": None, "results": [{"id": i, "question": {k: v for k, v in q.items()
                                  if k != "my_forecasts" or s.get("lista_diz", True)}} for i, q in s["q"].items()]})
            if u.path == "/posts/900/":
                return self.resp(grupo())
            return self.resp({"question": s["q"][int(u.path.split("/")[2])]})

        def do_POST(self):
            d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if s["falhar"]:
                s["falhar"] -= 1
                return self.resp({}, 503)
            if "forecast" in self.path:
                s["prev"].append(d[0])
                s["q"][d[0]["question"] - 1000]["my_forecasts"] = {"latest": {
                    "forecast_values": [1], "start_time": datetime.now(timezone.utc).timestamp()}}
            else:
                s["com"].append(d)
            self.resp({}, 201)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    s["m"] = Metaculus(base=f"http://127.0.0.1:{srv.server_port}", pausa=0.01)
    yield s
    srv.shutdown()


CFG = json.loads((app.Path(app.__file__).parent.parent / "config.json").read_text())


@pytest.mark.parametrize("modo", ["completo", "leve"])
def test_percurso_completo(site, modo, capsys):
    t = [{"id": "nao-existe", "modo": modo}, {"id": "x", "modo": modo}]
    site["falhar"] = 2
    assert app.correr(site["m"], CFG, t) == {"feita": 4}
    assert len(site["prev"]) == len(site["com"]) == 4
    por_id = {p["question"]: p for p in site["prev"]}
    assert abs(por_id[1001]["probability_yes"] - 0.2) < 1e-3
    assert set(por_id[1002]["probability_yes_per_category"]) == {"x", "y", "z"}
    verificar(por_id[1003]["continuous_cdf"], Escala(site["q"][3]))
    verificar(por_id[1004]["continuous_cdf"], Escala(site["q"][4]))
    assert all(c["is_private"] and c["included_forecast"] for c in site["com"])
    assert "0.2" not in capsys.readouterr().out
    # Segunda passagem: não repete nenhuma.
    assert app.correr(site["m"], CFG, t) == {}
    assert len(site["prev"]) == 4


def test_limite_para_sem_enviar(site, monkeypatch):
    monkeypatch.setenv("FALSO_CLAUDE", "limite")
    r = app.correr(site["m"], CFG, [{"id": "x", "modo": "leve"}])
    assert r.get("limite") and not r.get("falhou") and not site["prev"]


def test_respostas_sem_sentido_nao_sao_enviadas(site, monkeypatch):
    monkeypatch.setenv("FALSO_CLAUDE", "lixo")
    assert app.correr(site["m"], CFG, [{"id": "x", "modo": "leve"}]) == {"falhou": 4}
    assert not site["prev"]


def test_quase_a_fechar_e_saltada(site):
    site["q"] = {1: pergunta(1, "binary")}
    site["q"][1]["scheduled_close_time"] = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()
    assert app.correr(site["m"], CFG, [{"id": "x", "modo": "leve"}]) == {"saltada": 1}


def test_sem_investigacao_ainda_preve(site, monkeypatch, capsys):
    monkeypatch.setenv("FALSO_CLAUDE", "sem_pesquisa")
    assert app.correr(site["m"], CFG, [{"id": "x", "modo": "leve"}]) == {"feita": 4}
    assert "investigação 0/1" in capsys.readouterr().out


def test_ciclo_apanha_perguntas_novas_e_sobrevive_a_erros(site, monkeypatch):
    todas, site["q"] = site["q"], {}
    agora, voltas = [0], []

    def dormir(s):
        agora[0] += s
        voltas.append(s)
        if len(voltas) == 2:
            site["q"] = todas

    original = app.correr

    def as_vezes_falha(*a, **k):
        if len(voltas) == 1:
            raise RuntimeError("rede")
        return original(*a, **k)

    monkeypatch.setattr(app, "correr", as_vezes_falha)
    cfg = {**CFG, "ciclo_minutos": 60, "pausa_minutos": 10, "torneios": [{"id": "x", "modo": "leve"}]}
    assert app.ciclo(site["m"], cfg, dormir, lambda: agora[0]) == 1
    assert len(voltas) == 5 and len(site["prev"]) == 4


@pytest.mark.parametrize("publico,esperado", [("sim", CFG["ciclo_minutos"]), ("nao", 0)])
def test_ciclo_so_em_repositorio_publico(monkeypatch, publico, esperado):
    visto = []
    monkeypatch.setenv("REPO_PUBLICO", publico)
    monkeypatch.setenv("METACULUS_TOKEN", "segredo")
    monkeypatch.setattr(app, "ciclo", lambda m, cfg: visto.append(cfg["ciclo_minutos"]) or 0)
    assert app.main(["torneios"]) == 0 and visto == [esperado]


def test_grupo_preve_cada_pergunta_uma_vez(site):
    t = [{"id": "grupo", "modo": "mercado", "grupos": True, "rever_horas_antes": 10}]
    q = site["m"].abertas("grupo", grupos=True)[0][1]
    assert q["title"] == "Shared title (Q1)" and q["resolution_criteria"] == "Shared criteria"
    assert app.correr(site["m"], CFG, t) == {"feita": 4}
    assert {p["question"] for p in site["prev"]} == {1001, 1002, 1003, 1004}
    assert all(not c["included_forecast"] and "Shared title" in c["text"] for c in site["com"])
    # Feitas já dentro das últimas horas: não se repetem.
    assert app.correr(site["m"], CFG, t) == {}


def test_grupos_so_quando_pedidos(site):
    assert len(site["m"].abertas("x")) == 4
    assert app.correr(site["m"], CFG, [{"id": "x", "modo": "leve"}]) == {"feita": 4}


def test_quando_se_reve_uma_previsao():
    agora = datetime.now(timezone.utc)

    def q(feita_ha, fecha_em):
        return {"scheduled_close_time": (agora + timedelta(hours=fecha_em)).isoformat(),
                "my_forecasts": {"latest": {"forecast_values": [1],
                                            "start_time": (agora - timedelta(hours=feita_ha)).timestamp()}}}
    m = Metaculus("x")
    uma, fecho, dias = {}, {"rever_horas_antes": 10}, {"renovar_dias": 45}
    assert app.por_prever(m, {"my_forecasts": {"latest": None}}, uma, agora)
    assert not app.por_prever(m, q(2000, 5), uma, agora)
    assert app.por_prever(m, q(48, 5), fecho, agora)
    assert not app.por_prever(m, q(48, 20), fecho, agora)
    assert not app.por_prever(m, q(1, 5), fecho, agora)
    # Pontuação tirada três dias antes do fecho: revê-se antes dela e outra vez antes do fecho.
    cedo = {**q(48, 75), "spot_scoring_time": (agora + timedelta(hours=3)).isoformat()}
    assert app.por_prever(m, cedo, fecho, agora)
    passou = {**q(48, 75), "spot_scoring_time": (agora - timedelta(hours=1)).isoformat()}
    assert not app.por_prever(m, passou, fecho, agora)
    assert app.por_prever(m, {**passou, **{"scheduled_close_time": (agora + timedelta(hours=5)).isoformat()}},
                          fecho, agora)
    assert app.por_prever(m, q(46 * 24, 3000), dias, agora)
    assert not app.por_prever(m, q(44 * 24, 3000), dias, agora)


def test_so_uma_familia_esgotada_usa_a_outra(site, monkeypatch):
    monkeypatch.setenv("FALSO_CLAUDE", "opus_esgotado")
    assert app.correr(site["m"], CFG, [{"id": "x", "modo": "completo"}]) == {"feita": 4}


def test_limite_a_meio_aproveita_o_que_ja_esta_feito(site, monkeypatch, capsys):
    monkeypatch.setenv("FALSO_CLAUDE", "revisor")
    assert app.correr(site["m"], CFG, [{"id": "x", "modo": "completo"}]) == {"feita": 4}
    assert "previsões 4/5" in capsys.readouterr().out


@pytest.mark.parametrize("texto,classe", [
    ("You've hit your Opus limit \u00b7 resets 3:45pm", claude.LimiteDeModelo),
    ("You've hit your session limit", claude.LimiteAtingido),
    ("You've hit your weekly limit \u00b7 resets Mon", claude.LimiteAtingido),
    ("Claude usage limit reached", claude.LimiteAtingido), ("Overloaded", None)])
def test_mensagens_de_limite(texto, classe):
    assert claude._limite(texto) is classe


@pytest.mark.parametrize("lista_diz", [True, False])
def test_perguntas_longas_entram_a_conta_gotas(site, lista_diz):
    site["lista_diz"] = lista_diz
    t = [{"id": "x", "modo": "leve", "maximo_por_volta": 3}]
    assert app.correr(site["m"], CFG, t) == {"feita": 3}
    assert app.correr(site["m"], CFG, t) == {"feita": 1}
