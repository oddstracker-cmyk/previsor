"""Chama o Claude pelo Claude Code, em modo não interativo.

O texto das páginas web e das perguntas não é de confiança. Por isso o Claude só
tem pesquisa e leitura web (sem consola nem ficheiros), corre numa pasta vazia e
nunca vê a chave da Metaculus.
"""
import json
import os
import re
import subprocess
import tempfile
import threading

WEB = "WebSearch,WebFetch"
GASTO = {"chamadas": 0, "usd": 0.0}  # equivalente em preço de tabela; a subscrição não o cobra
_tranca = threading.Lock()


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


class LimiteDeModelo(RuntimeError):
    """Esgotou-se só esta família de modelos; as outras continuam disponíveis."""


RECURSO = {"opus": "sonnet", "sonnet": "opus"}


def perguntar(pedido, *, modelo, **kw):
    """Pergunta ao modelo pedido; se só essa família estiver esgotada, usa a outra."""
    try:
        return _perguntar(pedido, modelo=modelo, **kw)
    except LimiteDeModelo as e:
        outro = RECURSO.get(modelo)
        if not outro:
            raise LimiteAtingido(str(e)) from e
        print(f"::warning::limite do {modelo}; continua com o {outro}", flush=True)
        try:
            return _perguntar(pedido, modelo=outro, **kw)
        except LimiteDeModelo as e2:
            raise LimiteAtingido(str(e2)) from e2


def _limite(texto):
    """Classe de erro a levantar se a mensagem for de limite de utilização; None se não for."""
    if re.search(r"hit your (opus|sonnet|haiku|fable) limit|(opus|sonnet|haiku|fable) (weekly )?limit reached",
                 texto, re.I):
        return LimiteDeModelo
    if re.search(r"hit your .{0,20}limit|(usage|rate|weekly|session|5-hour|spend) limit|limit reached|out of .{0,20}usage",
                 texto, re.I):
        return LimiteAtingido
    return None


def _perguntar(pedido, *, sistema, modelo, esquema=None, web=False, esforco="high",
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
    with _tranca:
        GASTO["chamadas"] += 1
        GASTO["usd"] += float(d.get("total_cost_usd") or 0)
    texto = str(d.get("result") or "")
    if r.returncode or d.get("is_error"):
        if tipo := _limite(texto):
            raise tipo(texto[:200])
        raise ErroClaude(texto[:300] or f"código {r.returncode}: {r.stderr[-200:]}")
    if not esquema:
        if not texto.strip():
            raise ErroClaude("resposta vazia")
        return texto
    s = d.get("structured_output")
    return s if isinstance(s, dict) else _json_no_texto(texto)
