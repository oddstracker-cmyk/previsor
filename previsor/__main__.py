"""python -m previsor teste | torneios | cotacoes | empresas | noticias | triagem"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from . import bolsas, empresas, mercado, noticias, triagem
from .claude import GASTO, ErroClaude, LimiteAtingido
from .metaculus import ErroMetaculus, Metaculus
from .prever import prever


def _fecho(q):
    t = q.get("scheduled_close_time")
    return (datetime.fromisoformat(t.replace("Z", "+00:00")) if t
            else datetime.max.replace(tzinfo=timezone.utc))


def _hora_da_pontuacao(q):
    """Nalgumas perguntas a pontuação é tirada antes do fecho; None se não for."""
    s = q.get("spot_scoring_time")
    s = datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None
    return s if s and s < _fecho(q) - timedelta(minutes=30) else None


def por_prever(m, q, t, agora=None):
    """Uma só previsão por pergunta, salvo se o torneio pedir revisão:
    perto da hora da pontuação e do fecho (só conta a previsão em vigor nessa
    altura) ou de tantos em tantos dias (perguntas longas, em que conta a média
    ao longo do tempo)."""
    if not m.ja_prevista(q):
        return True
    feita = m.quando_prevista(q)
    if feita is None:
        return False
    agora = agora or datetime.now(timezone.utc)
    if t.get("rever_horas_antes"):
        for hora in filter(None, (_hora_da_pontuacao(q), _fecho(q))):
            if feita < hora - timedelta(hours=t["rever_horas_antes"]) <= agora < hora:
                return True
    return bool(t.get("renovar_dias")) and agora - feita >= timedelta(days=t["renovar_dias"])


def _falta(m, post_id, qid, t):
    try:
        return por_prever(m, m.pergunta(post_id, qid), t)
    except (ErroMetaculus, requests.RequestException, KeyError, StopIteration):
        return False  # fica para a volta seguinte


def tratar(m, cfg, post_id, t, repetir=False, qid=None):
    """Devolve 'feita', 'saltada', 'limite' ou 'falhou'. Nunca escreve a previsão no registo."""
    nome = f"{post_id}/{qid}" if t.get("grupos") else str(post_id)
    try:
        q = m.pergunta(post_id, qid)
        if not repetir and not por_prever(m, q, t):
            return "saltada"
        margem = timedelta(minutes=cfg["minutos_minimos_ate_fechar"])
        if q.get("status") != "open" or _fecho(q) - datetime.now(timezone.utc) < margem:
            return "saltada"
        gasto = GASTO["usd"] >= cfg["teto_usd_por_execucao"]
        envio, comentario, etapas = prever(q, cfg, t.get("modo_poupado", t["modo"]) if gasto else t["modo"],
                                           revisao=None if gasto or repetir else t.get("revisao"))
        print(f"{nome}: {etapas}", flush=True)
        if repetir:  # só na zona de testes: guarda o texto para se poder rever
            Path("ensaio").mkdir(exist_ok=True)
            Path(f"ensaio/{post_id}.md").write_text(f"# {q['title']}\n\n{comentario}\n")
        # As regras pedem uma só previsão por pergunta: confirma antes de enviar.
        if not repetir and not por_prever(m, m.pergunta(post_id, qid), t):
            return "saltada"
        m.prever(q["id"], **envio)
        # Num grupo, o comentário fica no conjunto: diz-se a que pergunta respeita.
        m.comentar(post_id, f"**{q['title']}**\n\n{comentario}" if t.get("grupos") else comentario,
                   com_previsao=not t.get("grupos"))
        if not m.ja_prevista(m.pergunta(post_id, qid)):
            print(f"::error::{nome}: a previsão não ficou registada")
            return "falhou"
        return "feita"
    except LimiteAtingido:
        return "limite"
    except (ErroClaude, ErroMetaculus, requests.RequestException, ValueError, KeyError,
            StopIteration) as e:
        print(f"::error::{nome}: {type(e).__name__}: {str(e)[:300]}")
        return "falhou"


def correr(m, cfg, torneios, repetir=False):
    fila, vistos = [], set()
    for t in torneios:
        try:
            abertas = m.abertas(t["id"], grupos=t.get("grupos", False))
        except (ErroMetaculus, requests.RequestException) as e:
            # Um torneio que ainda não existe não pode parar os outros.
            print(f"::warning::{t['id']}: {str(e)[:200]}")
            continue
        maximo, postas = t.get("maximo_por_volta"), 0
        for pid, q in abertas:
            # As perguntas longas entram a conta-gotas, para não gastarem o limite das que fecham já.
            if maximo and postas >= maximo:
                break
            if q["id"] in vistos or not (repetir or por_prever(m, q, t)):
                continue
            # A lista nem sempre diz o que já previmos: antes de contar, confirma na própria pergunta.
            if maximo and not repetir and not _falta(m, pid, q["id"], t):
                continue
            vistos.add(q["id"])
            postas += 1
            agora, hora = datetime.now(timezone.utc), _hora_da_pontuacao(q)
            prazo = hora if hora and hora > agora else _fecho(q)
            fila.append((prazo, pid, q["id"], t))
        print(f"{t['id']}: {len(abertas)} abertas")
    fila.sort(key=lambda x: x[:3])
    fim = time.monotonic() + cfg["minutos_maximos"] * 60
    conta = {}
    parar = False

    def um(item):
        nonlocal parar
        if parar or time.monotonic() > fim:
            return "adiada"
        r = tratar(m, cfg, item[1], item[3], repetir, item[2])
        parar = parar or r == "limite"
        print(f"{item[1]}: {r}", flush=True)
        return r

    with ThreadPoolExecutor(cfg["perguntas_em_paralelo"]) as ex:
        for r in ex.map(um, fila):
            conta[r] = conta.get(r, 0) + 1
    print("Resumo:", conta or "nada por prever")
    if conta:
        print(f"Consumo desde o arranque: {GASTO['chamadas']} chamadas, equivalente a {GASTO['usd']:.2f} USD", flush=True)
    if conta.get("limite"):
        print("::warning::Limite de utilização do Claude atingido; tenta-se na próxima hora.")
    return conta


def ciclo(m, cfg, dormir=time.sleep, relogio=time.monotonic):
    """Corre uma vez ou, com ciclo_minutos, vai espreitando até ao fim do tempo.

    O GitHub atrasa as execuções marcadas; uma execução longa não falha perguntas.
    """
    fim = relogio() + cfg["ciclo_minutos"] * 60
    falhas = 0
    while True:
        try:
            falhas += correr(m, cfg, cfg["torneios"]).get("falhou", 0)
        except Exception as e:  # um erro numa volta não pode parar as seguintes
            if not cfg["ciclo_minutos"]:
                raise
            print(f"::error::{type(e).__name__}: {str(e)[:300]}", flush=True)
            falhas += 1
        if relogio() + cfg["pausa_minutos"] * 60 >= fim:
            return 1 if falhas else 0
        dormir(cfg["pausa_minutos"] * 60)


def main(args):
    cfg = json.loads((Path(__file__).parent.parent / "config.json").read_text())
    if args == ["teste"]:
        c = correr(Metaculus(), cfg, [{"id": cfg["torneio_de_teste"], "modo": "completo",
                                      "maximo_por_volta": cfg["perguntas_de_teste"]}], True)
        return 0 if c.get("feita") and len(c) == 1 else 1
    if args == ["torneios"]:
        # Em privado os minutos do GitHub são contados: aí corre só uma vez.
        if os.environ.get("REPO_PUBLICO") != "sim":
            cfg["ciclo_minutos"] = 0
        if not cfg["ativo"]:
            print("O bot está desligado (config.json, \"ativo\": false).")
            return 0
        return ciclo(Metaculus(), cfg)
    if args == ["triagem"]:  # leitura de perguntas antigas, já resolvidas, e pesquisa de preços
        maus = 0
        for q in json.loads((Path(__file__).parent.parent / "testes/perguntas_antigas.json").read_text()):
            r = triagem.triar(q, cfg, datetime.fromisoformat(q["quando"]))
            certo = all(r.get(k) == v for k, v in q["esperado"].items())
            maus += not certo
            print(f"{'certo ' if certo else 'ERRADO'} {q['title'][:70]} -> {json.dumps(r)}", flush=True)
        for t, p in (("Will the Fed cut rates in January?", ["Fed rate cut", "Fed decision January"]),
                     ("Will Bitcoin reach $150,000?", ["Bitcoin price"])):
            achados = bolsas.procurar(t, p, 9)
            print(f"\n{t}\n{bolsas.texto(achados)[-2500:]}")
            maus += len({x["fonte"] for x in achados}) < 2
        for n, f in bolsas.FONTES.items():
            achou = len(f("Fed rate cut"))
            maus += not achou
            print(n, achou)
        print("Kalshi, mercados lidos:", len(bolsas._kalshi["linhas"]))
        return 1 if maus else 0
    if args == ["empresas"]:  # confirma que a SEC responde e que os trimestres batem certo
        if not empresas.ligada():
            print("::warning::Falta o segredo SEC_EMAIL: as contas das empresas estão desligadas.")
            return 0
        maus = 0
        for s, m in (("NFLX", "revenue"), ("AAPL", "revenue"), ("NVDA", "revenue"), ("LLY", "revenue"),
                     ("COST", "revenue"), ("JPM", "net income"), ("MSFT", "diluted EPS")):
            try:
                c = empresas.contas(s, m, datetime.now(timezone.utc))
                maus += len(c) < 8
                print(empresas.texto(s, m, c) or f"{s}: SEM DADOS", "\n", flush=True)
            except (requests.RequestException, ValueError, KeyError, TypeError) as e:
                maus += 1
                estado = getattr(getattr(e, "response", None), "status_code", "")
                print(f"::error::{s}: {type(e).__name__} {estado}")
        return 1 if maus else 0
    if args == ["noticias"]:  # confirma que a segunda fonte de notícias responde
        fontes = []
        for t, p in (("Will the Fed cut rates in January?", ["Federal Reserve interest rates", "FOMC January"]),
                     ("Will a ceasefire hold in Ukraine?", ["Ukraine ceasefire talks"])):
            nome, a = noticias.procurar(t, p)
            fontes.append(nome)
            print(f"{t}: {nome or 'NENHUMA'}, {len(a)} artigos\n{noticias.texto(nome, a)[:1500]}\n", flush=True)
        return 0 if all(fontes) else 1
    if args == ["cotacoes"]:  # confirma que as fontes do Market Pulse respondem
        maus = 0
        for nome in ("NQ=F", "ES=F", "GC=F", "CL=F", "NVDA", "AAPL", "MSFT", "^VIX",
                     "FRED:DGS10", "FRED:BAMLH0A0HYM2"):
            try:
                d = mercado.buscar(nome)
                velho = len(d) < 400 or (datetime.now(timezone.utc).date() - d[-1][0]).days > 7
                maus += velho
                print(f"{nome}: {len(d)} dias, de {d[0][0]} a {d[-1][0]}{' INSUFICIENTE' if velho else ''}")
            except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as e:
                maus += 1
                print(f"::error::{nome}: {type(e).__name__}: {str(e)[:200]}")
        return 1 if maus else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
