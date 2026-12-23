"""Cliente mínimo da API da Metaculus."""
import os
import time
from datetime import datetime, timezone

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

    @staticmethod
    def _do_grupo(post):
        """Perguntas de um grupo, cada uma com o contexto comum que lhe faltar."""
        g = post.get("group_of_questions") or {}
        for q in g.get("questions") or []:
            t = q.get("title") or ""
            if post.get("title") and post["title"] not in t:
                t = f"{post['title']} ({q.get('label') or t})"
            yield {**q, "title": t,
                   **{k: q.get(k) or g.get(k) or "" for k in
                      ("resolution_criteria", "fine_print", "description")}}

    def abertas(self, torneio, grupos=False):
        """Lista de (post_id, pergunta) abertas num torneio."""
        saida, desvio = [], 0
        filtro = {} if grupos else {"forecast_type": ",".join(TIPOS)}
        while True:
            d = self._pedir("GET", "/posts/", params={
                "limit": 50, "offset": desvio, "tournaments": [torneio],
                "statuses": "open", "include_description": "true", **filtro,
            })
            res = d.get("results", [])
            for p in res:
                qs = [p["question"]] if p.get("question") else (
                    self._do_grupo(p) if grupos else [])
                saida += [(p["id"], q) for q in qs
                          if q.get("status") == "open" and q.get("type") in TIPOS]
            if not d.get("next") or not res:
                return saida
            desvio += 50

    def pergunta(self, post_id, question_id=None):
        p = self._pedir("GET", f"/posts/{post_id}/")
        if p.get("question"):
            return p["question"]
        return next(q for q in self._do_grupo(p) if q["id"] == question_id)

    @staticmethod
    def ja_prevista(q):
        return bool(((q.get("my_forecasts") or {}).get("latest") or {}).get("forecast_values"))

    @staticmethod
    def quando_prevista(q):
        """Hora da última previsão, ou None."""
        t = ((q.get("my_forecasts") or {}).get("latest") or {}).get("start_time")
        if t is None:
            return None
        if isinstance(t, (int, float)):
            return datetime.fromtimestamp(t, timezone.utc)
        return datetime.fromisoformat(t.replace("Z", "+00:00"))

    def prever(self, question_id, *, binaria=None, opcoes=None, cdf=None):
        self._pedir("POST", "/questions/forecast/", json=[{
            "question": question_id, "source": "api",
            "probability_yes": binaria,
            "probability_yes_per_category": opcoes,
            "continuous_cdf": cdf,
        }])

    def comentar(self, post_id, texto, com_previsao=True):
        self._pedir("POST", "/comments/create/", json={
            "text": texto, "parent": None, "included_forecast": com_previsao,
            "is_private": True, "on_post": post_id,
        })
