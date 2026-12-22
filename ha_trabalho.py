"""Verificação rápida, sem instalar nada: há perguntas abertas por prever?

Poupa minutos do GitHub: na maior parte das horas não há nada a fazer.
"""
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path


def ha():
    cfg = json.loads(Path(__file__).with_name("config.json").read_text())
    if not cfg["ativo"]:
        print("O bot está desligado (config.json).")
        return False
    if not (os.environ.get("METACULUS_TOKEN") and os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")):
        print("::warning::Faltam as chaves METACULUS_TOKEN ou CLAUDE_CODE_OAUTH_TOKEN.")
        return False
    if cfg["ciclo_minutos"] and os.environ.get("REPO_PUBLICO") == "sim":
        return True  # em ciclo contínuo é o próprio bot que vai espreitando
    for t in cfg["torneios"]:
        q = urllib.parse.urlencode({"limit": 50, "tournaments": t["id"], "statuses": "open"})
        r = urllib.request.Request(f"https://www.metaculus.com/api/posts/?{q}", headers={
            "Authorization": f"Token {os.environ['METACULUS_TOKEN'].strip()}",
            "User-Agent": "previsor"})
        try:
            with urllib.request.urlopen(r, timeout=60) as f:
                posts = json.load(f)["results"]
        except Exception as e:
            print(f"::warning::{t['id']}: {e}")
            continue
        for p in posts:
            m = (p.get("question") or {}).get("my_forecasts") or {}
            if p.get("question") and not m.get("latest"):
                return True
    return False


if __name__ == "__main__":
    r = "sim" if ha() else "nao"
    print("Há perguntas por prever:", r)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"trabalho={r}\n")
