"""Cliente mínimo da API da Metaculus."""
import os
import time

import requests

API = "https://www.metaculus.com/api"
TIPOS = ("binary", "multiple_choice", "numeric", "discrete")


class ErroMetaculus(RuntimeError):
    def __init__(self, estado, texto):
        super().__init__(f"Metaculus respondeu {estado}: {texto[:300]}")
        self.estado = estado


class Metaculus:
    def __init__(self, token=None, base=API, pausa=2.0):
        token = token or os.environ["METACULUS_TOKEN"].strip()
        self.base, self.pausa = base, pausa
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Token {token}"

    def _pedir(self, metodo, caminho, tentativas=5, **kw):
        ultimo = None
        for i in range(tentativas):
            try:
                r = self.s.request(metodo, f"{self.base}{caminho}", timeout=60, **kw)
            except requests.RequestException as e:
                ultimo = e
            else:
                if r.ok:
                    return r.json() if r.content else {}
                ultimo = ErroMetaculus(r.status_code, r.text)
                # Erros do nosso lado não melhoram com repetição.
                if r.status_code < 500 and r.status_code != 429:
                    raise ultimo
            if i < tentativas - 1:
                time.sleep(self.pausa * 2**i)
        raise ultimo

    def abertas(self, torneio):
        """Lista de (post_id, pergunta) abertas num torneio."""
        saida, desvio = [], 0
        while True:
            d = self._pedir("GET", "/posts/", params={
                "limit": 50, "offset": desvio, "tournaments": [torneio],
                "statuses": "open", "forecast_type": ",".join(TIPOS),
                "include_description": "true",
            })
            res = d.get("results", [])
            for p in res:
                q = p.get("question")
                if q and q.get("status") == "open" and q.get("type") in TIPOS:
                    saida.append((p["id"], q))
            if not d.get("next") or not res:
                return saida
            desvio += 50

    def pergunta(self, post_id):
        return self._pedir("GET", f"/posts/{post_id}/")["question"]

    @staticmethod
    def ja_prevista(q):
        return bool(((q.get("my_forecasts") or {}).get("latest") or {}).get("forecast_values"))

    def prever(self, question_id, *, binaria=None, opcoes=None, cdf=None):
        self._pedir("POST", "/questions/forecast/", json=[{
            "question": question_id, "source": "api",
            "probability_yes": binaria,
            "probability_yes_per_category": opcoes,
            "continuous_cdf": cdf,
        }])

    def comentar(self, post_id, texto):
        self._pedir("POST", "/comments/create/", json={
            "text": texto, "parent": None, "included_forecast": True,
            "is_private": True, "on_post": post_id,
        })
