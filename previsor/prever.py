"""Da pergunta à previsão: investigar, prever por várias lentes, rever, juntar."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import requests

from . import bolsas, empresas, mercado, noticias, pedidos, triagem
from .claude import ErroClaude, LimiteAtingido, perguntar
from .distribuicao import (PERCENTIS, Escala, curva_de_massas, curva_de_percentis,
                           juntar_curvas, normalizar, resumo)

# modo: (investigações, lentes, há revisor)
MODOS = {
    "completo": (("present", "past"), pedidos.ORDEM, True),
    "leve": (("both",), pedidos.ORDEM[:3], False),
    "mercado": (("market",), pedidos.ORDEM_MERCADO, False),
}
PESO_REVISOR = 2.0


def ler(q, esc, r):
    """Valida uma resposta e põe-na na forma em que se junta às outras."""
    if q["type"] == "binary":
        p = float(r["probability"])
        if not 0 <= p <= 1:
            raise ValueError("probabilidade fora de 0 a 1")
        return p
    if q["type"] == "multiple_choice":
        v = np.array(r["probabilities"], float)
        if len(v) != len(q["options"]) or np.any(v < 0) or not 0.5 < v.sum() < 1.5:
            raise ValueError("probabilidades das opções inválidas")
        return v / v.sum()
    if "probabilities" in r:
        return curva_de_massas(r["probabilities"], r.get("below"), r.get("above"), esc)
    v = r["percentiles"]
    if len(v) != len(PERCENTIS):
        raise ValueError("número errado de percentis")
    d = dict(zip(PERCENTIS, map(float, v)))
    # 10% de peso numa versão mais larga: protege as caudas sem estragar o centro.
    return 0.9 * curva_de_percentis(d, esc) + 0.1 * curva_de_percentis(d, esc, 2.0)


def juntar(q, esc, vals, pesos):
    """Devolve (argumentos para enviar, resumo legível)."""
    if q["type"] == "binary":
        v = np.clip(vals, 0.005, 0.995)
        l = np.average(np.log(v / (1 - v)), weights=pesos)
        p = float(np.clip(1 / (1 + np.exp(-l)), 0.02, 0.98))
        p = round(p, 4)
        return {"binaria": p}, f"{p:.1%}"
    if q["type"] == "multiple_choice":
        v = np.average(np.vstack(vals), axis=0, weights=pesos)
        k = len(v)
        piso = min(0.01, 0.1 / k)
        v = piso + (1 - k * piso) * v / v.sum()
        ops = {o: round(float(x), 6) for o, x in zip(q["options"], v)}
        maior = max(ops, key=ops.get)
        ops[maior] = round(ops[maior] + 1 - sum(ops.values()), 6)
        return {"opcoes": ops}, "; ".join(f"{o}: {x:.1%}" for o, x in ops.items())
    c = normalizar(juntar_curvas(vals, pesos), esc)
    return {"cdf": c}, ", ".join(f"P{p}: {v}" for p, v in resumo(c, esc).items())


def _mostrar(q, r):
    if q["type"] == "binary":
        return f"probability {r['probability']}"
    k = "probabilities" if "probabilities" in r else "percentiles"
    return f"{k} {r[k]}" + (f", below {r['below']}, above {r['above']}" if "below" in r else "")


def _urgente(q, agora, horas_limite=1.0):
    """Falta pouco (por omissão, menos de uma hora) para a pontuação ou para o fecho."""
    horas = [datetime.fromisoformat(q[k].replace("Z", "+00:00"))
             for k in ("spot_scoring_time", "scheduled_close_time") if q.get(k)]
    return any(timedelta(0) < h - agora < timedelta(hours=horas_limite) for h in horas)


def prever(q, cfg, modo="completo", agora=None, revisao=None):
    """Devolve (argumentos para enviar, comentário em inglês, etapas que correram)."""
    agora = agora or datetime.now(timezone.utc)
    esc = Escala(q) if q["type"] in ("numeric", "discrete") else None
    inv, lentes, revisor = MODOS[modo]
    ficha = pedidos.ficha(q, agora)
    instr, esquema = pedidos.saida(q, esc)

    esforco = cfg["esforco"]

    def investigar(k):
        pistas = f"\n\n{jornal}" if jornal else ""
        return perguntar(f"{ficha}{pistas}\n\n{pedidos.INVESTIGAR[k]}\n{pedidos.INVESTIGAR_FIM}",
                         sistema=pedidos.SISTEMA, modelo=cfg["modelo_investigacao"][modo],
                         web=True, esforco=esforco["investigacao"])

    def uma(pedido, web=False, nivel=esforco["previsao"]):
        erro = None
        for _ in range(2):
            try:
                r = perguntar(pedido, sistema=pedidos.SISTEMA, modelo=cfg["modelo_previsao"],
                              esquema=esquema, web=web, esforco=nivel,
                              limite_s=1800 if nivel in ("xhigh", "max") else 900)
                return r, ler(q, esc, r)
            except (ErroClaude, ValueError, KeyError, TypeError) as e:
                erro = e
        raise ErroClaude(f"sem previsão válida: {erro}")

    limite = []

    def tentar(f, *a):
        try:
            return f(*a)
        except LimiteAtingido as e:  # o que já estiver feito aproveita-se
            limite.append(e)
        except ErroClaude as e:
            print(f"::warning::uma etapa falhou: {str(e)[:200]}", flush=True)
        return None

    motor, leitura = None, None
    if not mercado.ler(q):
        leitura = tentar(triagem.triar, q, cfg, agora)
    try:
        motor = mercado.prever_mercado(q, esc, agora, leitura)
    except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as e:
        print(f"::warning::o motor de mercado falhou: {type(e).__name__}: {str(e)[:200]}", flush=True)
    if motor:
        ficha += ("\n\nREFERENCE (calibrated on past data; depart from it only for a dated event "
                  f"or fact it cannot know):\n{motor[1]}")
    precos = bolsas.procurar(q["title"], leitura["searches"]) if leitura and leitura.get("searches") else []
    if precos:
        ficha += "\n\n" + bolsas.texto(precos)
    contas = empresas.procurar(leitura, agora)
    if contas:
        ficha += "\n\n" + contas
    fonte, artigos = noticias.procurar(q["title"], leitura["searches"]) if leitura and leitura.get("searches") else ("", [])
    jornal = noticias.texto(fonte, artigos)

    with ThreadPoolExecutor(4) as ex:
        dossies = [d for d in ex.map(lambda k: tentar(investigar, k), inv) if d]
        # Sem investigação, cada previsão pesquisa por si: pior do que ter
        # dossiê, muito melhor do que perder a pergunta.
        sem = not dossies
        if sem:
            dossies = ["No research brief is available. Search the web yourself first."]
        dossie = "\n\n".join(f"RESEARCH BRIEF {i + 1}\n{d}" for i, d in enumerate(dossies))
        res = list(ex.map(lambda l: tentar(
            uma, f"{ficha}\n\n{dossie}\n\n{pedidos.LENTES[l]}\n\n{instr}", sem), lentes))
    feitas = [(l, *r) for l, r in zip(lentes, res) if r]
    if len(feitas) < 2 and limite and not (motor and _urgente(q, agora)):
        raise limite[0]  # tenta-se outra vez na volta seguinte
    if len(feitas) < 2 and not motor:
        raise ErroClaude("menos de duas previsões válidas")
    pesos = [1.0] * len(feitas)
    if revisor and feitas and not limite:
        colegas = "\n\n".join(f"COLLEAGUE ({l}): {_mostrar(q, r)}\n{r['reasoning']}"
                              for l, r, _ in feitas)
        r = tentar(uma, f"{ficha}\n\n{dossie}\n\n{colegas}\n\n{pedidos.CRITICO}\n\n{instr}", True,
                   # o esforço máximo é caro e demora: só onde o torneio o justifica, sem motor e com tempo
                   esforco["previsao"] if not revisao or motor or _urgente(q, datetime.now(timezone.utc)) else revisao)
        if r:
            feitas.append(("final review", *r))
            pesos.append(PESO_REVISOR)
    etapas = (f"investigação {0 if sem else len(dossies)}/{len(inv)}, previsões "
              f"{len(feitas)}/{len(lentes) + revisor}, {len(precos)} preços, {len(artigos)} notícias{f' ({fonte})' if fonte else ''}"
              + (", limite atingido a meio" if limite else ""))
    vals = [v for _, _, v in feitas]
    if motor:  # o motor vale tanto como todos os modelos de linguagem juntos
        vals.append(motor[0])
        pesos.append(float(sum(pesos)) or 1.0)
        etapas += ", com motor de mercado"
    if contas:
        etapas += ", com contas da SEC"
    if revisor and revisao and not motor:
        etapas += f", revisão {revisao}"
    envio, texto = juntar(q, esc, vals, pesos)
    partes = [f"**Forecast:** {texto}",
              "Weighted combination of independent forecasts, each made through a different lens."]
    if motor:
        partes.append(f"**Reference model**\n\n{motor[1]}")
    partes += [f"**{l.capitalize()}** ({_mostrar(q, r)[:400]})\n\n{r['reasoning'][:1800]}"
               for l, r, _ in feitas]
    partes += [f"**Research {i + 1}**\n\n{d[:3500]}" for i, d in enumerate(dossies)]
    return envio, "\n\n".join(partes)[:20000], etapas


__all__ = ["prever", "LimiteAtingido", "ErroClaude"]
