#!/usr/bin/env python3
"""Explicit-address communication. Herdr and hc; standard library, JSON stdout.

Exit: 0 success/observation, 1 stopped/refused, 2 usage, 3 setup/backend,
124 timeout. Session controls are recipes in references/communication.md.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterator

JSON = dict[str, Any]
IDLE_GRACE = 30

# tk loads this file by path; canonical and symlink entries need the same siblings.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from comm_common import CommError, brief, address as encode_address, endpoint as decode_address
import comm_hc


def _herdr(args: list[str], scope: str | None = None, timeout: float = 45,
           text: bool = False) -> Any:
    env = {**os.environ, "HERDR_ENV": "1", "HERDR_SOCKET_PATH": scope or _scope()}
    try:
        p = subprocess.run(["herdr", *args], env=env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CommError(f"herdr: {brief(str(e))}") from e
    if p.returncode:
        detail, source_code = p.stderr or p.stdout or f"exit {p.returncode}", None
        try:
            error = json.loads(detail).get("error")
            if isinstance(error, dict):
                source_code = error.get("code")
                detail = f"{source_code or 'error'}: {error.get('message', '')}"
        except (ValueError, AttributeError):
            pass
        raise CommError(f"herdr: {brief(detail)}", source_code=source_code)
    return p.stdout.rstrip() if text else json.loads(p.stdout)["result"]


def available() -> bool:
    return bool(os.environ.get("HC_TERMINAL_ID")) or os.environ.get("HERDR_ENV") == "1"


def _scope() -> str:
    if not available() or not os.environ.get("HERDR_SOCKET_PATH"):
        raise CommError("run inside Herdr with HERDR_SOCKET_PATH")
    return str(Path(os.environ["HERDR_SOCKET_PATH"]).resolve())


def _address(scope: str, terminal: str) -> str:
    return encode_address("herdr", scope, terminal)


def _endpoint(address: str) -> tuple[str, str]:
    return decode_address(address, "herdr")


def _resolve(address: str) -> tuple[str, JSON]:
    scope, terminal = _endpoint(address)
    panes = [p for p in _herdr(["pane", "list"], scope)["panes"] if p["terminal_id"] == terminal]
    if len(panes) != 1:
        raise CommError("address has no unique live terminal; inspect the saved session", 1)
    return scope, panes[0]


def _record(pane: JSON, scope: str) -> JSON:
    return {"address": _address(scope, pane["terminal_id"]), "name": pane.get("name"),
            "kind": pane.get("agent"), "status": pane.get("agent_status") or "unknown",
            "session": (pane.get("agent_session") or {}).get("value"),
            "cwd": pane.get("foreground_cwd") or pane.get("cwd") or "/"}


def self_address() -> str:
    if os.environ.get("HC_TERMINAL_ID"):
        return comm_hc.self_address()
    scope = _scope()
    pane = _herdr(["pane", "current", "--current"], scope)["pane"]
    return _address(scope, pane["terminal_id"])


def _names(scope: str) -> dict[str, str | None]:
    return {a["terminal_id"]: a.get("name") for a in _herdr(["agent", "list"], scope)["agents"]}


def list_peers() -> list[JSON]:
    if os.environ.get("HC_TERMINAL_ID"):
        return comm_hc.list_peers()
    if not available():
        return []
    scope = _scope()
    own = self_address()
    names = _names(scope)
    return [{**_record({**p, "name": names.get(p["terminal_id"])}, scope),
             "current": _address(scope, p["terminal_id"]) == own}
            for p in _herdr(["pane", "list"], scope)["panes"]]


def label(value: str, to: str | None = None, name: str | None = None) -> JSON:
    to = to or self_address()
    if to.startswith("hc:"):
        return comm_hc.label(value, to, name)
    scope, pane = _resolve(to)
    tab = _herdr(["tab", "get", pane["tab_id"]], scope)["tab"].get("label") or ""
    if not tab or tab.isdigit():  # empty, Herdr's default number or a ticket number; keep a human's label
        _herdr(["tab", "rename", pane["tab_id"], value], scope)
        tab = value
    if name is not None:
        _herdr(["agent", "rename", pane["pane_id"], name], scope)
    return {"result": "LABELED", "address": _address(scope, pane["terminal_id"]), "tab": tab}


def reserve(cwd: Path, placement: str = "right") -> JSON:
    """Reserve a shell/address before constructing address-specific launch rules."""
    cwd = cwd.resolve()
    if not cwd.is_dir() or placement not in {"right", "down"}:
        raise CommError("reserve needs an existing directory and right/down placement", 2)
    if os.environ.get("HC_TERMINAL_ID"):
        return comm_hc.reserve(cwd, placement)
    scope, caller = _resolve(self_address())
    pane = _herdr(["pane", "split", "--pane", caller["pane_id"], "--direction", placement,
                   "--cwd", str(cwd), "--no-focus"], scope)["pane"]
    return {"result": "RESERVED", **_record(pane, scope)}


def start(to: str, name: str, *, kind: str = "codex", model: str | None = None,
          effort: str | None = None, args: tuple[str, ...] = ()) -> JSON:
    """Start a reserved pane for public spawn or the live conformance run."""
    if kind not in {"codex", "claude"} or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name):
        raise CommError("start needs a supported kind and valid agent name", 2)
    if to.startswith("hc:"):
        return comm_hc.start(to, name, kind=kind, model=model, effort=effort, args=args)
    scope, pane = _resolve(to)
    native = ["--model", model] if model else []
    if effort:
        native += ["--effort", effort] if kind == "claude" else ["-c", f'model_reasoning_effort="{effort}"']
    native += list(args)
    command = ["agent", "start", name, "--kind", kind, "--pane", pane["pane_id"]]
    command += ["--", *native] if native else []
    deadline = time.monotonic() + 10
    while True:
        try:
            agent = _herdr(command, scope)["agent"]
            break
        except CommError as e:
            # Only the pre-launch eligibility refusal is safe to repeat.
            if e.source_code == "agent_pane_busy":
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(0.2, remaining))
                if time.monotonic() >= deadline:
                    raise
                continue
            if e.source_code != "agent_not_ready":
                raise
            _, pane = _resolve(_address(scope, pane["terminal_id"]))
            return {"result": "STOPPED", "reason": str(e), **_record(pane, scope)}
    return {"result": "SPAWNED", **_record({**pane, **agent}, scope)}


def spawn(cwd: Path, name: str, placement: str = "right") -> JSON:
    if not re.fullmatch(r"codex-[0-9]+", name):
        raise CommError("spawn needs a codex-<N> name", 2)
    reserved = reserve(cwd, placement)
    return start(reserved["address"], name) if reserved["result"] == "RESERVED" else reserved


def close(to: str) -> JSON:
    if to.startswith("hc:"):
        return comm_hc.close(to)
    scope, pane = _resolve(to)
    _herdr(["pane", "close", pane["pane_id"]], scope)
    return {"result": "CLOSED", "address": to}


def inspect(to: str, lines: int = 80) -> JSON:
    if to.startswith("hc:"):
        return comm_hc.inspect(to, lines)
    scope, pane = _resolve(to)
    pane = {**pane, "name": _names(scope).get(pane["terminal_id"])}
    source = "visible" if pane.get("agent_status") == "blocked" else "recent-unwrapped"
    try:
        screen = _herdr(["pane", "read", pane["pane_id"], "--source", source,
                         "--lines", str(lines)], scope, text=True)
        if not screen and source != "visible":
            screen = _herdr(["pane", "read", pane["pane_id"], "--source", "visible",
                             "--lines", str(lines)], scope, text=True)
    except CommError as e:
        return {**_record(pane, scope), "screen": None, "context": None,
                "screen_error": str(e)}
    contexts = re.findall(r"Context ([0-9]+)% left", screen)
    return {**_record(pane, scope), "screen": screen,
            "context": int(contexts[-1]) if contexts else None}


def signal(to: str, message: str) -> JSON:
    if to.startswith("hc:"):
        return comm_hc.signal(to, message)
    scope, pane = _resolve(to)
    command = ["agent", "prompt"] if pane.get("agent") else ["pane", "run"]
    _herdr([*command, pane["pane_id"], message], scope)
    return {"result": "SUBMITTED", "address": to}


def wait(to: str, timeout: float = 1800) -> JSON:
    if to.startswith("hc:"):
        return comm_hc.wait(to, timeout)
    scope, pane = _resolve(to)
    try:
        agent = _herdr(["agent", "wait", pane["pane_id"], "--timeout", str(int(timeout * 1000))],
                       scope, timeout=timeout + 2)["agent"]
    except CommError as e:
        if e.source_code != "timeout":
            raise
        return {"result": "TIMEOUT"}
    return {"result": "STOPPED" if agent["agent_status"] == "blocked" else "OBSERVED",
            **_record({**pane, **agent}, scope)}


def answer(to: str, text: str) -> JSON:
    if to.startswith("hc:"):
        return comm_hc.answer(to, text)
    scope, pane = _resolve(to)
    if pane.get("agent_status") not in ("blocked", "idle"):
        raise CommError("recipient is not blocked or idle; inspect first", 1)
    _herdr(["pane", "send-text", pane["pane_id"], text], scope)
    _herdr(["pane", "send-keys", pane["pane_id"], "enter"], scope)
    return {"result": "SUBMITTED", "address": to}


def file_body(path: str) -> str:
    body = Path(path).read_text()
    if not body.strip():
        raise CommError(f"empty file: {path}", 2)
    return body


def temp_root() -> Path:
    return Path(os.environ.get("TMPDIR") or "/tmp") / "igr-ticket"


@contextmanager
def locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def atomic_json(path: Path, value: Any) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".tk-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def notify(to: str, file: str, claim: str | None = None) -> JSON:
    path = Path(file).resolve()
    body = file_body(str(path))
    message = f"evidence {claim} in {path}" if claim is not None else f"{path} ready"
    receipts = temp_root() / "ping-receipts.json"
    with locked(receipts.with_suffix(".lock")):
        if to.startswith("hc:"):
            scope, native = comm_hc._resolve(to)
            record = comm_hc._record(native, scope)
            kind, state = record["kind"], record["status"]
            identity = ["hc", scope, native["address"], record["session"]]
        else:
            scope, pane = _resolve(to)
            agent = _herdr(["agent", "get", pane["pane_id"]], scope)["agent"]
            kind, state = agent.get("agent"), agent["agent_status"]
            identity = [scope, agent["pane_id"], agent.get("agent_session")]
        if kind != "claude":
            raise CommError("notify recipient is not Claude", 1)
        digest = hashlib.sha256(json.dumps([str(path), body, identity, message]).encode()).hexdigest()
        saved = json.loads(receipts.read_text()) if receipts.exists() else {}
        if digest in saved:
            return {"result": "ALREADY_SENT", "file": str(path)}
        if state == "blocked":
            return {"result": "STOPPED", "reason": "blocked"}
        if to.startswith("hc:"):
            comm_hc._send(to, message)
        else:
            _herdr(["agent", "prompt", agent["pane_id"], message], scope)
        saved[digest] = time.time()
        atomic_json(receipts, saved)
    return {"result": "SENT", "file": str(path), "to": to}


def fingerprint(path: Path) -> tuple[int, int, str] | None:
    if not path.exists():
        return None
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, hashlib.sha256(path.read_bytes()).hexdigest()


def send(to: str, brief: str, answer: str, timeout: float = 1800, interval: float = 2) -> JSON:
    source, answer = Path(brief).resolve(), Path(answer).resolve()
    file_body(str(source))
    before = fingerprint(answer)
    deadline = time.monotonic() + timeout
    try:
        if to.startswith("hc:"):
            comm_hc._send(to, f"Read and follow {source}; write your answer to {answer}", wait_timeout=timeout)
        else:
            scope, pane = _resolve(to)
            _herdr(["agent", "prompt", pane["pane_id"],
                   f"Read and follow {source}; write your answer to {answer}",
                   "--wait", "--timeout", str(max(1, int(min(timeout, 10) * 1000)))],
                   scope, timeout=min(timeout, 10) + 2)
    except CommError as e:
        # A settled-state timeout can follow successful delivery. Never send twice.
        if e.source_code != "timeout":
            return {"result": "STOPPED", "reason": str(e)}
    stopped = 0
    idle_since = None
    while True:
        try:
            if to.startswith("hc:"):
                scope, native = comm_hc._resolve(to)
                state = comm_hc._record(native, scope)["status"]
            else:
                scope, pane = _resolve(to)
                agent = _herdr(["agent", "get", pane["pane_id"]], scope)["agent"]
                state = agent["agent_status"]
        except CommError as e:
            return {"result": "STOPPED", "reason": str(e)}
        if state == "blocked":
            return {"result": "STOPPED", "reason": "blocked"}
        now = time.monotonic()
        stopped = stopped + 1 if state in {"idle", "done"} else 0
        idle_since = (idle_since if idle_since is not None else now) if stopped else None
        if stopped >= 2:
            fresh = fingerprint(answer)
            ready = fresh is not None and fresh != before and fresh[1] > 0
            if ready:
                return {"result": "READY", "file": str(answer)}
            if now - idle_since >= IDLE_GRACE:
                return {"result": "STOPPED", "file": str(answer)}
        left = deadline - now
        if left <= 0:
            return {"result": "TIMEOUT"}
        time.sleep(min(interval, left))


def positive(value: str) -> float:
    number = float(value)
    if not 0 < number < float("inf"):
        raise argparse.ArgumentTypeError("must be positive and finite")
    return number


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("self").set_defaults(func=lambda: {"address": self_address()})
    sub.add_parser("list").set_defaults(func=lambda: {"peers": list_peers()})
    cmd = sub.add_parser("label")
    cmd.add_argument("value")
    cmd.add_argument("--name")
    cmd.add_argument("--to")
    cmd.set_defaults(func=label)
    cmd = sub.add_parser("spawn")
    cmd.add_argument("--cwd", type=Path, required=True)
    cmd.add_argument("--name", required=True)
    cmd.add_argument("--placement", choices=("right", "down"), default="right")
    cmd.set_defaults(func=spawn)
    for action, fn in (("close", close), ("inspect", inspect), ("signal", signal),
                       ("wait", wait), ("answer", answer), ("send", send), ("notify", notify)):
        cmd = sub.add_parser(action)
        cmd.add_argument("--to", required=True)
        if action == "inspect":
            cmd.add_argument("--lines", type=int, default=80)
        elif action in {"signal", "answer"}:
            cmd.add_argument("message" if action == "signal" else "text")
        elif action == "send":
            cmd.add_argument("brief")
            cmd.add_argument("answer")
        elif action == "notify":
            kinds = cmd.add_subparsers(dest="kind", required=True)
            for kind in ("ready", "evidence"):
                kind_cmd = kinds.add_parser(kind)
                if kind == "evidence":
                    kind_cmd.add_argument("claim")
                kind_cmd.add_argument("file")
        if action in {"send", "wait"}:
            cmd.add_argument("--timeout", type=positive, default=1800)
        if action == "send":
            cmd.add_argument("--interval", type=positive, default=2)
        cmd.set_defaults(func=fn)
    return p


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    values = {k: v for k, v in vars(a).items() if k not in {"command", "func", "kind"}}
    try:
        result = a.func(**values)
        print(json.dumps(result, separators=(",", ":")), flush=True)
        return {"STOPPED": 1, "TIMEOUT": 124}.get(result.get("result"), 0)
    except Exception as e:
        code = e.code if isinstance(e, CommError) else 3
        print(json.dumps({"result": "ERROR", "message": str(e), "code": code}), file=sys.stderr)
        return code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
