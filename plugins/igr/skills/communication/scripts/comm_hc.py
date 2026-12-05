"""hc runtime and private Herdr-app screen operations; no ticket policy."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess

from comm_common import CommError, brief, agent_flags, address, endpoint


def _hc(args: list[str], scope: str, timeout: float | None = 45):
    try:
        p = subprocess.run(["hc", args[0], "--json", *args[1:]], env={**os.environ, "HC_SOCKET": scope},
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
    lost = "address has no unique live terminal; inspect the saved session"
    try:
        native = _hc(["get", terminal], scope)
    except CommError as e:
        if e.source_code != "not_found":
            raise
        raise CommError(lost, 1, e.source_code) from e
    if native["state"] != "live":
        raise CommError(lost, 1)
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


def _self():
    return _resolve(address("hc", _scope(), os.environ["HC_TERMINAL_ID"]))


def self_address():
    scope, native = _self()
    return address("hc", scope, native["address"])


def list_peers():
    own = self_address()
    scope, _ = endpoint(own, "hc")
    # CLI ls rows are summaries; get supplies comm.name, status and foreground cwd.
    natives = (_hc(["get", n["address"]], scope) for n in _hc(["ls"], scope)["terminals"])
    return [{**_record(n, scope), "current": address("hc", scope, n["address"]) == own}
            for n in natives if n["state"] == "live"]


def inspect(to, lines=80):
    scope, native = _resolve(to)
    record = _record(native, scope)
    try:
        screen = _hc(["read", native["address"], "--lines", str(lines)], scope)["text"]
    except CommError as e:
        return {**record, "screen": None, "context": None, "screen_error": str(e)}
    contexts = re.findall(r"Context ([0-9]+)% left", screen)
    return {**record, "screen": screen, "context": int(contexts[-1]) if contexts else None}


def _app(args, scope):
    try:
        p = subprocess.run(["herdr-app", *args], env={**os.environ, "HC_SOCKET": scope},
                           capture_output=True, text=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CommError(f"herdr-app: {brief(str(e))}") from e
    if p.returncode:
        raise CommError(f"herdr-app: {brief(p.stderr or p.stdout)}")
    return json.loads(p.stdout)


def _views(scope):
    try:
        spaces = _app(["ls"], scope)["spaces"]
    except CommError as e:
        raise CommError(f"Herdr app window not open; open it and retry ({e})") from e
    return [(tab, view) for space in spaces for tab in space["tabs"] for view in tab["terminals"]]


def _view(views, terminal):
    matches = [(tab, view) for tab, view in views if view["terminal"] == terminal]
    if len(matches) != 1:
        raise CommError("terminal has no unique Herdr app pane", 1)
    return matches[0]


def label(value, to, name=None):
    scope, native = _resolve(to)
    tab, _ = _view(_views(scope), native["address"])
    shown = tab.get("name") or ""
    if not shown or shown.isdigit():
        _app(["do", "tab.rename", "--id", tab["id"], "--name", value], scope)
        shown = value
    if name is not None:
        _hc(["label", native["address"], f"comm.name={name}"], scope)
    return {"result": "LABELED", "address": to, "tab": shown}


def _split(scope, lead, placement, argv):
    return _app(["do", "pane.split", "--direction", placement, "--pane", lead,
                 "--argv", json.dumps(argv)], scope)


def reserve(cwd, placement):
    scope, caller = _self()
    _, lead = _view(_views(scope), caller["address"])
    previous = _app(["status"], scope)["focused_pane"]
    if not previous:
        raise CommError("Herdr app has no focused pane to restore", 1)
    argv = ["/bin/sh", "-c", 'cd "$1" && shift && exec "$@"', "sh", str(cwd),
            "env", "-u", "ENV", "/bin/sh", "-i"]
    created = None
    try:
        try:
            created = _split(scope, lead["pane"], placement, argv)
            _hc(["keep", created["terminal"], "--off"], scope)
        finally:
            _app(["do", "pane.focus", "--pane", previous], scope)
        to = address("hc", scope, created["terminal"])
        _, native = _resolve(to)
        return {"result": "RESERVED", **_record(native, scope)}
    except CommError as e:
        if created is None:
            raise
        return {"result": "STOPPED", "reason": str(e),
                "address": address("hc", scope, created["terminal"])}


def start(to, name, *, kind, model, effort, args):
    argv = [kind, "--no-daemon"] if kind == "codex" else [kind]
    argv += agent_flags(kind, model, effort, args)
    try:
        scope, native = _resolve(to)
        _hc(["label", native["address"], f"comm.name={name}"], scope)
        _send(to, "exec " + shlex.join(argv))
        observed = _hc(["wait", native["address"], "--timeout", "45"], scope, timeout=47)
        _, native = _resolve(to)
        record = _record(native, scope)
        if observed["reason"] == "timeout" or record["status"] not in {"idle", "done"} or record["kind"] != kind:
            return {"result": "STOPPED", "reason": "agent not ready; inspect the same worker", **record}
        return {"result": "SPAWNED", **record}
    except CommError as e:
        return {"result": "STOPPED", "reason": str(e), "address": to}


def close(to):
    scope, terminal = endpoint(to, "hc")
    native = _hc(["get", terminal], scope)
    if native["state"] == "live":
        _hc(["kill", terminal], scope)
    _hc(["rm", terminal], scope)
    return {"result": "CLOSED", "address": to}


def _send(to, message, wait_timeout=None, force=False):
    scope, native = _resolve(to)
    if force and _record(native, scope)["status"] not in {"blocked", "idle"}:
        raise CommError("recipient is not blocked or idle; inspect first", 1)
    options = ["--force"] if force else []
    if wait_timeout is not None:
        options += ["--wait", "--timeout", str(min(wait_timeout, 10))]
    # The person's draft hold precedes the native post-delivery timeout. Do not
    # impose a subprocess deadline that can expire while delivery is still held.
    return _hc(["send", *options, "--", native["address"], message], scope, timeout=None)


def signal(to, message):
    _send(to, message)
    return {"result": "SUBMITTED", "address": to}


def wait(to, timeout):
    scope, native = _resolve(to)
    observed = _hc(["wait", native["address"], "--timeout", str(timeout)], scope, timeout=timeout + 2)
    if observed["reason"] == "timeout":
        return {"result": "TIMEOUT"}
    _, native = _resolve(to)
    record = _record(native, scope)
    return {"result": "STOPPED" if record["status"] == "blocked" else "OBSERVED", **record}


def answer(to, text):
    _send(to, text, force=True)
    return {"result": "SUBMITTED", "address": to}
