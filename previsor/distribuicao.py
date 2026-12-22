"""Transforma previsões numéricas na curva acumulada (CDF) que a Metaculus aceita.

Regras da API: n pontos (201, ou nº de resultados + 1 nas discretas), crescimento
mínimo de 0,01/(n-1) por passo, máximo de 0,2*200/(n-1), massa mínima de 0,001
fora de cada limite aberto e nenhuma fora dos fechados.
"""
import numpy as np
from scipy.interpolate import PchipInterpolator

PERCENTIS = (2.5, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 97.5)


class Escala:
    def __init__(self, q):
        s = q["scaling"]
        self.min, self.max = float(s["range_min"]), float(s["range_max"])
        self.zero = None if s.get("zero_point") is None else float(s["zero_point"])
        self.aberto_baixo = bool(q.get("open_lower_bound"))
        self.aberto_cima = bool(q.get("open_upper_bound"))
        n = s.get("inbound_outcome_count") or q.get("inbound_outcome_count") or 200
        self.resultados = int(n)
        self.n = self.resultados + 1

    def posicao(self, v):
        """Valor real -> posição no eixo (0 = mínimo, 1 = máximo)."""
        v = np.asarray(v, float)
        if self.zero is None:
            return (v - self.min) / (self.max - self.min)
        r = (self.max - self.zero) / (self.min - self.zero)
        u = (v - self.min) * (r - 1) / (self.max - self.min) + 1
        return np.log(np.maximum(u, 1e-9)) / np.log(r)

    def valor(self, x):
        x = np.asarray(x, float)
        if self.zero is None:
            return self.min + (self.max - self.min) * x
        r = (self.max - self.zero) / (self.min - self.zero)
        return self.min + (self.max - self.min) * (r**x - 1) / (r - 1)

    def valores_discretos(self):
        return self.valor((np.arange(self.resultados) + 0.5) / self.resultados)


def curva_de_percentis(percentis, esc, alargar=1.0):
    """percentis: {percentagem: valor}. Devolve a CDF nos n pontos da grelha."""
    ps = np.array(sorted(percentis), float)
    vs = np.array([percentis[p] for p in sorted(percentis)], float)
    if len(ps) < 5 or not np.all(np.isfinite(vs)):
        raise ValueError("percentis insuficientes ou inválidos")
    if np.any(np.diff(vs) < 0):
        raise ValueError("percentis fora de ordem")
    x = esc.posicao(vs)
    if x[0] > 1.5 or x[-1] < -0.5:
        raise ValueError("previsão totalmente fora do intervalo (unidades trocadas?)")
    meio = np.interp(50, ps, x)
    x = meio + (x - meio) * alargar
    # Um limite fechado é uma fronteira real: nada pode cair para lá dele.
    if not esc.aberto_baixo:
        x = np.maximum(x, 1e-4)
    if not esc.aberto_cima:
        x = np.minimum(x, 1 - 1e-4)
    x = np.maximum.accumulate(x + np.arange(len(x)) * 1e-7)
    f = ps / 100
    larg = max(x[-1] - x[0], 1e-3)
    baixo = x[0] - max(1.5 * (x[2] - x[0]), 0.1 * larg)
    cima = x[-1] + max(1.5 * (x[-1] - x[-3]), 0.1 * larg)
    if not esc.aberto_baixo:
        baixo = min(max(baixo, 0.0), x[0] - 1e-6)
    if not esc.aberto_cima:
        cima = max(min(cima, 1.0), x[-1] + 1e-6)
    p = PchipInterpolator(np.r_[baixo, x, cima], np.r_[0, f, 1], extrapolate=False)
    g = np.linspace(0, 1, esc.n)
    y = p(g)
    y = np.where(g <= baixo, 0.0, np.where(g >= cima, 1.0, y))
    return np.clip(y, 0, 1)


def curva_de_massas(massas, abaixo, acima, esc):
    """Discretas: probabilidade de cada resultado + fora dos limites abertos."""
    m = np.asarray(massas, float)
    if len(m) != esc.resultados or np.any(m < 0) or m.sum() <= 0:
        raise ValueError("probabilidades discretas inválidas")
    a = max(float(abaixo or 0), 0) if esc.aberto_baixo else 0.0
    c = max(float(acima or 0), 0) if esc.aberto_cima else 0.0
    t = m.sum() + a + c
    return np.r_[a, a + np.cumsum(m)] / t


def normalizar(cdf, esc):
    """Aplica os mínimos e máximos da API e devolve uma lista pronta a enviar."""
    y = np.maximum.accumulate(np.asarray(cdf, float))
    if len(y) != esc.n:
        raise ValueError("tamanho errado da curva")
    a = y[0] if esc.aberto_baixo else 0.0
    c = 1 - y[-1] if esc.aberto_cima else 0.0
    a = max(a, 0.001) if esc.aberto_baixo else 0.0
    c = max(c, 0.001) if esc.aberto_cima else 0.0
    # A soma das caudas tem de deixar lugar ao crescimento mínimo dentro do intervalo.
    # Só encolhe a maior, para a menor não cair abaixo do mínimo exigido.
    if a + c > 0.98:
        a, c = (a, 0.98 - a) if a < c else (0.98 - c, c)
    dentro = 1 - a - c
    m = np.diff(y)
    k = len(m)
    m = m / m.sum() if m.sum() > 0 else np.full(k, 1 / k)
    piso, teto = 0.0101 / k, 0.95 * 0.2 * 200 / k
    m = piso + m * (dentro - 0.0101)
    # Se algum passo exceder o teto, corta e reparte o excesso pelos outros.
    if m.max() > teto:
        lo, hi = 1.0, 1.0
        while np.minimum(m * hi, teto).sum() < dentro and hi < 1e6:
            hi *= 1.5
        for _ in range(80):
            s = (lo + hi) / 2
            lo, hi = (s, hi) if np.minimum(m * s, teto).sum() < dentro else (lo, s)
        m = np.minimum(m * hi, teto)
        m *= dentro / m.sum()
    y = np.r_[a, a + np.cumsum(m)]
    y[-1] = 1 - c
    return [float(v) for v in np.round(y, 10)]


def juntar_curvas(curvas, pesos=None):
    return np.average(np.vstack(curvas), axis=0, weights=pesos)


def resumo(cdf, esc):
    x = np.linspace(0, 1, esc.n)
    out = {}
    for p in (10, 25, 50, 75, 90):
        if p / 100 < cdf[0]:
            out[p] = f"< {esc.min:g}"
        elif p / 100 > cdf[-1]:
            out[p] = f"> {esc.max:g}"
        else:
            out[p] = f"{float(esc.valor(np.interp(p / 100, cdf, x))):.6g}"
    return out
