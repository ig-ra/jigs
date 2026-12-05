"""hc runtime and private Herdr-app screen operations; no ticket policy."""
import json
import os
from pathlib import Path
import re
import subprocess

from comm_common import CommError, brief, address, endpoint


def _hc(args: list[str], scope: str, timeout: float | None = 45):
    try:
        p = subprocess.run(["hc", *args, "--json"], env={**os.environ, "HC_SOCKET": scope},
                           capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CommError(f"hc: {brief(str(e))}") from e
    if p.returncode:
        detail, kind = p.stderr or p.stdout or f"exit {p.returncode}", None
        try:
            error = json.loads(detail)["error"]
            kind, detail = error["kind"], error["message"]
        except (ValueError, KeyError, TypeError):
            pass
        raise CommError(f"hc: {brief(detail)}", 1 if kind in {"not_found", "blocked"} else 3, kind)
    return json.loads(p.stdout)


def _scope() -> str:
    scope = os.environ.get("HC_TERMINAL_SOCKET")
    if not scope or not Path(scope).is_absolute():
        raise CommError("run inside hc with HC_TERMINAL_SOCKET")
    return str(Path(scope).resolve())


def _resolve(to: str):
    scope, terminal = endpoint(to, "hc")
    native = _hc(["get", terminal], scope)
    if native["state"] != "live":
        raise CommError("address has no live terminal; inspect the saved session", 1)
    return scope, native


def _record(native, scope):
    status, fg = native.get("status") or {}, native.get("foreground") or {}
    program = Path((fg.get("argv") or [""])[0]).name
    app = status.get("app") or program
    return {"address": address("hc", scope, native["address"]),
            "name": native.get("labels", {}).get("comm.name", native.get("name")),
            "kind": {"codex": "codex", "claude-code": "claude", "claude": "claude"}.get(app),
            "status": status.get("state") or "unknown", "session": None,
            "cwd": fg.get("cwd") or native.get("cwd") or "/"}


def self_address():
    own = address("hc", _scope(), os.environ["HC_TERMINAL_ID"])
    _resolve(own)
    return own


def list_peers():
    own = self_address()
    scope, _ = endpoint(own, "hc")
    return [{**_record(n, scope), "current": address("hc", scope, n["address"]) == own}
            for n in _hc(["ls"], scope)["terminals"] if n["state"] == "live"]


def inspect(to, lines=80):
    scope, native = _resolve(to)
    record = _record(native, scope)
    try:
        screen = _hc(["read", native["address"], "--lines", str(lines)], scope)["text"]
    except CommError as e:
        return {**record, "screen": None, "context": None, "screen_error": str(e)}
    contexts = re.findall(r"Context ([0-9]+)% left", screen)
    return {**record, "screen": screen, "context": int(contexts[-1]) if contexts else None}
