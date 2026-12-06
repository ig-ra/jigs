"""Communication regressions; synthetic fixtures, no live Herdr calls.

Run: python3 -B -m unittest discover -s plugins/igr/skills/communication/scripts -p test_comm.py
"""
from contextlib import contextmanager
import importlib.util
import io
import json
import os
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


def setUpModule():
    identity = patch.dict(os.environ, {"HC_TERMINAL_ID": ""})
    identity.start()
    unittest.addModuleCleanup(identity.stop)


SPEC = importlib.util.spec_from_file_location("comm", Path(__file__).with_name("comm.py"))
comm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(comm)
SCOPE = "/synthetic/herdr.sock"
TARGET = comm._address(SCOPE, "term-worker")
PANE = {"pane_id": "w1:p2", "terminal_id": "term-worker"}

HC_SCOPE = "/synthetic/hc.sock"
HC_TARGET = comm.encode_address("hc", HC_SCOPE, "t2")
NATIVE = {"address": "t2", "state": "live", "name": "original", "labels": {"comm.name": "codex-45"},
          "status": {"app": "codex", "state": "working"}, "cwd": "/old",
          "foreground": {"cwd": "/ticket", "argv": ["codex", "--no-daemon"]}}

APP_VIEWS = {"spaces": [{"tabs": [{"id": "tab", "name": "notes", "terminals": [
    {"terminal": "t2", "pane": "lead"}, {"terminal": "t9", "pane": "last"}]}]}]}


class FakeClock:
    def __init__(self):
        self.now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@contextmanager
def clock():
    fake = FakeClock()
    with patch.object(comm.time, "monotonic", fake.monotonic), patch.object(comm.time, "sleep", fake.sleep):
        yield fake


class CommunicationTests(unittest.TestCase):
    def test_spawn_waits_only_for_native_pane_busy_and_keeps_one_pane(self):
        busy = comm.CommError("herdr: agent_pane_busy: not an available shell", source_code="agent_pane_busy")
        blocked = comm.CommError("herdr: agent_not_ready: startup blocked", source_code="agent_not_ready")
        timeout = comm.CommError("herdr: timeout", source_code="timeout")
        for outcome in ("ready", "blocked", "timeout", "local timeout", "expired"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as folder, clock() as timer:
                starts = []
                def respond(command, *args, **kwargs):
                    if command[:2] == ["pane", "split"]:
                        return {"pane": PANE}
                    self.assertEqual(command, ["agent", "start", "codex-48", "--kind", "codex", "--pane", PANE["pane_id"]])
                    starts.append(timer.now)
                    if len(starts) <= 2 or outcome == "expired":
                        raise busy
                    if outcome == "blocked":
                        raise blocked
                    if outcome == "timeout":
                        raise timeout
                    if outcome == "local timeout":
                        raise comm.CommError("local subprocess timed out")
                    return {"agent": {"agent": "codex"}}
                with patch.object(comm, "self_address", return_value=TARGET), \
                        patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                        patch.object(comm, "_herdr", side_effect=respond) as api:
                    if outcome in ("expired", "timeout", "local timeout"):
                        with self.assertRaises(comm.CommError) as caught:
                            comm.spawn(Path(folder), "codex-48")
                        if outcome == "expired":
                            self.assertIs(caught.exception, busy)
                            self.assertEqual(timer.now, 10)
                            self.assertLess(starts[-1], 10)
                        elif outcome == "timeout":
                            self.assertIs(caught.exception, timeout)
                        else:
                            self.assertIn("local subprocess timed out", str(caught.exception))
                    else:
                        result = comm.spawn(Path(folder), "codex-48")
                        self.assertEqual(result["result"], "SPAWNED" if outcome == "ready" else "STOPPED")
                        self.assertEqual(result["address"], TARGET)
                    self.assertEqual(sum(c.args[0][:2] == ["pane", "split"] for c in api.call_args_list), 1)
                    self.assertGreater(starts[1], starts[0])
                    if outcome != "expired":
                        self.assertEqual(len(starts), 3)

    def test_label_keeps_a_human_tab_label_and_names_the_callers_agent(self):
        for current, shown in (("3", "7"), ("my notes", "my notes")):
            with self.subTest(current=current), \
                    patch.object(comm, "self_address", return_value=TARGET), \
                    patch.object(comm, "_resolve", return_value=(SCOPE, {**PANE, "tab_id": "w1:t1"})), \
                    patch.object(comm, "_herdr", return_value={"tab": {"label": current}}) as api, \
                    patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(comm.main(["label", "7", "--name", "team-7"]), 0)
            renames = [call.args for call in api.call_args_list if call.args[0][1] == "rename"]
            tab_rename = [(["tab", "rename", "w1:t1", "7"], SCOPE)] if current == "3" else []
            self.assertEqual(renames, tab_rename + [(["agent", "rename", PANE["pane_id"], "team-7"], SCOPE)])
            self.assertEqual(json.loads(out.getvalue()), {"result": "LABELED", "address": TARGET, "tab": shown})

        tab = {**APP_VIEWS["spaces"][0]["tabs"][0], "name": "3"}
        with patch.object(comm.comm_hc, "_hc", return_value=NATIVE) as hc, \
                patch.object(comm.comm_hc, "_app", return_value={"spaces": [{"tabs": [tab]}]}) as app:
            self.assertEqual(comm.label("45", HC_TARGET, "new-name")["tab"], "45")
        self.assertEqual([c.args[0] for c in app.call_args_list], [["ls"], ["do", "tab.rename", "--id", "tab", "--name", "45"]])
        self.assertEqual(hc.call_args.args, (["label", "t2", "comm.name=new-name"], HC_SCOPE))

    def test_blocked_startup_returns_address_and_inspects_visible_dialog(self):
        for placement_args, direction in (([], "right"), (["--placement", "down"], "down")):
            with self.subTest(placement=direction), tempfile.TemporaryDirectory() as folder:
                caller = {"pane_id": "w1:p1", "terminal_id": "term-self"}
                worker = {**PANE, "agent": "codex", "agent_status": "blocked",
                          "agent_session": {"value": "worker-session"}}
                panes = [caller]
                history = ""
                dialog = "Update available: 1. Update now 2. Skip 3. Skip until next version"
                def respond(command, *args, **kwargs):
                    if command[:2] == ["pane", "current"]:
                        return {"pane": caller}
                    if command[:2] == ["pane", "list"]:
                        return {"panes": panes}
                    if command[:2] == ["agent", "list"]:
                        return {"agents": []}
                    if command[:2] == ["pane", "split"]:
                        self.assertEqual(command, ["pane", "split", "--pane", caller["pane_id"],
                                                   "--direction", direction, "--cwd", str(Path(folder).resolve()), "--no-focus"])
                        panes.append(worker)
                        return {"pane": worker}
                    if command[:2] == ["agent", "start"]:
                        raise comm.CommError("herdr: agent_not_ready: startup blocked", source_code="agent_not_ready")
                    if command[:2] == ["pane", "read"]:
                        return dialog if command[command.index("--source") + 1] == "visible" else history
                    self.fail(f"unexpected startup recovery command: {command}")
                with patch.object(comm, "_scope", return_value=SCOPE), \
                        patch.object(comm, "_herdr", side_effect=respond), \
                        patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(comm.main(["spawn", "--cwd", folder, "--name", "codex-9945", *placement_args]), 1)
                    result = json.loads(out.getvalue())
                    self.assertEqual((result["result"], result["address"], result["status"]),
                                     ("STOPPED", TARGET, "blocked"))
                    self.assertIn("agent_not_ready", result["reason"])
                    self.assertEqual(len(panes), 2)
                    self.assertEqual(comm.inspect(result["address"])["screen"], dialog)
                    worker["agent_status"] = "idle"
                    self.assertEqual(comm.inspect(result["address"])["screen"], dialog)
                    history = "Context 74% left"
                    self.assertEqual(comm.inspect(result["address"])["context"], 74)

        with patch.object(comm, "_resolve", return_value=(SCOPE, {**PANE, "agent_status": "idle"})), \
                patch.object(comm, "_names", return_value={}), \
                patch.object(comm, "_herdr", side_effect=comm.CommError("screen read failed")):
            observation = comm.inspect(TARGET)
        self.assertEqual((observation["status"], observation["screen"], observation["context"],
                          observation["screen_error"]), ("idle", None, None, "screen read failed"))

        with patch.object(comm, "_resolve", return_value=(SCOPE, {**PANE, "agent_status": "idle"})) as resolve, \
                patch.object(comm, "_herdr") as api:
            self.assertEqual(comm.answer(TARGET, "1")["result"], "SUBMITTED")
            self.assertEqual([call.args[0][:2] for call in api.call_args_list],
                             [["pane", "send-text"], ["pane", "send-keys"]])
            api.reset_mock()
            api.return_value = {"agent": {"agent_status": "idle"}}
            self.assertEqual(comm.wait(TARGET, 1)["result"], "OBSERVED")
            self.assertEqual([call.args[0][:2] for call in api.call_args_list], [["agent", "wait"]])
            api.reset_mock()
            resolve.return_value = (SCOPE, {**PANE, "agent_status": "working"})
            with self.assertRaises(comm.CommError):
                comm.answer(TARGET, "1")
            api.assert_not_called()

        started = False
        worker_cwd = "/launch"
        def app_reply(command, *args):
            nonlocal worker_cwd
            if command == ["ls"]:
                return APP_VIEWS
            if command == ["status"]:
                return {"focused_pane": "previous"}
            if command[:2] == ["do", "terminal.open"]:
                worker_cwd = command[command.index("--folder") + 1]
                return {"terminal": "t3", "pane": "worker"}
            return {"ok": True}
        def hc_reply(command, *args, **kwargs):
            nonlocal started
            if command == ["get", "t2"]:
                return NATIVE
            if command[0] == "get":
                return {**NATIVE, "address": "t3", "cwd": worker_cwd, "foreground": None,
                        "status": {"app": "codex", "state": "blocked"} if started else None}
            if command[0] == "send":
                started = True
            return {"reason": "status"} if command[0] == "wait" else {}
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {"HC_TERMINAL_ID": "t2", "HC_TERMINAL_SOCKET": HC_SCOPE}), \
                patch.object(comm.comm_hc, "_app", side_effect=app_reply) as app, \
                patch.object(comm.comm_hc, "_hc", side_effect=hc_reply) as hc:
            reserved = comm.reserve(Path(folder), "down")
            self.assertEqual((reserved["kind"], reserved["session"], reserved["cwd"]),
                             (None, None, str(Path(folder).resolve())))
            result = comm.start(reserved["address"], "codex-45", model="latest-luna", effort="low", args=("--sandbox", "workspace-write"))
        self.assertEqual((result["result"], result["address"], result["status"]), ("STOPPED", reserved["address"], "blocked"))
        self.assertEqual(app.call_args_list[2].args, (["do", "pane.focus", "--pane", "lead"], HC_SCOPE))
        split = app.call_args_list[3].args[0]
        self.assertEqual(split[:6], ["do", "terminal.open", "--place", "down", "--folder", str(Path(folder).resolve())])
        self.assertEqual(json.loads(split[-1]), ["env", "-u", "ENV", "/bin/sh", "-i"])
        self.assertEqual(app.call_args.args, (["do", "pane.focus", "--pane", "previous"], HC_SCOPE))
        commands = [c.args[0] for c in hc.call_args_list]
        self.assertEqual(commands.count(["get", "t2"]), 1)
        self.assertIn(["keep", "t3", "--off"], commands)
        launched = next(c for c in commands if c[0] == "send")
        self.assertEqual(shlex.split(launched[-1]), ["exec", "codex", "--no-daemon", "--model", "latest-luna", "-c", 'model_reasoning_effort="low"', "--sandbox", "workspace-write"])

        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {"HC_TERMINAL_ID": "t2", "HC_TERMINAL_SOCKET": HC_SCOPE}), \
                patch.object(comm.comm_hc, "_hc", return_value=NATIVE), \
                patch.object(comm.comm_hc, "_app", side_effect=[APP_VIEWS, {"focused_pane": "previous"},
                    {"ok": True}, {"terminal": "t3", "pane": "worker"}, comm.CommError("focus failed")]):
            result = comm.spawn(Path(folder), "codex-45")
        self.assertEqual((result["result"], result["address"], result["reason"]),
                         ("STOPPED", comm.encode_address("hc", HC_SCOPE, "t3"), "focus failed"))

        with patch.object(comm.comm_hc, "_hc", return_value={**NATIVE, "status": {"app": "codex", "state": "blocked"}}) as hc:
            comm.answer(HC_TARGET, "--literal")
            self.assertEqual(hc.call_args.args[0], ["send", "--force", "--", "t2", "--literal"])
        with patch.object(comm.comm_hc, "_hc", side_effect=[NATIVE, {"reason": "timeout"}]) as hc:
            self.assertEqual(comm.wait(HC_TARGET, 1), {"result": "TIMEOUT"})
            self.assertEqual([c.args[0][0] for c in hc.call_args_list], ["get", "wait"])
        with patch.object(comm.comm_hc, "_hc", return_value=NATIVE) as hc:
            with self.assertRaisesRegex(comm.CommError, "not blocked or idle"):
                comm.answer(HC_TARGET, "1")
            self.assertEqual(hc.call_count, 1)

        with patch.object(comm.comm_hc, "_hc", side_effect=comm.CommError("terminal lost", 1)):
            result = comm.start(HC_TARGET, "codex-45")
        self.assertEqual(result, {"result": "STOPPED", "reason": "terminal lost", "address": HC_TARGET})

    def test_hc_closed_window_refuses_before_creation_or_labelling(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {"HC_TERMINAL_ID": "t2", "HC_TERMINAL_SOCKET": HC_SCOPE}), \
                patch.object(comm.comm_hc, "_hc", return_value=NATIVE) as hc, \
                patch.object(comm.comm_hc, "_app", side_effect=comm.CommError("no app socket")) as app:
            for action in (lambda: comm.spawn(Path(folder), "codex-45"), lambda: comm.label("45", HC_TARGET, "new")):
                with self.assertRaisesRegex(comm.CommError, "Herdr app window not open; open it and retry"):
                    action()
            self.assertTrue(all(c.args[0] == ["ls"] for c in app.call_args_list))
            self.assertTrue(all(c.args[0][0] == "get" for c in hc.call_args_list))

    def test_hc_close_kills_and_reaps_without_app_or_removes_finished(self):
        finished = {**NATIVE, "state": "finished"}
        for state in ("live", "finished"):
            responses = [NATIVE, finished, {}] if state == "live" else [finished, {}]
            with self.subTest(state=state), \
                    patch.object(comm.comm_hc, "_app", side_effect=comm.CommError("no app socket")), \
                    patch.object(comm.comm_hc, "_hc", side_effect=responses) as hc:
                self.assertEqual(comm.close(HC_TARGET), {"result": "CLOSED", "address": HC_TARGET})
            expected = [["get", "t2"]] + ([["kill", "t2"]] if state == "live" else []) + [["rm", "t2"]]
            self.assertEqual([c.args[0] for c in hc.call_args_list], expected)

    def test_inventory_keeps_latest_pane_state_and_normalizes_sessions(self):
        own = {"pane_id": "w1:p1", "terminal_id": "term-self", "agent_session": None}
        old = {**PANE, "name": "codex-44", "agent": "claude", "agent_status": "idle",
               "cwd": "/old", "foreground_cwd": "/old/src", "agent_session": {"value": "old-session"}}
        latest = {**PANE, "agent": "codex", "agent_status": "working", "cwd": "/new",
                  "foreground_cwd": "/new/src", "agent_session": {"value": "new-session"}}
        def respond(command, *args, **kwargs):
            if command[:2] == ["pane", "read"]:
                return "Context 74% left"
            return {"pane": own} if command[:2] == ["pane", "current"] else (
                {"agents": [old]} if command[:2] == ["agent", "list"] else {"panes": [latest, own]})
        with patch.dict(os.environ, {"HERDR_ENV": "1"}), \
                patch.object(comm, "_scope", return_value=SCOPE), patch.object(comm, "_herdr", side_effect=respond):
            worker, caller = comm.list_peers()
            inspected = comm.inspect(TARGET)
        self.assertEqual(worker, {"address": TARGET, "name": "codex-44", "kind": "codex",
                                  "status": "working", "session": "new-session", "cwd": "/new/src",
                                  "current": False})
        self.assertIsNone(caller["session"])
        self.assertTrue(caller["current"])
        self.assertEqual({key: inspected[key] for key in worker if key != "current"},
                         {key: value for key, value in worker.items() if key != "current"})

        summary = {"address": "t2", "name": "original", "agent": "codex", "state": "live",
                   "status": "working", "turn": 1, "cwd": "/old"}
        shell_summary = {"address": "t1", "agent": "zsh", "state": "live", "turn": 0, "cwd": "/launch"}
        shell_native = {"address": "t1", "state": "live", "cwd": "/launch",
                        "name": None, "labels": {}, "status": None,
                        "foreground": {"argv": ["/bin/zsh", "-l"], "cwd": "/shell/current"}}
        with patch.dict(os.environ, {"HC_TERMINAL_ID": "t2", "HC_TERMINAL_SOCKET": HC_SCOPE}), \
                patch.object(comm.comm_hc, "_hc", side_effect=[NATIVE,
                    {"hidden_finished": 0, "terminals": [summary, shell_summary]}, NATIVE, shell_native,
                    NATIVE, {"text": "Context 74% left"}]):
            worker, shell = comm.list_peers()
            inspected = comm.inspect(HC_TARGET)
        self.assertEqual((worker["address"], worker["current"], worker["name"], worker["session"], worker["cwd"]),
                         (HC_TARGET, True, "codex-45", None, "/ticket"))
        self.assertEqual((inspected["kind"], inspected["status"], inspected["context"]), ("codex", "working", 74))
        self.assertEqual(shell, {"address": comm.encode_address("hc", HC_SCOPE, "t1"), "name": None,
                                "kind": None, "status": "unknown", "session": None,
                                "cwd": "/shell/current", "current": False})
        for lost in ({**NATIVE, "state": "finished"}, comm.CommError("hc: no terminal t2", 1, "not_found")):
            with self.subTest(lost=lost), patch.object(comm.comm_hc, "_hc", side_effect=[lost]):
                with self.assertRaisesRegex(comm.CommError, "address has no unique live terminal; inspect the saved session") as error:
                    comm.inspect(HC_TARGET)
            self.assertEqual(error.exception.code, 1)
        unavailable = comm.CommError("hc: unavailable", 3, "unavailable")
        with patch.object(comm.comm_hc, "_hc", side_effect=unavailable):
            with self.assertRaises(comm.CommError) as error:
                comm.inspect(HC_TARGET)
        self.assertIs(error.exception, unavailable)

    def test_python_bootstrap_keeps_cheap_start_arguments(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(comm, "self_address", return_value=TARGET), \
                patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                patch.object(comm, "_herdr", side_effect=[{"pane": PANE}, {"agent": {}}, {"agent": {}}]) as api:
            address = comm.reserve(Path(folder))["address"]
            comm.start(address, "codex-48", model="latest-luna", effort="low")
            comm.start(address, "igr-48", kind="claude", model="haiku", effort="low", args=("--permission-mode", "default"))
        starts = [c.args[0] for c in api.call_args_list if c.args[0][:2] == ["agent", "start"]]
        self.assertEqual(starts, [
            ["agent", "start", "codex-48", "--kind", "codex", "--pane", "w1:p2", "--", "--model", "latest-luna", "-c", 'model_reasoning_effort="low"'],
            ["agent", "start", "igr-48", "--kind", "claude", "--pane", "w1:p2", "--", "--model", "haiku", "--effort", "low", "--permission-mode", "default"]])

    def test_absent_backend_is_empty_but_broken_inventory_is_an_error(self):
        with patch.dict(os.environ, {"HERDR_ENV": "0"}), patch.object(comm, "_herdr") as api:
            self.assertEqual(comm.list_peers(), [])
            api.assert_not_called()
        with patch.dict(os.environ, {"HERDR_ENV": "1"}), \
                patch.object(comm, "_scope", return_value=SCOPE), \
                patch.object(comm, "self_address", side_effect=comm.CommError("broken inventory")):
            with self.assertRaisesRegex(comm.CommError, "broken inventory"):
                comm.list_peers()

        with patch.dict(os.environ, {"HC_TERMINAL_ID": "t2", "HC_TERMINAL_SOCKET": HC_SCOPE}), \
                patch.object(comm.comm_hc, "_hc", side_effect=comm.CommError("broken hc inventory")):
            with self.assertRaisesRegex(comm.CommError, "broken hc inventory"):
                comm.list_peers()

    def test_structured_error_code_and_local_timeout_are_distinct(self):
        response = Mock(returncode=1, stderr=json.dumps({"error": {"code": "agent_blocked", "message": "timeout-agent blocked"}}), stdout="")
        with patch.object(comm.subprocess, "run", return_value=response):
            with self.assertRaises(comm.CommError) as error:
                comm._herdr(["agent", "prompt", "timeout-agent", "brief", "--timeout", "1000"], SCOPE)
        self.assertEqual(error.exception.source_code, "agent_blocked")
        with patch.object(comm.subprocess, "run", side_effect=subprocess.TimeoutExpired(["herdr", "--timeout"], 1)):
            with self.assertRaises(comm.CommError) as error:
                comm._herdr(["--timeout", "1000"], SCOPE)
        self.assertIsNone(error.exception.source_code)

        response.stdout, response.stderr = json.dumps({"error": {"kind": "blocked", "message": "refused"}}), ""
        with patch.object(comm.comm_hc.subprocess, "run", return_value=response) as run:
            with self.assertRaises(comm.CommError) as error:
                comm.comm_hc._hc(["get", "t2"], HC_SCOPE)
        self.assertEqual(error.exception.source_code, "blocked")
        self.assertEqual(run.call_args.kwargs["env"]["HC_SOCKET"], HC_SCOPE)
        with patch.object(comm.comm_hc.subprocess, "run", side_effect=subprocess.TimeoutExpired(["hc"], 1)):
            with self.assertRaises(comm.CommError) as error:
                comm.comm_hc._hc(["get", "t2"], HC_SCOPE)
        self.assertIsNone(error.exception.source_code)

    def test_notify_explicit_recipient_literal_payload_and_successful_dedup(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            file = root / "answer $(literal) `tick`.md"
            file.write_text("answer")
            agent = {**PANE, "agent": "claude", "agent_status": "idle", "agent_session": {"value": "session"}}
            def respond(command, scope, **kwargs):
                self.assertEqual(scope, SCOPE)
                if command[:2] == ["pane", "list"]:
                    return {"panes": [dict(agent)]}
                self.assertEqual(command[2], agent["pane_id"])
                return {"agent": dict(agent)}
            receipt_lock = comm.locked
            @contextmanager
            def restart_before_lock(path):
                agent["agent_session"] = {"value": "replacement-session"}
                with receipt_lock(path):
                    yield
            with patch.object(comm, "_herdr", side_effect=respond) as api, \
                    patch.object(comm, "temp_root", return_value=root), \
                    patch.dict(os.environ, {"HERDR_SOCKET_PATH": "/wrong/server.sock"}), \
                    patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(comm.main(["notify", "--to", TARGET, "ready", str(file)]), 0)
                self.assertEqual(comm.notify(TARGET, str(file))["result"], "ALREADY_SENT")
                # Restart while waiting: the old session's receipt must not suppress this one.
                with patch.object(comm, "locked", restart_before_lock):
                    self.assertEqual(comm.notify(TARGET, str(file))["result"], "SENT")
                self.assertEqual(comm.notify(TARGET, str(file))["result"], "ALREADY_SENT")
                # A moved terminal resolves to its new pane; the explicit scope stays fixed.
                agent["pane_id"] = "w2:p9"
                self.assertEqual(comm.notify(TARGET, str(file), "C44-1")["result"], "SENT")
                self.assertEqual(comm.notify(TARGET, str(file), "C44-1")["result"], "ALREADY_SENT")
                self.assertEqual(comm.notify(TARGET, str(file), "C44-2")["result"], "SENT")
                self.assertEqual(json.loads(out.getvalue())["result"], "SENT")
            prompts = [call.args[0] for call in api.call_args_list if call.args[0][:2] == ["agent", "prompt"]]
            self.assertEqual(prompts, [["agent", "prompt", "w1:p2", f"{file.resolve()} ready"],
                                      ["agent", "prompt", "w1:p2", f"{file.resolve()} ready"],
                                      ["agent", "prompt", "w2:p9", f"evidence C44-1 in {file.resolve()}"],
                                      ["agent", "prompt", "w2:p9", f"evidence C44-2 in {file.resolve()}"]])

            claude = {**NATIVE, "status": {"app": "claude-code", "state": "idle"}}
            with patch.object(comm, "temp_root", return_value=root), \
                    patch.dict(os.environ, {"HC_SOCKET": "/wrong.sock"}), \
                    patch.object(comm.comm_hc.subprocess, "run", side_effect=lambda argv, **kw:
                        Mock(returncode=0, stdout=json.dumps(claude if argv[1] == "get" else {}))) as run:
                self.assertEqual(comm.notify(HC_TARGET, str(file))["result"], "SENT")
                self.assertEqual(comm.notify(HC_TARGET, str(file))["result"], "ALREADY_SENT")
            prompts = [c for c in run.call_args_list if c.args[0][1] == "send"]
            self.assertEqual([c.args[0] for c in prompts], [["hc", "send", "--json", "--", "t2", f"{file.resolve()} ready"]])
            self.assertTrue(all(c.kwargs["env"]["HC_SOCKET"] == HC_SCOPE for c in run.call_args_list))

    def test_blocked_notify_has_no_receipt_or_raw_input(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            file = root / "answer.md"
            file.write_text("answer")
            agent = {**PANE, "agent": "claude", "agent_status": "blocked"}
            with patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                    patch.object(comm, "_herdr", return_value={"agent": agent}) as api, \
                    patch.object(comm, "temp_root", return_value=root):
                self.assertEqual(comm.notify(TARGET, str(file)), {"result": "STOPPED", "reason": "blocked"})
            self.assertEqual(api.call_count, 1)
            self.assertFalse((root / "ping-receipts.json").exists())
            for kind in ("codex", "claude"):
                agent.update(agent=kind, agent_status="working")
                def busy(command, *args, **kwargs):
                    if command[:2] == ["agent", "get"]:
                        return {"agent": agent}
                    raise comm.CommError("busy recipient")
                with patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                        patch.object(comm, "_herdr", side_effect=busy), \
                        patch.object(comm, "temp_root", return_value=root):
                    with self.assertRaises(comm.CommError):
                        comm.notify(TARGET, str(file))
                self.assertFalse((root / "ping-receipts.json").exists())

    def test_send_idle_grace_for_stale_file_and_two_observations_for_fresh_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            source, answer = Path(folder) / "brief.md", Path(folder) / "answer.md"
            source.write_text("brief")
            for old in ("old answer", ""):
                answer.write_text(old)
                with patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                        patch.object(comm, "_herdr", return_value={"agent": {"agent_status": "idle"}}), clock() as fake:
                    self.assertEqual(comm.send(TARGET, str(source), str(answer), 60, 2)["result"], "STOPPED")
                    self.assertGreaterEqual(fake.now, 30)
            observations = []
            def respond(command, *args, **kwargs):
                if command[1] == "prompt":
                    answer.write_text("new answer")
                    raise comm.CommError("server deadline", source_code="timeout")
                observations.append(command)
                return {"agent": {"agent_status": "idle"}}
            with patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                    patch.object(comm, "_herdr", side_effect=respond) as api, clock():
                self.assertEqual(comm.send(TARGET, str(source), str(answer), 60, 2)["result"], "READY")
            self.assertEqual(len(observations), 2)
            prompts = [call.args[0] for call in api.call_args_list if call.args[0][1] == "prompt"]
            self.assertEqual(prompts, [["agent", "prompt", "w1:p2",
                                      f"Read and follow {source.resolve()}; write your answer to {answer.resolve()}",
                                      "--wait", "--timeout", "10000"]])

    def test_idle_flicker_resets_grace_then_fresh_answer_finishes(self):
        with tempfile.TemporaryDirectory() as folder:
            source, answer = Path(folder) / "brief.md", Path(folder) / "answer.md"
            source.write_text("brief")
            def respond(command, *args, **kwargs):
                if command[1] == "prompt":
                    return {}
                state = "idle" if fake.now < 20 else "working" if fake.now < 22 else "done"
                if fake.now >= 48:
                    answer.write_text("fresh answer")
                return {"agent": {"agent_status": state}}
            read_fingerprint = comm.fingerprint
            reads = []
            def fingerprint(path):
                reads.append(fake.now)
                return read_fingerprint(path)
            with patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                    patch.object(comm, "_herdr", side_effect=respond), clock() as fake, \
                    patch.object(comm, "fingerprint", side_effect=fingerprint):
                self.assertEqual(comm.send(TARGET, str(source), str(answer), 60, 2)["result"], "READY")
            self.assertNotIn(20, reads)  # Working: no answer read.
            self.assertNotIn(22, reads)  # Only the first settled observation after working.

    def test_send_never_matches_timeout_word_in_a_blocked_agent_name(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "brief.md"
            source.write_text("brief")
            with patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                    patch.object(comm, "_herdr", side_effect=comm.CommError("timeout-agent blocked", source_code="agent_blocked")) as api:
                self.assertEqual(comm.send(TARGET, str(source), str(Path(folder) / "answer.md"), 60, 2)["result"], "STOPPED")
            self.assertEqual(api.call_count, 1)

    def test_blocked_send_and_deadline_never_answer_or_resubmit(self):
        with tempfile.TemporaryDirectory() as folder:
            source, answer = Path(folder) / "brief.md", Path(folder) / "answer.md"
            source.write_text("brief")
            for state, result in (("blocked", "STOPPED"), ("working", "TIMEOUT")):
                with patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                        patch.object(comm, "_herdr", return_value={"agent": {"agent_status": state}}) as api, clock():
                    self.assertEqual(comm.send(TARGET, str(source), str(answer), 4, 1)["result"], result)
                operations = [c.args[0][1] for c in api.call_args_list]
                self.assertEqual(operations.count("prompt"), 1)
                self.assertNotIn("send-keys", operations)
            with patch.object(comm, "_resolve", return_value=(SCOPE, PANE)), \
                    patch.object(comm, "_herdr", side_effect=comm.CommError("local subprocess timeout")) as api:
                self.assertEqual(comm.send(TARGET, str(source), str(answer), 4, 1)["result"], "STOPPED")
                self.assertEqual(api.call_count, 1)

            for outcome in ("native timeout", "draft hold", "ambiguous"):
                def hc_send(cmd, *a, **kw):
                    if cmd[0] == "send":
                        self.assertIsNone(kw["timeout"])
                        self.assertEqual(cmd[1:4], ["--wait", "--timeout", "4"])
                        if outcome == "draft hold":
                            fake.sleep(61)  # Native draft hold precedes the post-delivery cap.
                        if outcome == "ambiguous":
                            raise comm.CommError("local subprocess timeout")
                        answer.write_text("new answer")
                        return {"wait": {"reason": "timeout"}}
                    return {**NATIVE, "status": {"app": "codex", "state": "idle"}}
                with patch.object(comm.comm_hc, "_hc", side_effect=hc_send) as hc, clock() as fake:
                    result = comm.send(HC_TARGET, str(source), str(answer), 4, 1)["result"]
                self.assertEqual(result, {"native timeout": "READY", "draft hold": "TIMEOUT", "ambiguous": "STOPPED"}[outcome])
                self.assertEqual(sum(c.args[0][0] == "send" for c in hc.call_args_list), 1)

    def test_wrapped_submitted_inputs_exclude_composer_and_assistant_text(self):
        scripts = Path(__file__).parent
        spec = importlib.util.spec_from_file_location("live_comm", scripts / "live_comm.py")
        live = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"comm": comm}):
            spec.loader.exec_module(live)
        message = "evidence comm-live-y19bbpnl-A in /run/evidence.txt"
        submitted = "❯ evidence comm-live-\n  y19bbpnl-A in\n  /run/evidence.txt\n\n"
        response = f"⏺ Noted: {message}\n  ❯ {message}\n\n"
        composer = f"──────────────────────\n❯\u00a0{message}\n──────────────────────\n  ⏸ manual mode on"
        for history, count in (("", 0), (submitted + response, 1), (submitted + response + submitted, 2)):
            with self.subTest(deliveries=count):
                self.assertEqual(live.input_count(history + composer, message), count)
                self.assertEqual(live.input_count(history + composer, message + "-other"), 0)
        for split in range(1, len(message)):
            with self.subTest(wrap=split):
                screen = f"❯ {message[:split].rstrip()}\n  {message[split:].lstrip()}\n\n" + composer
                self.assertEqual(live.input_count(screen, message), 1)
        slash = "❯ /clear\n\n❯ /context\n  ⎿ Context Usage\n\n" + composer
        self.assertEqual(live.inputs(slash), ["/clear", "/context"])
        folder, claim = "comm-live-y19bbpnl", "comm-live-y19bbpnl-A"
        for banner in (folder, "comm-live-\n  y19bbpnl"):
            with self.subTest(banner=banner):
                fresh = f" ▐▛███▛█   Claude Code v2.1.326\n▝▜██████▀  Haiku 5.5\n ▝▝   ▝▝   ~/…/{banner}\n\n❯ /clear\n\n❯ /context\n  ⎿ Context Usage\n"
                self.assertTrue(live.handoff_complete(fresh, claim))
                self.assertTrue(live.handoff_complete(fresh.replace("Context Usage", "Context\n  Usage"), claim))
                for old in (claim, "comm-live-\n  y19bbpnl-A"):
                    self.assertTrue(live.handoff_complete(f"⏺ {old}\n\n" + fresh, claim))
                    self.assertFalse(live.handoff_complete(fresh.replace("❯ /clear", f"⏺ {old}\n\n❯ /clear"), claim))
                self.assertFalse(live.handoff_complete(fresh.replace("Context Usage", ""), claim))
                self.assertFalse(live.handoff_complete(fresh.replace("❯ /context", "❯ other"), claim))
                self.assertFalse(live.handoff_complete(fresh.replace("❯ /clear", "❯ other\n\n❯ /clear"), claim))

        archived = fresh.replace("❯ /clear", f"⏺ {claim}\n\n❯ /clear") + submitted + fresh
        self.assertFalse(live.handoff_complete(submitted + fresh.replace("▐▛███▛█", ""), claim))
        with patch.object(comm, "inspect", return_value={"status": "idle", "screen": archived}) as inspect:
            run = live.Run()
            record = run.until(HC_TARGET, lambda r: live.handoff_complete(live.screen_text(r), claim))
            inspect.assert_called_once_with(HC_TARGET, lines=1000)
            self.assertEqual(record["screen"], archived)

    def test_bad_inputs_and_documented_exit_codes(self):
        for address, code in (("broken", 2), ("herdr:@@@@", 2), ("hc:payload", 3)):
            with self.subTest(address=address), self.assertRaises(comm.CommError) as error:
                comm._endpoint(address)
            self.assertEqual(error.exception.code, code)
        with self.assertRaises(comm.CommError) as error:
            comm.inspect("hc:@@@@")
        self.assertEqual(error.exception.code, 2)
        with patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as error:
                comm.main(["wait", "--to", TARGET, "--timeout", "0"])
            self.assertEqual(error.exception.code, 2)
        for result, code in (("OBSERVED", 0), ("STOPPED", 1), ("TIMEOUT", 124)):
            with patch.object(comm, "wait", return_value={"result": result}), \
                    patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(comm.main(["wait", "--to", TARGET]), code)
        with patch.object(comm, "self_address", side_effect=comm.CommError("missing backend")), \
                patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(comm.main(["self"]), 3)
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("live_comm.py")), "wrong-backend"],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("FOLDER ", result.stdout)


if __name__ == "__main__":
    unittest.main()
