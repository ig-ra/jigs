#!/usr/bin/env python3
"""Optional real conformance run: live_comm.py herdr|hc. Never run in CI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import comm

SCRIPTS = Path(__file__).resolve().parent
MODELS = {"codex": "gpt-6-luna", "claude": "haiku"}


class GuardStop(Exception):
    pass


def cases():
    rows = []
    for line in (SCRIPTS.parent / "references/conformance.md").read_text().splitlines():
        columns = [c.strip() for c in line.strip("|").split("|")]
        if len(columns) == 4 and columns[0].isdigit() and columns[1] == "LIVE":
            rows.append((int(columns[0]), columns[2]))
    return rows


def inputs(screen):
    # The last two rules enclose the live composer, including unsent suggestions.
    borders = list(re.finditer(r"(?m)^[ \t]*─+[ \t]*$", screen))
    if len(borders) >= 2:
        screen = screen[:borders[-2].start()]
    return re.findall(r"(?m)^❯[^\S\n]+(\S[^\n]*(?:\n {2}(?![⎿⏺❯])\S[^\n]*)*)", screen)


def matches_input(observed, expected):
    # Only rendered line breaks may replace spaces or split a word/path.
    pattern = r"\s*".join(re.escape(part.strip()) for part in observed.splitlines())
    return re.fullmatch(pattern, expected) is not None


def input_count(screen, message):
    return sum(matches_input(block, message) for block in inputs(screen))


def screen_text(record):
    return record.get("screen") or ""


def handoff_complete(screen, old_sentinel):
    # Claude redraws its native banner on clear without erasing hc's old text.
    screen = re.split(r"(?m)^[ \t]*▐▛███▛█[ \t]+Claude Code v\d[^\n]*", screen)[-1]
    prompts = inputs(screen)
    compact = re.sub(r"\s+", "", screen)
    return (len(prompts) >= 2 and all(matches_input(p, expected) for p, expected in zip(prompts, ("/clear", "/context")))
            and "ContextUsage" in compact.split("❯/context", 1)[-1]
            and old_sentinel not in compact)


def cli(*args):
    return [sys.executable, str(SCRIPTS / "comm.py"), *map(str, args)]


def refused(address):
    result = subprocess.run(cli("inspect", "--to", address), capture_output=True, text=True, timeout=15)
    return result.returncode == 1 and "no unique live terminal" in result.stderr


class Run:
    def __init__(self):
        self.owned, self.results = set(), {}
        self.folder, self.sender = None, None
        self.active, self.stage = 1, time.monotonic()

    def check(self, items, condition, evidence):
        if not condition:
            raise AssertionError(evidence)
        for item in items:
            self.results[item] = ("PASS", str(evidence))
        print(f"STAGE {items} {time.monotonic() - self.stage:.1f}s {evidence}", flush=True)
        self.stage = time.monotonic()

    def view(self, address):
        record = comm.inspect(address, lines=1000)
        screen = screen_text(record)
        if record["status"] == "blocked" or re.search(
                r"(?im)^\s*(?:[❯>]\s*)?(?:trust this folder\?|do you trust|do you want to (?:proceed|allow)|allow this)", screen):
            raise GuardStop(json.dumps(record))
        return record

    def until(self, address, condition, timeout=120):
        deadline = time.monotonic() + timeout
        while True:
            record = self.view(address)
            if condition(record):
                return record
            if time.monotonic() >= deadline:
                raise AssertionError("missing stimulus/evidence: " + json.dumps(record))
            time.sleep(1)

    def reserve(self):
        result = comm.reserve(self.folder)
        address = result["address"]
        self.owned.add(address)  # Before start: failures still belong to this run.
        if result["result"] != "RESERVED":
            raise GuardStop(str(result))
        return address, self.view(address)

    def start(self, address, kind, name, args):
        result = comm.start(address, name, kind=kind, model=MODELS[kind], effort="low", args=args)
        if result["result"] != "SPAWNED":
            self.view(address)
            raise GuardStop(str(result))
        record = self.until(address, lambda r: r["status"] in {"idle", "done"})
        print("STARTUP " + json.dumps({"requested": MODELS[kind], "observed": record}), flush=True)

    def begin_send(self, worker, brief, answer):
        self.sender = subprocess.Popen(cli("send", "--to", worker, brief, answer, "--timeout", "180"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)

    def exercise(self):
        caller, peers = comm.self_address(), comm.list_peers()
        current = [p["address"] for p in peers if p["current"]]
        self.check((1,), current == [caller], {"caller": caller, "current": current})
        root = SCRIPTS.parents[4] / "igr"
        root.mkdir(exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(prefix="comm-live-", dir=root)).resolve()
        nonce = self.folder.name
        print(f"FOLDER {self.folder}", flush=True)
        self.active = 6
        probe = subprocess.run(cli("spawn", "--cwd", self.folder, "--name", f"codex-{time.time_ns()}"),
                               capture_output=True, text=True, timeout=90)
        spawned = json.loads(probe.stdout or "{}")
        address = spawned.get("address")
        if address:
            self.owned.add(address)
        if probe.returncode:
            raise AssertionError(probe.stdout + probe.stderr)
        if not address:
            raise GuardStop("spawn returned no creation address: " + probe.stdout)
        record = self.view(address)
        self.check((6,), spawned["result"] == "SPAWNED" and record["kind"] == "codex"
                   and record["cwd"] == str(self.folder), record)
        self.active = 29
        closed = comm.close(address)
        self.check((29,), closed["result"] == "CLOSED" and refused(address), closed)
        self.owned.remove(address)

        self.active = 3
        worker, shell = self.reserve()
        self.start(worker, "codex", f"codex-{time.time_ns()}",
            ("--sandbox", "workspace-write", "--ask-for-approval", "on-request"))
        recipient, _ = self.reserve()
        code = (f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import comm; "
                f"comm.signal({recipient!r}, '/clear'); comm.signal({recipient!r}, '/context')")
        handoff = shlex.join([sys.executable, "-c", code])
        settings = {"permissions": {"allow": [f"Bash({handoff})"]}}
        self.start(recipient, "claude", f"comm-{time.time_ns()}", (
            "--setting-sources", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--tools", "Bash", "--permission-mode", "default", "--settings", json.dumps(settings),
            "--append-system-prompt", "Acknowledge evidence/ready notices briefly without tools. "
            "Only when explicitly instructed, run the supplied exact self-signal Bash command, then end your turn."))
        self.active = 2
        name = f"codex-{time.time_ns()}"
        labeled = comm.label("47", to=worker, name=name)
        inventory = {p["address"]: p for p in comm.list_peers()}
        records = {a: self.view(a) for a in (worker, recipient)}
        self.check((2,), labeled["result"] == "LABELED" and records[worker]["name"] == inventory[worker]["name"] == name, labeled)
        self.active = 3
        self.check((3,), shell["kind"] is None and shell["session"] is None and shell["cwd"] == str(self.folder)
                   and all(all(r[k] == inventory[a][k] for k in ("name", "kind", "cwd"))
                           and r["cwd"] == str(self.folder) for a, r in records.items())
                   and [p["address"] for p in inventory.values() if p["current"]] == [caller], records)

        self.active = 9
        question, reply, answer = [self.folder / p for p in ("question.md", "reply.md", "answer.json")]
        question_text = f"Which choice for {nonce}?"
        question.write_text(f"Ask exactly: {question_text}\nDo not write the answer file. End this turn and wait for my reply.")
        stopped = comm.send(worker, str(question), str(answer), timeout=120)
        screen = screen_text(self.view(worker))
        if not (stopped["result"] == "STOPPED"
                and re.sub(r"\s+", "", question_text) in re.sub(r"\s+", "", screen) and not answer.exists()):
            raise AssertionError(json.dumps({"send": stopped, "screen": screen, "answer_exists": answer.exists()}))
        reply.write_text(f'The choice is {nonce}. Write only JSON {{"reply":"{nonce}"}} to the answer file; stop.')
        ready = comm.send(worker, str(reply), str(answer), timeout=120)
        self.view(worker)
        self.check((8, 9), ready["result"] == "READY" and json.loads(answer.read_text()) == {"reply": nonce}, ready)

        self.active = 13
        evidence = self.folder / "evidence.txt"
        evidence.write_text(nonce)
        claims = [f"{nonce}-A", f"{nonce}-B"]
        messages = [f"evidence {c} in {evidence}" for c in claims]
        receipts = []
        for claim, message in zip(claims, messages):
            receipts.append(comm.notify(recipient, str(evidence), claim)["result"])
            self.until(recipient, lambda r: r["status"] in {"idle", "done"} and input_count(screen_text(r), message) > 0)
            if claim == claims[0]:
                receipts.append(comm.notify(recipient, str(evidence), claim)["result"])
        screen = screen_text(self.view(recipient))
        self.check((13,), receipts == ["SENT", "ALREADY_SENT", "SENT"]
                   and [input_count(screen, m) for m in messages] == [1, 1], {"receipts": receipts, "screen": screen})
        self.active = 22
        receipts = [comm.notify(recipient, str(answer))["result"], comm.notify(recipient, str(answer))["result"]]
        record = self.until(recipient, lambda r: r["status"] in {"idle", "done"}
                            and input_count(screen_text(r), f"{answer} ready") > 0)
        self.check((22,), receipts == ["SENT", "ALREADY_SENT"] and input_count(record["screen"], f"{answer} ready") == 1, record)

        self.active = 15
        comm.signal(recipient, f"Run exactly this Bash command once, then end your turn: {handoff}")
        self.check((15,), True, self.until(recipient, lambda r: handoff_complete(screen_text(r), claims[0])))

        self.active = 20
        held, release = self.folder / "holding", self.folder / "release"
        hold = (f"from pathlib import Path; import time; Path({str(held)!r}).touch(); deadline=time.monotonic()+120\n"
                f"while not Path({str(release)!r}).exists() and time.monotonic()<deadline: time.sleep(0.2)")
        brief = self.folder / "steer.md"
        steered = self.folder / "steer.json"
        brief.write_text(f"Run {shlex.join([sys.executable, '-c', hold])}. After it returns, write JSON "
                         '{"steer":"<the nonce from the STEER input received during this hold>"} to the answer, then stop.')
        self.begin_send(worker, brief, steered)
        self.until(worker, lambda r: held.exists() and r["status"] == "working")
        comm.signal(worker, f"STEER {nonce}-steer")
        release.touch()
        self.until(worker, lambda _: self.sender.poll() is not None, 180)
        out, err = self.sender.communicate()
        self.check((20,), self.sender.returncode == 0 and json.loads(out)["result"] == "READY"
                   and json.loads(steered.read_text()) == {"steer": f"{nonce}-steer"}, out + err)

        self.active = 30
        brief = self.folder / "loss.md"
        brief.write_text("Run sleep 120 before writing any answer. No callbacks.")
        self.begin_send(worker, brief, self.folder / "lost-answer.json")
        self.until(worker, lambda r: r["status"] == "working")
        comm.close(worker)
        out, err = self.sender.communicate(timeout=30)
        self.owned.remove(worker)
        self.check((30,), self.sender.returncode == 1 and "no unique live terminal" in out + err and refused(worker)
                   and {p["address"] for p in comm.list_peers() if p["cwd"] == str(self.folder)} == {recipient}, out + err)

    def cleanup(self):
        leftovers = []
        if self.sender is not None and self.sender.poll() is None:
            try:
                os.killpg(self.sender.pid, signal.SIGTERM)
                self.sender.communicate(timeout=5)
            except (OSError, subprocess.TimeoutExpired) as error:
                leftovers.append(f"owned send process {self.sender.pid}: {error}")
        try:
            live = {p["address"] for p in comm.list_peers()}
        except Exception as error:
            leftovers.append(f"inventory/ownership unavailable: {error}")
            live = self.owned
        for address in self.owned & live:
            try:
                comm.close(address)
            except Exception as error:
                leftovers.append(f"close {address}: {error}")
        try:
            remaining = [p for p in comm.list_peers() if p["address"] in self.owned or p["cwd"] == str(self.folder)]
            leftovers.extend(map(str, remaining))
        except Exception as error:
            leftovers.append(f"final inventory unavailable: {error}")
        if self.folder and not leftovers:
            try:
                shutil.rmtree(self.folder)
            except OSError as error:
                leftovers.append(f"remove {self.folder}: {error}")
        print("CLEANUP " + json.dumps({"leftovers": leftovers, "folder": str(self.folder),
                                      "removed": bool(self.folder and not self.folder.exists())}), flush=True)
        return leftovers


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    backend = "hc" if os.environ.get("HC_TERMINAL_ID") else "herdr"
    if args != [backend] or not comm.available():
        print("usage: live_comm.py herdr|hc; run inside the selected backend", file=sys.stderr)
        return 2
    started, run = time.monotonic(), Run()
    rows, leftovers = [], []
    try:
        rows = cases()
        if not rows:
            raise ValueError("no selected live cases")
        run.exercise()
    except (Exception, KeyboardInterrupt) as error:
        verdict = "GUARD STOP" if isinstance(error, GuardStop) else "FAIL"
        run.results[run.active] = (verdict, str(error) or type(error).__name__)
        print(f"{verdict} item={run.active}: {error}", flush=True)
    finally:
        try:
            leftovers = run.cleanup()
        except (Exception, KeyboardInterrupt) as error:
            leftovers = [f"cleanup unverified: {error}"]
            print("CLEANUP " + json.dumps(leftovers), flush=True)
    verdicts = []
    for item, sids in rows:
        verdict, detail = run.results.get(item, ("FAIL", "not reached; missing live evidence"))
        verdicts.append(verdict)
        print(f"ITEM {item:02} {verdict} [{sids}] {detail}", flush=True)
    print(f"TIME total={time.monotonic() - started:.1f}s REQUESTED_MODELS {json.dumps(MODELS)}", flush=True)
    return int(not rows or bool(leftovers) or any(v != "PASS" for v in verdicts))


if __name__ == "__main__":
    sys.exit(main())
