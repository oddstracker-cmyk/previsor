"""python -m previsor teste | torneios"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .claude import ErroClaude, LimiteAtingido
from .metaculus import ErroMetaculus, Metaculus
from .prever import prever


def _fecho(q):
    t = q.get("scheduled_close_time")
    return (datetime.fromisoformat(t.replace("Z", "+00:00")) if t
            else datetime.max.replace(tzinfo=timezone.utc))


def tratar(m, cfg, post_id, modo, repetir=False):
    """Devolve 'feita', 'saltada', 'limite' ou 'falhou'. Nunca escreve a previsão no registo."""
    try:
        q = m.pergunta(post_id)
        if m.ja_prevista(q) and not repetir:
            return "saltada"
        margem = timedelta(minutes=cfg["minutos_minimos_ate_fechar"])
        if q.get("status") != "open" or _fecho(q) - datetime.now(timezone.utc) < margem:
            return "saltada"
        envio, comentario, etapas = prever(q, cfg, modo)
        print(f"{post_id}: {etapas}", flush=True)
        if repetir:  # só na zona de testes: guarda o texto para se poder rever
            Path("ensaio").mkdir(exist_ok=True)
            Path(f"ensaio/{post_id}.md").write_text(f"# {q['title']}\n\n{comentario}\n")
        # As regras pedem uma só previsão por pergunta: confirma antes de enviar.
        if not repetir and m.ja_prevista(m.pergunta(post_id)):
            return "saltada"
        m.prever(q["id"], **envio)
        m.comentar(post_id, comentario)
        if not m.ja_prevista(m.pergunta(post_id)):
            print(f"::error::{post_id}: a previsão não ficou registada")
            return "falhou"
        return "feita"
    except LimiteAtingido:
        return "limite"
    except (ErroClaude, ErroMetaculus, requests.RequestException, ValueError, KeyError) as e:
        print(f"::error::{post_id}: {type(e).__name__}: {str(e)[:300]}")
        return "falhou"


def correr(m, cfg, torneios, repetir=False):
    fila, vistos = [], set()
    for t in torneios:
        try:
            abertas = m.abertas(t["id"])
        except (ErroMetaculus, requests.RequestException) as e:
            # Um torneio que ainda não existe não pode parar os outros.
            print(f"::warning::{t['id']}: {str(e)[:200]}")
            continue
        for pid, q in abertas:
            if pid not in vistos and (repetir or not m.ja_prevista(q)):
                vistos.add(pid)
                fila.append((_fecho(q), pid, t["modo"]))
        print(f"{t['id']}: {len(abertas)} abertas")
    fila.sort()
    fim = time.monotonic() + cfg["minutos_maximos"] * 60
    conta = {}
    parar = False

    def um(item):
        nonlocal parar
        if parar or time.monotonic() > fim:
            return "adiada"
        r = tratar(m, cfg, item[1], item[2], repetir)
        parar = parar or r == "limite"
        print(f"{item[1]}: {r}", flush=True)
        return r

    with ThreadPoolExecutor(cfg["perguntas_em_paralelo"]) as ex:
        for r in ex.map(um, fila):
            conta[r] = conta.get(r, 0) + 1
    print("Resumo:", conta or "nada por prever")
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
        c = correr(Metaculus(), cfg, [{"id": cfg["torneio_de_teste"], "modo": "completo"}], True)
        return 0 if c.get("feita") and len(c) == 1 else 1
    if args == ["torneios"]:
        # Em privado os minutos do GitHub são contados: aí corre só uma vez.
        if os.environ.get("REPO_PUBLICO") != "sim":
            cfg["ciclo_minutos"] = 0
        if not cfg["ativo"]:
            print("O bot está desligado (config.json, \"ativo\": false).")
            return 0
        return ciclo(Metaculus(), cfg)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
