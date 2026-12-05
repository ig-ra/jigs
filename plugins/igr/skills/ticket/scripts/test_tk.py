"""Stdlib regression tests using wholly synthetic fixtures.

Run: python3 -B -m unittest discover -s plugins/igr/skills/ticket/scripts -p test_tk.py
No private repository recordings, IDs, paths, or comment bodies are used.
"""
import argparse
import copy
import csv
from contextlib import contextmanager
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch


def setUpModule():
    identity = patch.dict(os.environ, {"HC_TERMINAL_ID": ""})
    identity.start()
    unittest.addModuleCleanup(identity.stop)


HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_loader("tk", importlib.machinery.SourceFileLoader("tk", str(HERE / "tk")))
tk = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = tk
SPEC.loader.exec_module(tk)


def fixture(number):
    name = "pr-merged.json" if number == 1 else "pr-open.json"
    return json.loads((HERE / "fixtures" / name).read_text())


def recording(number):
    return fixture(number)["data"]


def parsed(number):
    with patch.object(tk, "graphql", return_value=recording(number)), \
            patch.object(tk, "gh", return_value=fixture(number)["rules"]):
        return tk.pr_data(tk.Context(HERE, "example/repo"), number, thread_details=True)


def args(**values):
    return argparse.Namespace(json=False, **values)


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
    with patch.object(tk.time, "monotonic", fake.monotonic), patch.object(tk.time, "sleep", fake.sleep):
        yield fake


@contextmanager
def close_setup(path):
    info = {"worktree": str(path), "branch": "owner/team-7", "default_branch": "main", "key": "TEAM-7"}
    ctx = tk.Context(path, "example/repo")
    prs = [{"number": 7, "state": "MERGED", "headRefOid": "head", "headRefName": "owner/team-7",
            "mergeCommit": {"oid": "merge"}, "baseRefName": "main"},
           {"number": 8, "state": "CLOSED", "headRefName": "owner/team-7"},
           {"number": 9, "state": "MERGED", "headRefOid": "old", "headRefName": "owner/team-7",
            "mergeCommit": {"oid": "old-merge"}, "baseRefName": "old-base"}]
    def git(*cmd, **kwargs):
        return {"status": "", "rev-parse": "head" if cmd[1] == "HEAD" else "origin",
                "ls-remote": "origin\trefs/heads/main", "merge-base": ""}[cmd[0]]
    with patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_SOCKET_PATH": "/synthetic/herdr.sock"}), \
            patch.object(ctx, "git", side_effect=git) as git_api, patch.object(tk, "gh", return_value=prs) as api, \
            patch.object(tk.comm, "_herdr", return_value={"panes": []}) as panes:
        def platform(command, *args, **kwargs):
            if command == ["agent", "list"]:
                return {"agents": []}
            if command == ["pane", "current", "--current"]:
                return {"pane": {"pane_id": "w1:p1", "terminal_id": "term-own"}}
            return panes.return_value
        panes.side_effect = platform
        yield ctx, info, prs, git, git_api, api, panes


@contextmanager
def ticket_setup(user_name="Owner Example"):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve() / "repo"
        root.mkdir()
        ctx = tk.Context(root)
        ctx.git("init", "-b", "main")
        ctx.git("config", "user.name", user_name)
        ctx.git("config", "user.email", "owner@example.invalid")
        (root / "README.md").write_text("synthetic repo\n")
        ctx.git("add", "README.md")
        ctx.git("commit", "-m", "test: initial fixture")
        ctx.git("update-ref", "refs/remotes/origin/main", "HEAD")
        ctx.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        (root / ".git" / "info" / "exclude").write_text(".worktrees/\n/igr/\n")
        with patch.dict(os.environ, {"HERDR_ENV": "0"}):
            info = tk.prep(ctx, args(key="TEAM-7", owner=None))
        tree = Path(info["worktree"])
        ctx.git("worktree", "add", "-b", f"{tree.parent.name}/team-7", str(tree), "main")
        yield root, tree


class CommunicationBoundaryTests(unittest.TestCase):
    def test_ticket_production_uses_the_channel(self):
        native = re.compile(r"\b(?:HERDR|HC)_[A-Z0-9_]+\b|\b(?:herdr|hc)(?:[\"']|\s+(?:[a-z][\w-]*|--[\w-]+)\b)")

        def violations(root):
            return [str(path.relative_to(root)) for path in root.rglob("*")
                    if path.is_file()
                    and not any(part in {"fixtures", "__pycache__"} or part.startswith("test_")
                                for part in path.relative_to(root).parts)
                    and native.search(path.read_text())]

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "scripts" / "tk"
            script.parent.mkdir()
            script.write_text('comm.inspect("herdr:opaque-address")\n')
            self.assertEqual(violations(root), [])
            script.write_text('subprocess.run(["herdr", "agent", "list"])\n')
            self.assertEqual(violations(root), ["scripts/tk"])
            script.write_text('subprocess.run(["hc", "ls"])\n')
            self.assertEqual(violations(root), ["scripts/tk"])
        self.assertEqual(violations(HERE.parent), [])


class PRTests(unittest.TestCase):
    def test_synthetic_merged_and_superseded_failure(self):
        merged = tk.summary(parsed(1))
        self.assertEqual(tk.verdict(merged), 0)
        self.assertEqual(tk.state_line(merged),
                         "MERGED head=11111111 merge=UNKNOWN review=APPROVED queue=-#- "
                         "req_fail=- req_pending=0 checks=known unresolved=0 mergeCommit=44444444")
        retried = tk.summary(parsed(2))
        self.assertEqual(tk.verdict(retried), 0)
        self.assertEqual(retried["unresolved"], 2)
        self.assertEqual(retried["required_failures"], [])

    def test_same_name_workflows_keep_failures_and_fetch_only_latest_retry(self):
        raw = recording(2)
        checks = raw["repository"]["pullRequest"]["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
        for c in checks:
            if c["name"] == "CI" and tk.check_app(c) == 1:
                c["checkSuite"]["workflowRun"]["workflow"] = {"id": "workflow-a"}
        failure = copy.deepcopy(checks[0])
        failure["databaseId"] = 10
        failure["checkSuite"]["workflowRun"] = {"databaseId": 21, "workflow": {"id": "workflow-b"}}
        older = copy.deepcopy(failure)
        older["databaseId"] = 9
        older["checkSuite"]["workflowRun"]["databaseId"] = 20
        checks.extend([older, failure])
        with patch.object(tk, "graphql", return_value=raw), patch.object(tk, "gh", return_value=fixture(2)["rules"]):
            p = tk.pr_data(tk.Context(HERE, "example/repo"), 2)
        self.assertEqual(tk.verdict(tk.summary(p)), 1)
        self.assertEqual({c["databaseId"] for c in p["checks"] if tk.check_app(c) == 1}, {13, 10})
        with patch.object(tk, "pr_data", return_value=p), patch.object(tk, "gh", return_value={"status": "completed"}) as api, \
                patch.object(tk, "run", return_value="Error: synthetic failure") as logs, \
                patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(tk.failures(tk.Context(HERE, "example/repo"), args(pr="2", limit=10)), 1)
        self.assertIn("/runs/21", api.call_args.args[0][1])
        logs.assert_called_once_with(tk.GH + ["api", "--allow-escape-sequences", "repos/example/repo/actions/jobs/10/logs"], HERE)

    def test_pending_context_cancelled_and_unknown(self):
        self.assertEqual(tk.check_verdict({"__typename": "StatusContext", "state": "PENDING"}), 8)
        self.assertEqual(tk.check_verdict({"__typename": "CheckRun", "status": "IN_PROGRESS"}), 8)
        for state in tk.BAD:
            self.assertEqual(tk.check_verdict({"state": state}), 1)
        with self.assertRaises(tk.TkError):
            tk.check_verdict({"state": "NEW_GITHUB_ENUM"})

    def test_empty_checks_and_missing_required_never_pass(self):
        p = parsed(2)
        p["checks"] = []
        self.assertEqual(tk.verdict(tk.summary(p)), 8)
        p["checks"] = [{"isRequired": False, "context": "optional", "state": "SUCCESS"}]
        p["rules"] = []
        p["baseRef"] = {"branchProtectionRule": {"requiredStatusCheckContexts": ["missing"]}}
        self.assertEqual(tk.summary(p)["required_pending"], 1)
        p = parsed(2)
        p["checks"] = [c for c in p["checks"] if tk.check_app(c) != 1]
        self.assertEqual(tk.summary(p)["required_pending"], 1)
        self.assertEqual(tk.verdict(tk.summary(p)), 8)

    def test_required_union_and_absent_bot_stays_pending(self):
        p = parsed(2)
        p["checks"] = [c for c in p["checks"] if c["name"] != "Review"]
        self.assertEqual(tk.summary(p)["required_pending"], 1)
        self.assertEqual(tk.verdict(tk.summary(p)), 8)
        p["baseRef"] = {"branchProtectionRule": {"requiredStatusCheckContexts": ["Build"]}}
        self.assertEqual(tk.summary(p)["required_pending"], 2)
        p["checks"].append({"__typename": "StatusContext", "context": "Build", "state": "SUCCESS", "isRequired": True})
        self.assertEqual(tk.summary(p)["required_pending"], 1)

    def test_new_queued_run_supersedes_success_and_status_contexts_use_creation_time(self):
        p = parsed(2)
        previous = next(c for c in p["checks"] if c["name"] == "CI" and tk.check_app(c) == 1)
        queued = {**previous, "databaseId": 20, "status": "QUEUED", "conclusion": None}
        p["checks"] = tk.latest_checks(p["checks"] + [queued])
        self.assertEqual(tk.summary(p)["required_pending"], 1)
        self.assertEqual(tk.summary(p)["required_failures"], [])
        contexts = [{"__typename": "StatusContext", "context": "status", "state": "SUCCESS", "createdAt": "2026-01-02T00:00:00Z"},
                    {"__typename": "StatusContext", "context": "status", "state": "FAILURE", "createdAt": "2026-01-01T00:00:00Z"}]
        self.assertEqual(tk.latest_checks(contexts), contexts[:1])

    def test_rule_lookup_failure_is_an_error_and_poll_query_omits_bodies(self):
        ctx = tk.Context(HERE, "example/repo")
        with patch.object(tk, "graphql", return_value=recording(2)), patch.object(tk, "gh", side_effect=tk.TkError("rules denied")), \
                self.assertRaisesRegex(tk.TkError, "rules denied"):
            tk.pr_data(ctx, 2)
        self.assertNotIn("comments(", tk.pr_query())
        self.assertIn("comments(", tk.pr_query(thread_details=True))

    def test_independent_pagination_and_head_change(self):
        one, two = recording(2), recording(2)
        p1, p2 = [d["repository"]["pullRequest"] for d in (one, two)]
        p1["reviewThreads"]["pageInfo"] = {"hasNextPage": True, "endCursor": "next"}
        p2["reviewThreads"]["nodes"] = [copy.deepcopy(p1["reviewThreads"]["nodes"][0])]
        p2["reviewThreads"]["nodes"][0]["id"] = "second-page-thread"
        ctx = tk.Context(HERE, "example/repo")
        count = len(tk.latest_checks(p1["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]))
        with patch.object(tk, "graphql", side_effect=[one, two]), patch.object(tk, "gh", return_value=fixture(2)["rules"]):
            result = tk.pr_data(ctx, 2)
        self.assertEqual(len(result["checks"]), count)
        self.assertEqual(result["threads"][-1]["id"], "second-page-thread")
        p2["headRefOid"] = "changed"
        with patch.object(tk, "graphql", side_effect=[one, two]), self.assertRaises(tk.TkError):
            tk.pr_data(ctx, 2)

    def test_graphql_errors_are_not_empty_success(self):
        with patch.object(tk, "gh", return_value={"data": {}, "errors": [{"message": "denied"}]}):
            with self.assertRaisesRegex(tk.TkError, "denied"):
                tk.graphql("query{}", {}, HERE)

    def test_merged_does_not_imply_resolved_threads(self):
        s = tk.summary(parsed(1))
        s["unresolved"] = 1
        self.assertEqual(tk.verdict(s, "threads"), 8)
        self.assertEqual(tk.verdict(s, "merged"), 0)

    def test_first_latest_and_bounded_threads(self):
        threads = parsed(2)["threads"]
        lines = tk.thread_lines(threads, 1)
        self.assertIn("more threads", lines[-1])
        for line in lines:
            self.assertLessEqual(len(line), 360)
        thread = copy.deepcopy(threads[0])
        thread["isResolved"] = False
        thread["comments"]["totalCount"] = 3
        thread["latest"]["nodes"] = [{"id": "followup", "body": "latest question", "author": {"login": "bot"}}]
        self.assertIn("  bot: latest question", tk.thread_lines([thread], 1))
        self.assertIn("  … 1 intervening comments", tk.thread_lines([thread], 1))

    def test_watch_stops_on_merge_conflict(self):
        p = parsed(2)
        p["mergeStateStatus"] = "DIRTY"
        p["checks"] = [{"isRequired": True, "state": "PENDING", "context": "CI"}]
        a = args(pr="2", until="checks", timeout=10, interval=1)
        with patch.object(tk, "pr_data", return_value=p), patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(tk.watch(tk.Context(HERE), a), 1)
        self.assertIn("merge=DIRTY", out.getvalue())

    def test_watch_quiet_timeout_and_queue_ejection(self):
        p = parsed(2)
        p["checks"] = [{"isRequired": True, "state": "PENDING", "context": "CI"}]
        p["mergeQueueEntry"] = {"state": "QUEUED", "position": 2}
        ejected = copy.deepcopy(p)
        ejected["mergeQueueEntry"] = None
        a = args(pr="2", until="merged", timeout=10, interval=1)
        with patch.object(tk, "pr_data", side_effect=[p, p, ejected]), patch.object(tk.time, "sleep"), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            code = tk.watch(tk.Context(HERE), a)
        self.assertEqual(code, 1)
        self.assertEqual(len(out.getvalue().splitlines()), 2)
        with patch.object(tk, "pr_data", return_value=p), clock(), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(tk.watch(tk.Context(HERE), a), 124)
        self.assertTrue(out.getvalue().endswith("TIMEOUT\n"))

    def test_reply_receipt_survives_resolve_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            body = Path(folder) / "reply.md"
            body.write_text("literal `$(not a shell)` reply")
            with patch.object(tk, "graphql", side_effect=[
                    {"addPullRequestReviewThreadReply": {"comment": {"url": "https://example/reply"}}},
                    tk.TkError("resolve failed")]) as api, patch("sys.stdout", new_callable=io.StringIO) as out:
                with self.assertRaises(tk.TkError):
                    tk.reply(tk.Context(HERE), args(body=str(body), thread="thread", resolve=True))
            self.assertEqual(api.call_args_list[0].args[1]["b"], body.read_text())
            self.assertEqual(out.getvalue(), "https://example/reply\n")

    def test_enqueue_uses_guarded_queue_mutation_only(self):
        p = parsed(2)
        queued = copy.deepcopy(p)
        queued["mergeQueueEntry"] = {"state": "QUEUED", "position": 4}
        with patch.object(tk, "pr_data", side_effect=[p, queued]), patch.object(tk, "graphql") as api, \
                patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(tk.enqueue(tk.Context(HERE), args(pr="2")), 0)
        self.assertIn("enqueuePullRequest", api.call_args.args[0])
        self.assertEqual(api.call_args.args[1]["h"], p["headRefOid"])

    def test_failure_fetches_logs_only_after_run_completion(self):
        p = parsed(2)
        p["checks"] = [{"isRequired": True, "__typename": "CheckRun", "name": "CI", "status": "COMPLETED",
                        "conclusion": "FAILURE", "databaseId": 42, "checkSuite": {"workflowRun": {"databaseId": 9}}}]
        for status, fetched in [("in_progress", False), ("completed", True)]:
            with self.subTest(status=status), patch.object(tk, "pr_data", return_value=p), \
                    patch.object(tk, "gh", return_value={"status": status}), \
                    patch.object(tk, "run", return_value="\x1b[31mError: failure\x1b[0m") as logs, \
                    patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(tk.failures(tk.Context(HERE, "example/repo"), args(pr="2", limit=10)), 1)
            if fetched:
                logs.assert_called_once_with(tk.GH + ["api", "--allow-escape-sequences", "repos/example/repo/actions/jobs/42/logs"], HERE)
                self.assertIn("Error: failure", out.getvalue())
                self.assertNotIn("\x1b", out.getvalue())
            else:
                logs.assert_not_called()
                self.assertIn("logs not fetched", out.getvalue())

    def test_error_lines_strips_ansi_and_caps_output(self):
        matched = tk.error_lines("\x1b[31mError: red\x1b[0m\n" + "FAIL x\n" * 60)
        self.assertEqual(len(matched), 40)
        self.assertEqual(matched[0], "Error: red")

    def test_fail_never_fetches_superseded_failures(self):
        with patch.object(tk, "pr_data", return_value=parsed(2)), patch.object(tk, "gh") as api, \
                patch.object(tk, "run") as logs, patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(tk.failures(tk.Context(HERE), args(pr="2", limit=10)), 0)
        api.assert_not_called()
        logs.assert_not_called()
        self.assertEqual(out.getvalue(), "req_fail=0\n")


class GoTests(unittest.TestCase):
    def test_parse_full_keys(self):
        for value in ("TEAM-15", "team-15", "TeAm-15"):
            with self.subTest(value=value):
                self.assertEqual(tk.parse_key(value, []), "TEAM-15")

    def test_parse_number_uses_shared_worktree_team(self):
        trees = ["/repo/.worktrees/one/team-1", "/repo/.worktrees/two/TEAM-2",
                 "/repo/.worktrees/one/not-a-ticket", "/elsewhere/other-3"]
        self.assertEqual(tk.parse_key("15", trees), "TEAM-15")

    def test_parse_number_without_shared_team_is_usage_error(self):
        for trees in ([], ["/repo/.worktrees/one/team-1", "/repo/.worktrees/one/other-2"]):
            with self.subTest(trees=trees), self.assertRaises(tk.TkError) as error:
                tk.parse_key("15", trees)
            self.assertEqual(error.exception.code, 2)
            self.assertIn("tk go IGR-15", str(error.exception))

    def test_parse_invalid_key_is_usage_error(self):
        for value in ("", "TEAM", "-15", "TEAM-15/extra"):
            with self.subTest(value=value), self.assertRaises(tk.TkError) as error:
                tk.parse_key(value, [])
            self.assertEqual(error.exception.code, 2)

    def test_branch_key_filter_applies_to_merged_and_open_mentions(self):
        merged = {"headRefName": "owner/igr-15", "state": "MERGED", "headRefOid": "head"}
        branches = [("owner/igr-15", True), ("owner/IgR-15-slug", True),
                    ("owner/igr-150", False), ("owner/igr-16", False),
                    ("owner/notigr-15", False), ("owner/igr-15-", False)]
        for branch, belongs in branches:
            for state in ("MERGED", "OPEN"):
                with self.subTest(branch=branch, state=state):
                    candidate = {"headRefName": branch, "state": state, "headRefOid": "head",
                                 "title": "Follow-up for IGR-15", "body": "Related to IGR-15"}
                    selected = tk.prs_for_key("IGR-15", [candidate])
                    self.assertEqual(selected, [candidate] if belongs else [])
                    if state == "MERGED":
                        expected = "report" if belongs else "start"
                    else:
                        selected = tk.prs_for_key("IGR-15", [merged, candidate])
                        expected = "start" if belongs else "report"
                    self.assertEqual(tk.decide(False, False, None, selected), expected)

    def test_decide(self):
        merged = {"state": "MERGED", "headRefOid": "merged-head"}
        opened = {"state": "OPEN", "headRefOid": "open-head"}
        cases = [
            ("checkpoint first", True, True, "merged-head", [merged], "resume"),
            ("checkpoint with open PR", True, True, "open-head", [merged, opened], "resume"),
            ("existing merged HEAD", False, True, "merged-head", [merged], "report"),
            ("gone merged worktree", False, False, None, [merged], "report"),
            ("open blocks existing report", False, True, "merged-head", [merged, opened], "start"),
            ("open blocks gone report", False, False, None, [merged, opened], "start"),
            ("local work after merge", False, True, "new-head", [merged], "start"),
            ("new ticket", False, False, None, [], "start"),
            ("existing without PR", False, True, "head", [], "start"),
            ("closed is not merged", False, False, None, [{"state": "CLOSED"}], "start"),
        ]
        for name, checkpoint, exists, head, prs, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(tk.decide(checkpoint, exists, head, prs), expected)


class LifecycleTests(unittest.TestCase):
    def test_step_preserves_unrelated_fields_and_serializes_updates(self):
        with ticket_setup() as (root, tree):
            band = tree / "igr" / "state.json"
            band.parent.mkdir()
            original = {"ticket": "TEAM-7", "ticketUrl": "https://example/ticket", "custom": {"keep": 1},
                        "reviews": {"status": "done"}, "implement": {"status": "todo", "extra": True}}
            band.write_text(json.dumps(original))
            a = args(key="tEaM-7", owner="test", line="implement", status="running", pr=None,
                     dispatch=False, report=False, review=False, actual_minutes=None, ticket_url="https://example/new-ticket", note="new")
            with patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(tk.step(tk.Context(root), a), 0)
            state = json.loads(band.read_text())
            self.assertEqual(state["custom"], original["custom"])
            self.assertEqual(state["reviews"], original["reviews"])
            self.assertTrue(state["implement"]["extra"])
            self.assertEqual(state["implement"]["status"], "running")
            self.assertEqual(state["implement"]["note"], "new")
            self.assertEqual(state["ticketUrl"], "https://example/new-ticket")

    def test_prep_uses_worktree_igr_from_root_or_tree(self):
        with ticket_setup() as (root, tree):
            (root / "igr").mkdir()
            worker = {"name": "codex-7", "address": "opaque-worker", "kind": "codex",
                      "status": "idle", "session": "worker-session"}
            lead = {"name": "team-7", "address": "opaque-lead", "kind": "claude",
                    "status": "working", "session": "lead-session"}
            peers = [{**worker, "cwd": str(tree), "current": False},
                     {**lead, "cwd": str(root), "current": True},
                     {"name": "team-7", "address": "opaque-shell", "kind": None,
                      "status": "unknown", "session": None, "cwd": str(tree), "current": False}]
            with patch.object(tk.comm, "list_peers", return_value=peers):
                for cwd in (root, tree):
                    info = tk.prep(tk.Context(cwd), args(key="tEaM-7", owner=None))
                    self.assertEqual(info["worktree"], str(tree))
                    self.assertEqual(info["local"], str(tree / "igr"))
                    self.assertEqual(info["panes"], [worker, lead])

    def test_dispatch_and_late_report_close_same_estimate(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {
                "AGENT_ESTIMATES": str(root / "estimates.tsv")}), \
                patch("sys.stdout", new_callable=io.StringIO):
            base = ["--cwd", str(tree), "step", "TEAM-7", "implement"]
            self.assertEqual(tk.main(base + ["running", "--dispatch", "--agent", "codex", "--rounds", "1-2",
                                           "--task", "synthetic change", "--model", "test"]), 0)
            band = tree / "igr" / "state.json"
            state = json.loads(band.read_text())
            estimate_id = state["tk"]["estimates"]["implement"]
            state["implement"]["note"] = "visible progress"
            band.write_text(json.dumps(state))
            self.assertEqual(tk.main(base + ["done", "--report", "--actual-minutes", "7",
                                           "--note", "late report"]), 0)
            with (root / "estimates.tsv").open() as log:
                rows = list(csv.DictReader(log, delimiter="\t"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], estimate_id)
            self.assertEqual(rows[0]["actual_min"], "7")
            self.assertEqual(rows[0]["note"], "late report")
            self.assertEqual(json.loads(band.read_text())["tk"]["estimates"], {})
            self.assertEqual(json.loads(band.read_text())["implement"]["note"], "visible progress")
            self.assertEqual(tk.main(base + ["done", "--actual-minutes", "7"]), 2)

    def test_claude_review_rerun_and_codex_fixes_have_independent_timers(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {
                "AGENT_ESTIMATES": str(root / "estimates.tsv")}), \
                patch("sys.stdout", new_callable=io.StringIO):
            band = tree / "igr" / "state.json"
            band.parent.mkdir()
            band.write_text(json.dumps({"ticket": "TEAM-7", "pr": 42, "custom": "keep"}))
            base = ["--cwd", str(tree), "step", "TEAM-7", "reviews"]
            review = ["--dispatch", "--review", "--agent", "claude", "--task", "After-code review"]
            fixes = ["--dispatch", "--agent", "codex", "--rounds", "1-2", "--task", "synthetic fixes"]
            self.assertEqual(tk.main(base + ["running", *review]), 0)
            review_id = json.loads(band.read_text())["tk"]["estimates"]["claude-review"]
            self.assertEqual(tk.main(base + ["fixing", *fixes]), 0)
            ids = json.loads(band.read_text())["tk"]["estimates"]
            self.assertEqual(ids["claude-review"], review_id)
            fix_id = ids["reviews"]
            # A duplicate review fails before logging; neither timer is replaced.
            self.assertEqual(tk.main(base + ["fixing", *review]), 1)
            self.assertEqual(json.loads(band.read_text())["tk"]["estimates"], ids)
            self.assertEqual(tk.main(base + ["fixing", "--report", "--review", "--actual-minutes", "7"]), 0)
            self.assertEqual(json.loads(band.read_text())["tk"]["estimates"], {"reviews": fix_id})
            self.assertEqual(tk.main(base + ["fixing", *review]), 0)
            # Closing Codex first also leaves the rerun's timer alone.
            self.assertEqual(tk.main(base + ["running", "--report", "--actual-minutes", "11"]), 0)
            self.assertEqual(tk.main(base + ["done", "--report", "--review", "--actual-minutes", "3"]), 0)
            state = json.loads(band.read_text())
            self.assertEqual(state["tk"]["estimates"], {})
            self.assertEqual(state["custom"], "keep")
            with (root / "estimates.tsv").open() as f:
                rows = list(csv.DictReader(f, delimiter="\t"))
            self.assertEqual(len(rows), 3)
            reviews = [r for r in rows if r["agent"] == "claude-review"]
            self.assertEqual([r["actual_min"] for r in reviews], ["7", "3"])
            self.assertTrue(all(r["ticket"] == "TEAM-7" and r["task"] == "PR #42: After-code review" for r in reviews))
            run = next(r for r in rows if r not in reviews)
            self.assertEqual((run["id"], run["actual_min"]), (fix_id, "11"))

    def test_review_requires_reviews_line_dispatch_or_report_and_pr(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {
                "AGENT_ESTIMATES": str(root / "estimates.tsv")}), \
                patch("sys.stdout", new_callable=io.StringIO):
            base = ["--cwd", str(tree), "step", "TEAM-7"]
            invalid = [["implement", "running", "--dispatch", "--review", "--agent", "claude", "--task", "review"],
                       ["reviews", "running", "--review"],
                       ["reviews", "running", "--dispatch", "--review", "--agent", "claude", "--task", "review"]]
            for command in invalid:
                with self.subTest(command=command):
                    self.assertEqual(tk.main(base + command), 2)
            self.assertFalse((root / "estimates.tsv").exists())

    def test_review_with_explicit_pr_uses_verified_pr_metadata(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {
                "AGENT_ESTIMATES": str(root / "estimates.tsv")}), \
                patch.object(tk, "gh", return_value={"number": 43, "url": "https://example/pr/43"}), \
                patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(tk.main(["--cwd", str(tree), "--repo", "example/repo", "step", "TEAM-7", "reviews", "running", "--dispatch",
                                      "--review", "--agent", "claude", "--pr", "43", "--task", "review"]), 0)
            with (root / "estimates.tsv").open() as f:
                review = next(csv.DictReader(f, delimiter="\t"))
            self.assertEqual(review["task"], "PR #43: review")

    def test_dispatch_bad_rounds_are_usage_errors_without_state_or_log_writes(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {
                "AGENT_ESTIMATES": str(root / "estimates.tsv")}), \
                patch.object(tk, "run", wraps=tk.run) as commands, \
                patch("sys.stdout", new_callable=io.StringIO):
            base = ["--cwd", str(tree), "step", "TEAM-7", "implement", "running", "--dispatch",
                    "--agent", "codex", "--task", "synthetic", "--rounds"]
            for value in ["0-2", "3-2", "0", "1-inf"]:
                with self.subTest(value=value):
                    self.assertEqual(tk.main(base + [value]), 2)
            self.assertTrue(all(call.args[0][0] == "git" for call in commands.call_args_list))
            self.assertFalse((tree / "igr" / "state.json").exists())
            self.assertFalse((root / "estimates.tsv").exists())

    def test_dispatch_preserves_single_and_decimal_rounds(self):
        for value, expected in [("2", (2, 2)), ("0.0000001-0.0000002", (1e-7, 2e-7))]:
            with self.subTest(value=value), ticket_setup() as (root, tree), patch.dict(os.environ, {
                    "AGENT_ESTIMATES": str(root / "estimates.tsv")}), \
                    patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(tk.main(["--cwd", str(tree), "step", "TEAM-7", "implement", "running",
                                          "--dispatch", "--agent", "codex", "--task", "synthetic", "--rounds", value]), 0)
                with (root / "estimates.tsv").open() as f:
                    run = next(csv.DictReader(f, delimiter="\t"))
                self.assertEqual((float(run["rounds_low"]), float(run["rounds_high"])), expected)

    def test_close_proof_checks_head_merge_dirty_stale_and_unpushed(self):
        with tempfile.TemporaryDirectory() as folder, close_setup(Path(folder)) as setup:
            ctx, info, prs, git, git_api, api, panes = setup
            with patch.object(tk.comm, "list_peers", wraps=tk.comm.list_peers) as inventory:
                proof = tk.close_proof(ctx, info)
            self.assertEqual(proof["merge_commit"], "merge")
            git_api.assert_any_call("merge-base", "--is-ancestor", "merge", "origin")
            inventory.assert_called_once_with()
            lookups = [call.args[0] for call in api.call_args_list]
            self.assertEqual([("--head" in c, "--search" in c) for c in lookups], [(True, False), (False, True)])
            with patch.object(ctx, "git", return_value="dirty"), self.assertRaisesRegex(tk.TkError, "dirty"):
                tk.close_proof(ctx, info)
            with patch.object(tk, "gh", return_value=[{**prs[0], "headRefOid": "different"}]), \
                    self.assertRaisesRegex(tk.TkError, "unpushed"):
                tk.close_proof(ctx, info)
            with patch.object(ctx, "git", side_effect=lambda *cmd, **kw: "stale" if cmd[0] == "ls-remote" else git(*cmd, **kw)), \
                    self.assertRaisesRegex(tk.TkError, "stale"):
                tk.close_proof(ctx, info)

    def test_close_proof_matches_ticket_prs_on_suffixed_branches(self):
        with tempfile.TemporaryDirectory() as folder, close_setup(Path(folder)) as setup:
            ctx, info, prs, _, _, api, _ = setup
            reopened = {**prs[0], "number": 10, "headRefName": "owner/team-7-1"}
            other = {**prs[0], "number": 11, "headRefName": "owner/team-70", "state": "OPEN"}
            closed = {**prs[0], "number": 7, "state": "CLOSED", "headRefOid": "head"}
            api.side_effect = lambda argv, cwd: [closed] if "--head" in argv else [closed, reopened, other]
            self.assertEqual(tk.close_proof(ctx, info)["head"], "head")
            api.side_effect = lambda argv, cwd: [] if "--head" in argv else [{**reopened, "state": "OPEN"}]
            with self.assertRaisesRegex(tk.TkError, "open PRs"):
                tk.close_proof(ctx, info)
            api.side_effect = lambda argv, cwd: [closed] * (100 if "--search" in argv else 1)
            with self.assertRaisesRegex(tk.TkError, "truncated"):
                tk.close_proof(ctx, info)

    def test_close_allows_callers_own_pane_but_not_as_codex(self):
        with tempfile.TemporaryDirectory() as folder, close_setup(Path(folder).resolve()) as setup:
            ctx, info, _, _, _, _, panes = setup
            own = {"agent": "claude", "agent_status": "working", "cwd": folder, "pane_id": "w1:p1", "terminal_id": "term-own"}
            other = {"cwd": folder, "pane_id": "w1:p3", "terminal_id": "term-shell"}
            with patch.dict(os.environ, {"HERDR_PANE_ID": "w1:p1"}):
                panes.return_value = {"panes": [own]}
                self.assertIsNone(tk.close_proof(ctx, info)["pane"])
                panes.return_value = {"panes": [own, other]}
                with self.assertRaisesRegex(tk.TkError, "other panes"):
                    tk.close_proof(ctx, info)
                panes.return_value = {"panes": [{**own, "agent": "codex", "agent_status": "idle"}]}
                proof = tk.close_proof(ctx, info)
                self.assertEqual(proof["pane"], tk.comm._address("/synthetic/herdr.sock", "term-own"))
                with patch.object(tk, "prep", return_value=info), patch.object(tk, "close_proof", return_value=proof), \
                        self.assertRaisesRegex(tk.TkError, "own pane"):
                    tk.close(ctx, args(key="TEAM-7", owner=None, mode="apply"))
                panes.assert_called()

    def test_close_sees_root_and_descendant_agents_and_shells(self):
        with tempfile.TemporaryDirectory() as folder, close_setup(Path(folder).resolve()) as setup:
            ctx, info, _, _, _, _, panes = setup
            for cwd in (Path(folder), Path(folder) / "src"):
                with self.subTest(cwd=cwd):
                    agent = {"agent": "codex", "agent_status": "working", "cwd": str(cwd), "pane_id": "w1:p2", "terminal_id": "term-worker"}
                    panes.return_value = {"panes": [agent]}
                    with self.assertRaisesRegex(tk.TkError, "not idle"):
                        tk.close_proof(ctx, info)
                    agent["agent_status"] = "idle"
                    self.assertEqual(tk.close_proof(ctx, info)["pane"],
                                     tk.comm._address("/synthetic/herdr.sock", "term-worker"))
                    panes.return_value = {"panes": [{"cwd": str(cwd), "pane_id": "w1:p3", "terminal_id": "term-shell"}]}
                    with self.assertRaisesRegex(tk.TkError, "other panes"):
                        tk.close_proof(ctx, info)

    def test_close_outside_herdr_skips_pane_api(self):
        with tempfile.TemporaryDirectory() as folder, close_setup(Path(folder)) as setup:
            ctx, info, _, _, _, _, panes = setup
            with patch.dict(os.environ, {"HERDR_ENV": "0"}):
                self.assertIsNone(tk.close_proof(ctx, info)["pane"])
            panes.assert_not_called()

    def test_step_outside_git_and_prep_failure_are_json_errors(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(tk.main(["--cwd", folder, "--json", "step", "TEAM-1", "checks", "done"]), 3)
            self.assertEqual(json.loads(out.getvalue())["result"], "ERROR")
            out.seek(0); out.truncate()
            self.assertEqual(tk.main(["--cwd", folder, "prep", "TEAM-1"]), 3)
            self.assertEqual(json.loads(out.getvalue())["result"], "ERROR")

    def test_ticket_files_ignored_and_deleted_with_worktree(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {"HERDR_ENV": "0"}), \
                patch("sys.stdout", new_callable=io.StringIO):
            ctx = tk.Context(root)
            local = tree / "igr"
            local.mkdir()
            (local / "brief.md").write_text("synthetic brief\n")
            exclude = root / ".git" / "info" / "exclude"
            exclude.write_text(".worktrees/\n")
            self.assertIn("igr/", ctx.git("status", "--porcelain", cwd=tree))
            self.assertEqual(tk.main(["--cwd", str(tree), "step", "TEAM-7", "checks", "done"]), 3)
            self.assertFalse((local / "state.json").exists())
            exclude.write_text(".worktrees/\n/igr/\n")
            self.assertEqual(ctx.git("check-ignore", "igr", cwd=tree), "igr")
            self.assertEqual(tk.main(["--cwd", str(tree), "step", "TEAM-7", "checks", "done"]), 0)
            self.assertEqual(ctx.git("status", "--porcelain", cwd=tree), "")
            info = tk.prep(ctx, args(key="TEAM-7", owner=None))
            proof = {"pane": None, "branch": info["branch"], "worktree": str(tree), "head": "synthetic-head"}
            with patch.object(tk, "close_proof", return_value=proof):
                self.assertEqual(tk.close(ctx, args(key="TEAM-7", owner=None, mode="apply")), 0)
            self.assertFalse(tree.exists())
            self.assertFalse((root / "igr").exists())

    def test_root_ticket_exclude_keeps_nested_plugin_source_visible(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {"HERDR_ENV": "0"}), \
                patch("sys.stdout", new_callable=io.StringIO):
            ctx = tk.Context(tree)
            local = tree / "igr"
            local.mkdir()
            (local / "brief.md").write_text("synthetic brief\n")
            source = tree / "plugins" / "igr" / "new-hook.ts"
            source.parent.mkdir(parents=True)
            source.write_text("export const synthetic = true\n")
            exclude = root / ".git" / "info" / "exclude"
            exclude.write_text(".worktrees/\nigr/\n")
            self.assertEqual(ctx.git("status", "--porcelain"), "")
            self.assertEqual(tk.main(["--cwd", str(tree), "step", "TEAM-7", "checks", "done"]), 3)
            self.assertFalse((local / "state.json").exists())
            exclude.write_text(".worktrees/\n/igr/\n")
            self.assertEqual(tk.main(["--cwd", str(tree), "step", "TEAM-7", "checks", "done"]), 0)
            self.assertEqual(ctx.git("status", "--porcelain"), "?? plugins/")
            with self.assertRaises(tk.TkError):
                ctx.git("check-ignore", "--quiet", str(source))
            info = tk.prep(ctx, args(key="TEAM-7", owner=None))
            with patch.object(tk, "gh") as api, self.assertRaisesRegex(tk.TkError, "dirty"):
                tk.close_proof(ctx, info)
            api.assert_not_called()
            ctx.git("add", "plugins/igr/new-hook.ts")
            self.assertEqual(ctx.git("diff", "--cached", "--name-only"), "plugins/igr/new-hook.ts")

    def test_non_igor_worktree_path_from_prep_through_close(self):
        with ticket_setup("Alex Example") as (root, tree), patch.dict(os.environ, {"HERDR_ENV": "0"}), \
                patch("sys.stdout", new_callable=io.StringIO):
            ctx = tk.Context(root)
            info = tk.prep(ctx, args(key="TEAM-7", owner=None))
            self.assertEqual(tree, root / ".worktrees" / "alex" / "team-7")
            self.assertEqual(info["worktree"], str(tree))
            self.assertEqual(info["local"], str(tree / "igr"))
            self.assertEqual(tk.main(["--cwd", str(tree), "step", "TEAM-7", "checks", "done"]), 0)
            self.assertTrue((Path(info["local"]) / "state.json").exists())
            self.assertFalse((root / ".worktrees" / "igor").exists())
            owner = tree.parent.name
            ctx.git("config", "user.name", "Different Example")
            def proof(_ctx, selected):
                self.assertEqual(selected["worktree"], str(tree))
                return {"pane": None, "branch": selected["branch"], "worktree": str(tree), "head": "synthetic-head"}
            with patch.object(tk, "close_proof", side_effect=proof):
                self.assertEqual(tk.close(ctx, args(key="TEAM-7", owner=owner, mode="check")), 0)
                self.assertTrue(tree.exists())
                self.assertEqual(tk.close(ctx, args(key="TEAM-7", owner=owner, mode="apply")), 0)
            self.assertFalse(tree.exists())

    def test_go_passes_model_to_claude(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {"HERDR_ENV": "0"}):
            (tree / "igr").mkdir()
            (tree / "igr" / "resume.md").write_text("checkpoint\n")
            before = os.getcwd()
            try:
                for extra, flags in (([], []), (["--model", "sonnet"], ["--model", "sonnet"])):
                    with self.subTest(extra=extra), patch.object(tk.os, "execvp") as launch:
                        self.assertEqual(tk.main(["--cwd", str(root), "go", "TEAM-7", *extra]), 0)
                        launch.assert_called_once_with(
                            "claude", ["claude", *flags, "/igr:ticket resume TEAM-7"])
            finally:
                os.chdir(before)

    def test_go_without_origin_starts_from_local_default_branch(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"HERDR_ENV": "0"}):
            root = Path(folder).resolve() / "repo"
            root.mkdir()
            ctx = tk.Context(root)
            ctx.git("init", "-b", "main")
            ctx.git("config", "user.name", "Owner Example")
            ctx.git("config", "user.email", "owner@example.invalid")
            ctx.git("commit", "--allow-empty", "-m", "test: initial fixture")
            info = tk.prep(ctx, args(key="TEAM-7", owner=None))
            self.assertEqual((info["remote"], info["default_branch"]), (False, "main"))
            before = os.getcwd()
            try:
                with patch.object(tk, "gh") as api, patch.object(tk.os, "execvp") as launch:
                    self.assertEqual(tk.main(["--cwd", str(root), "go", "TEAM-7"]), 0)
                api.assert_not_called()
                launch.assert_called_once_with("claude", ["claude", "/igr:ticket start TEAM-7"])
            finally:
                os.chdir(before)
            tree = Path(info["worktree"])
            self.assertEqual(ctx.git("branch", "--show-current", cwd=tree), "owner/team-7")
            self.assertEqual(ctx.git("rev-parse", "HEAD", cwd=tree), ctx.git("rev-parse", "main"))

    def test_close_apply_from_inside_the_ticket_worktree(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {"HERDR_ENV": "0"}), \
                patch("sys.stdout", new_callable=io.StringIO):
            before = os.getcwd()
            os.chdir(tree / "")
            try:
                def proof(ctx, selected):
                    self.assertEqual(ctx.cwd, tree)
                    return {"pane": None, "branch": selected["branch"], "worktree": selected["worktree"], "head": "h"}
                with patch.object(tk, "close_proof", side_effect=proof):
                    self.assertEqual(tk.main(["close", "TEAM-7", "apply"]), 0)
            finally:
                os.chdir(before)
            self.assertFalse(tree.exists())
            self.assertNotIn("team-7", tk.Context(root).git("branch", "--list"))

    def test_nondefault_keys_and_remote_formats(self):
        self.assertEqual(tk.ticket_key("Abc2-123"), "ABC2-123")
        with self.assertRaises(tk.TkError):
            tk.ticket_key("../escape")
        for remote in ("git@github.com:owner/project.git", "https://github.com/owner/project.git",
                       "ssh://git@github.com/owner/project.git"):
            ctx = tk.Context(HERE)
            with patch.object(ctx, "git", return_value=remote):
                self.assertEqual(ctx.slug(), "owner/project")


def call(ticket, provider, model, context, output, at="2026-01-02T10:30:00+00:00"):
    return {"type": "call", "ticket": ticket, "provider": provider, "model": model,
            "context_tokens": context, "output_tokens": output, "timestamp": at}


class FakeUsage:
    def __init__(self, rows):
        self.rows, self.windows = rows, []

    def collect(self, start=None, end=None):
        self.windows.append((start, end))
        return self.rows, {}


PRIOR = {"ticket": "TEAM-1", "repo": "repo", "route": "bounded", "intake": "x", "approval": "y",
         "plan_rows": "4", "est_lines": "100-300", "actual_lines": "+10/-0", "files": "1",
         "T": "4000000 claude/m=4000000", "steps": "20 claude/m=20", "out": "6000 claude/m=6000",
         "R": "1", "C": "0", "X": "1", "D": "0", "judgment_findings": "0", "fast_findings": "2",
         "review_threads": "1", "fix_rounds": "1", "events": "X: trimmed -> cut question"}


class DesignNumbersTests(unittest.TestCase):
    def design(self, tree, *extra):
        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = tk.main(["--cwd", str(tree), "design", "TEAM-7", *extra])
        return code, out.getvalue()

    def test_design_records_fields_and_events_and_keeps_the_band(self):
        with ticket_setup() as (root, tree):
            band = tree / "igr" / "state.json"
            band.parent.mkdir()
            band.write_text(json.dumps({"ticket": "TEAM-7", "implement": {"status": "done"}}))
            self.assertEqual(self.design(tree, "--route", "bounded", "--intake", "2026-01-02T10:00:00Z",
                                         "--approval", "2026-01-02T12:00+02:00", "--rounds", "2")[0], 0)
            code, line = self.design(tree, "--event", "C", "--cause", "field lost\tin shape",
                                     "--caught-at", "Before code step 1")
            self.assertEqual(code, 0)
            self.assertIn("C=1", line)
            state = json.loads(band.read_text())
            self.assertEqual(state["implement"], {"status": "done"})
            design = state["design"]
            self.assertEqual((design["route"], design["intake"], design["approval"], design["rounds"]),
                             ("bounded", "2026-01-02T10:00Z", "2026-01-02T10:00Z", 2))
            self.assertEqual(design["events"][0]["type"], "C")
            self.assertEqual(design["events"][0]["cause"], "field lost in shape")
            self.assertTrue(design["events"][0]["at"].endswith("Z"))
            self.assertEqual(self.design(tree, "--event", "X", "--cause", "only cause")[0], 2)
            self.assertEqual(self.design(tree, "--cause", "no event", "--caught-at", "step")[0], 2)
            self.assertEqual(self.design(tree, "--intake", "2026-01-02T10:00")[0], 2)
            self.assertEqual(len(json.loads(band.read_text())["design"]["events"]), 1)

    def test_numbers_logs_one_row_compares_same_route_and_refuses_duplicates(self):
        with ticket_setup() as (root, tree):
            log = root / "design-numbers.tsv"
            with log.open("w") as f:
                writer = csv.DictWriter(f, tk.DESIGN_COLUMNS, delimiter="\t")
                writer.writeheader()
                writer.writerow(PRIOR)
                writer.writerow({**PRIOR, "ticket": "TEAM-2", "route": "trivial"})
            self.design(tree, "--route", "bounded", "--intake", "2026-01-02T10:00Z",
                        "--approval", "2026-01-02T12:00Z", "--rounds", "2")
            self.design(tree, "--event", "X", "--cause", "cut a test", "--caught-at", "cut question")
            self.design(tree, "--event", "D", "--cause", "unasked guard", "--caught-at", "brief")
            usage = FakeUsage([call("TEAM-7", "claude", "opus", 1000, 10),
                               call("TEAM-7", "claude", "opus", 3000, 30),
                               call("TEAM-7", "codex", "sol", 500, 5),
                               call("TEAM-8", "claude", "opus", 9999, 99),
                               {"type": "event", "ticket": "TEAM-7"}])
            pr = {"additions": 12, "deletions": 40, "changedFiles": 3}
            command = ["--cwd", str(tree), "numbers", "TEAM-7", "--pr", "5", "--plan-rows", "6",
                       "--est-lines", "50-150", "--judgment", "2", "--fast", "4", "--fix-rounds", "1"]
            with patch.dict(os.environ, {"DESIGN_NUMBERS": str(log)}), \
                    patch.object(tk, "usage_engine", return_value=usage), \
                    patch.object(tk.Context, "slug", return_value="example/repo"), \
                    patch.object(tk, "gh", return_value=pr), \
                    patch.object(tk, "pr_data", return_value={"threads": [{}, {}]}):
                with patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(tk.main(command + ["--dry-run"]), 0)
                self.assertIn("same-route median", out.getvalue())
                self.assertEqual(len(log.read_text().splitlines()), 3)
                with patch("sys.stdout", new_callable=io.StringIO):
                    self.assertEqual(tk.main(command), 0)
                    self.assertEqual(tk.main(command), 1)
            with log.open() as f:
                rows = list(csv.DictReader(f, delimiter="\t"))
            self.assertEqual(len(rows), 3)
            row = rows[-1]
            self.assertEqual(usage.windows[0][0].isoformat(), "2026-01-02T10:00:00+00:00")
            self.assertEqual(row["T"], "4545 claude/opus=4040 codex/sol=505")
            self.assertEqual(row["steps"], "3 claude/opus=2 codex/sol=1")
            self.assertEqual(row["out"], "45 claude/opus=40 codex/sol=5")
            self.assertEqual((row["repo"], row["actual_lines"], row["files"], row["review_threads"]),
                             ("repo", "+12/-40", "3", "2"))
            self.assertEqual((row["R"], row["C"], row["X"], row["D"]), ("2", "0", "1", "1"))
            self.assertEqual(row["events"], "X: cut a test -> cut question | D: unasked guard -> brief")

    def test_numbers_needs_the_design_record(self):
        with ticket_setup() as (root, tree), patch.dict(os.environ, {"DESIGN_NUMBERS": str(root / "log.tsv")}):
            with patch("sys.stdout", new_callable=io.StringIO):
                code = tk.main(["--cwd", str(tree), "numbers", "TEAM-7", "--pr", "5", "--plan-rows", "1",
                                "--est-lines", "1-2", "--judgment", "0", "--fast", "0", "--fix-rounds", "0"])
            self.assertEqual(code, 2)
            self.assertFalse((root / "log.tsv").exists())


if __name__ == "__main__":
    unittest.main()
