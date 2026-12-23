"""Leitura rápida da pergunta: preço ou taxa diária? contas de uma empresa? que pesquisar nos mercados?"""
from . import pedidos
from .claude import perguntar

ESQUEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "applies": {"type": "boolean"},
        "form": {"type": "string", "enum": ["ending value", "maximum", "minimum", "average", "percent change",
                                            "difference of returns", "none"]},
        "series": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
        "start": {"type": "string"}, "end": {"type": "string"},
        "intraday": {"type": "boolean"},
        "side": {"type": "string", "enum": ["above", "below", "none"]},
        "threshold": {"type": "number"},
        "company": {"type": "string"},
        "metric": {"type": "string", "enum": ["revenue", "net income", "operating income", "diluted EPS", "none"]},
        "searches": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
    },
}
ESQUEMA["required"] = list(ESQUEMA["properties"])

PEDIDO = """Do not forecast. Fill in the form about this question.

1. applies: true only if the answer is fully determined by the daily market price of a listed asset, index, currency, commodity or cryptocurrency, or by a daily interest rate or spread, AND you know its exact ticker. False for company results, economic statistics, weekly or monthly series, policy rates set by a committee, or anything else. When in doubt, false.
2. If it applies:
- series: Yahoo Finance tickers (examples: ^GSPC, ^IXIC, ^DJI, ^VIX, NVDA, BZ=F, CL=F, GC=F, EURUSD=X, BTC-USD) or, for daily rates and spreads, FRED:SERIES (examples: FRED:DGS10, FRED:BAMLH0A0HYM2, FRED:MORTGAGE30US is weekly so it does not apply). Two tickers, in the order A minus B, only for "difference of returns". The unit must be the same as the question's.
- form: "ending value" is the value on one date; "maximum", "minimum" and "average" are over a window; "percent change" is from the last close before the window to its last day.
- start and end: first and last day of the window, YYYY-MM-DD. For "ending value" both are that date.
- intraday: true if intraday highs or lows count, false if only closing values count.
- For a yes/no question: side "above" if YES means the quantity ends at or over the threshold, "below" if at or under it; threshold is that number. A yes/no question about ever reaching a level is "maximum" with side "above", or "minimum" with side "below". Otherwise side "none" and threshold 0.
3. If it does not apply: form "none", series [], start and end "", side "none", threshold 0, intraday false.
4. searches: one to three short search queries (two to five words each, no dates) to find the same event on prediction market sites.
5. company and metric: only if the question is about the quarterly or annual results a company will report, and the company files with the US SEC, give its US ticker and the company-wide figure that helps most (a question about growth or margin still names the underlying figure). For the sales of one product or segment, choose revenue. Otherwise company "" and metric "none"."""


def triar(q, cfg, agora):
    return perguntar(f"{pedidos.ficha(q, agora)}\n\n{PEDIDO}", sistema=pedidos.SISTEMA,
                     modelo=cfg["modelo_triagem"], esquema=ESQUEMA, esforco="low", limite_s=240)
