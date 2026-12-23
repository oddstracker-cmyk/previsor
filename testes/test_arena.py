from datetime import datetime, timezone
from types import SimpleNamespace as N

from previsor import arena_semanal as a, claude

FECHO = datetime(2026, 12, 31, tzinfo=timezone.utc)


def ev(s, nomes=("Yes", "No")):
    return N(slug=s, title=f"T {s}", category="x", close_at=FECHO,
             outcomes=[N(name=n, criteria="regra comum") for n in nomes])


def resp(*l):
    return {"previsoes": [{"pergunta": s, "razao": "r", "desfechos": [{"nome": n, "p": p} for n, p in d.items()]}
                          for s, d in l]}


def test_ler_limita_e_recusa_incompletas():
    e = [ev("a"), ev("b"), ev("c")]
    r = a.ler(resp(("A", {"yes": 1.0, "NO": 0}), ("b", {"Yes": .5}), ("z", {"Yes": .5, "No": .5}),
                   ("c", {"Yes": True, "No": .2})), e)
    assert r == {"a": ({"Yes": .99, "No": .01}, "r")}


def test_regras_iguais_so_uma_vez():
    t = a.pedido([ev("a")], FECHO)
    assert t.count("regra comum") == 1 and "Yes, No" in t


def test_repete_so_o_que_faltou(monkeypatch):
    monkeypatch.setitem(claude.GASTO, "usd", 0.0)
    vistos = []

    def falso(p, **k):
        vistos.append([s for s in "abcde" if f"PERGUNTA {s}" in p])
        if vistos[-1] == ["e"] and len(vistos) <= 2:
            raise claude.ErroClaude("x")
        return resp(*((s, {"Yes": .4, "No": .6}) for s in vistos[-1]))
    r = a.prever([ev(s) for s in "abcde"], paralelo=1, perguntar=falso)
    assert len(r) == 5 and vistos == [["a", "b", "c", "d"], ["e"], ["e"]]


def test_teto(monkeypatch):
    monkeypatch.setitem(claude.GASTO, "usd", 99.0)
    assert a.prever([ev("a")], perguntar=lambda *x, **k: 1 / 0) == {}


def test_sem_chave_nao_faz_nada(monkeypatch):
    monkeypatch.delenv("ARENA_API_KEY", raising=False)
    assert a.main() == 0
