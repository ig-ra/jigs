"""Leaf helpers shared by the concrete communication backends."""
import base64
import json
from pathlib import Path
import re

LOST_TERMINAL = "address has no unique live terminal; inspect the saved session"


class CommError(Exception):
    def __init__(self, message: str, code: int = 3, source_code: str | None = None):
        super().__init__(message)
        self.code = code
        self.source_code = source_code


def brief(text: str, limit: int = 300) -> str:
    clean = " ".join(re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text).split())
    return clean[:limit] + ("…" if len(clean) > limit else "")


def agent_flags(kind, model, effort, args):
    flags = ["--model", model] if model else []
    if effort:
        flags += ["--effort", effort] if kind == "claude" else ["-c", f'model_reasoning_effort="{effort}"']
    return [*flags, *args]


def address(backend: str, scope: str, terminal: str) -> str:
    payload = json.dumps([scope, terminal], separators=(",", ":")).encode()
    return backend + ":" + base64.urlsafe_b64encode(payload).decode()


def endpoint(address: str, expected: str) -> tuple[str, str]:
    try:
        backend, payload = address.split(":", 1)
        if backend != expected:
            raise CommError("unsupported address backend", 3)
        scope, terminal = json.loads(base64.b64decode(payload, altchars=b"-_", validate=True))
        if not all(isinstance(s, str) and s for s in (scope, terminal)) or not Path(scope).is_absolute():
            raise ValueError("invalid endpoint")
        return scope, terminal
    except (ValueError, TypeError) as e:
        raise CommError("invalid communication address", 2) from e
