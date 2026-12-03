"""Communication regressions; synthetic fixtures, no live Herdr calls.

Run: python3 -B -m unittest discover -s plugins/igr/skills/communication/scripts -p test_comm.py
"""
from contextlib import contextmanager
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

SPEC = importlib.util.spec_from_file_location("comm", Path(__file__).with_name("comm.py"))
comm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(comm)
SCOPE = "/synthetic/herdr.sock"
TARGET = comm._address(SCOPE, "term-worker")
PANE = {"pane_id": "w1:p2", "terminal_id": "term-worker"}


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
            resolve.return_value = (SCOPE, {**PANE, "agent_status": "working"})
            with self.assertRaises(comm.CommError):
                comm.answer(TARGET, "1")
            api.assert_not_called()

    def test_inventory_keeps_latest_pane_state_and_normalizes_sessions(self):
        own = {"pane_id": "w1:p1", "terminal_id": "term-self", "agent_session": None}
        old = {**PANE, "name": "codex-44", "agent": "claude", "agent_status": "idle",
               "cwd": "/old", "foreground_cwd": "/old/src", "agent_session": {"value": "old-session"}}
        latest = {**PANE, "agent": "codex", "agent_status": "working", "cwd": "/new",
                  "foreground_cwd": "/new/src", "agent_session": {"value": "new-session"}}
        def respond(command, *args, **kwargs):
            return {"pane": own} if command[:2] == ["pane", "current"] else (
                {"agents": [old]} if command[:2] == ["agent", "list"] else {"panes": [latest, own]})
        with patch.dict(os.environ, {"HERDR_ENV": "1"}), \
                patch.object(comm, "_scope", return_value=SCOPE), patch.object(comm, "_herdr", side_effect=respond):
            worker, caller = comm.list_peers()
        self.assertEqual(worker, {"address": TARGET, "name": "codex-44", "kind": "codex",
                                  "status": "working", "session": "new-session", "cwd": "/new/src",
                                  "current": False})
        self.assertIsNone(caller["session"])
        self.assertTrue(caller["current"])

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

    def test_send_idle_grace_for_stale_file_and_two_observations_for_fresh_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            source, answer = Path(folder) / "brief.md", Path(folder) / "answer.md"
            source.write_text("brief")
            answer.write_text("old answer")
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


if __name__ == "__main__":
    unittest.main()
