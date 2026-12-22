"""Chama o Claude pelo Claude Code, em modo não interativo.

O texto das páginas web e das perguntas não é de confiança. Por isso o Claude só
tem pesquisa e leitura web (sem consola nem ficheiros), corre numa pasta vazia e
nunca vê a chave da Metaculus.
"""
import json
import os
import subprocess
import tempfile

WEB = "WebSearch,WebFetch"


class LimiteAtingido(RuntimeError):
    """A subscrição chegou ao limite de utilização; tenta-se na execução seguinte."""


class ErroClaude(RuntimeError):
    pass


def _ambiente():
    manter = ("PATH", "HOME", "LANG", "TMPDIR", "HTTPS_PROXY", "NODE_EXTRA_CA_CERTS",
              "CLAUDE_CODE_OAUTH_TOKEN", "FALSO_CLAUDE")
    env = {k: os.environ[k] for k in manter if k in os.environ}
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


def _json_no_texto(t):
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        raise ErroClaude("resposta sem JSON")
    try:
        return json.loads(t[i:j + 1])
    except json.JSONDecodeError as e:
        raise ErroClaude(f"JSON inválido: {e}") from e


def perguntar(pedido, *, sistema, modelo, esquema=None, web=False, esforco="high",
              limite_s=900):
    ferr = WEB if web else ""
    cmd = ["claude", "-p", "--model", modelo, "--effort", esforco,
           "--output-format", "json", "--system-prompt", sistema,
           "--tools", ferr, "--setting-sources", "", "--strict-mcp-config",
           "--no-session-persistence"]
    if web:
        cmd += ["--allowedTools", ferr]
    if esquema:
        cmd += ["--json-schema", json.dumps(esquema)]
    with tempfile.TemporaryDirectory() as pasta:
        try:
            r = subprocess.run(cmd, input=pedido, capture_output=True, text=True,
                               cwd=pasta, env=_ambiente(), timeout=limite_s)
        except subprocess.TimeoutExpired as e:
            raise ErroClaude(f"o Claude demorou mais de {limite_s} s") from e
    try:
        d = json.loads(r.stdout)
    except json.JSONDecodeError:
        d = {"is_error": True, "result": (r.stdout + r.stderr)[-500:]}
    texto = str(d.get("result") or "")
    if r.returncode or d.get("is_error"):
        baixo = texto.lower()
        if any(s in baixo for s in ("usage limit", "rate limit", "hit your limit",
                                    "limit reached", "weekly limit", "session limit")):
            raise LimiteAtingido(texto[:200])
        raise ErroClaude(texto[:300] or f"código {r.returncode}: {r.stderr[-200:]}")
    if not esquema:
        if not texto.strip():
            raise ErroClaude("resposta vazia")
        return texto
    s = d.get("structured_output")
    return s if isinstance(s, dict) else _json_no_texto(texto)
