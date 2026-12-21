"""The shared gh-call helper retries transient GitHub errors and nothing else (FT-1265).

A fake ``gh`` on PATH answers from a script of (exit code, stderr) steps and
counts its calls; ``time.sleep`` is replaced so no test waits."""
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from forge import ghcall
from forge.cause import publish as CAUSE
from forge.scrub_redteam import publish as SCRUB

BAD_GATEWAY = 'error connecting to api.github.com\nHTTP 502: Bad Gateway (https://api.github.com/graphql)\n'


class FakeGh:
    """steps: list of (rc, stdout, stderr); the last one repeats."""

    def __init__(self, td, steps):
        self.dir = Path(tempfile.mkdtemp(dir=td))
        self.count = self.dir / "count"
        self.count.write_text("0")
        lines = ["#!/bin/sh", f'n=$(cat "{self.count}"); n=$((n+1)); echo $n > "{self.count}"', 'case $n in']
        for i, (rc, out, err) in enumerate(steps, 1):
            pat = f"{i}" if i < len(steps) else "*"
            lines.append(f"{pat}) printf '%s' '{out}'; printf '%s' '{err}' >&2; exit {rc};;")
        lines.append("esac")
        gh = self.dir / "gh"
        gh.write_text("\n".join(lines) + "\n")
        gh.chmod(0o755)

    def env(self):
        return {"PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}"}

    def calls(self):
        return int(self.count.read_text())


class GhCallTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        p = mock.patch.object(ghcall.time, "sleep")
        self.sleep = p.start()
        self.addCleanup(p.stop)

    def fake(self, steps):
        f = FakeGh(self.td.name, steps)
        p = mock.patch.dict(os.environ, f.env())
        p.start()
        self.addCleanup(p.stop)
        return f

    def test_502_once_then_success(self):
        f = self.fake([(1, "", BAD_GATEWAY), (0, "[]", "")])
        r = ghcall.call(["gh", "issue", "list"])
        self.assertEqual((r.returncode, r.stdout), (0, "[]"))
        self.assertEqual(f.calls(), 2)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [5])

    def test_publish_helper_survives_a_502(self):
        f = self.fake([(1, "", BAD_GATEWAY), (0, "ok", "")])
        self.assertEqual(SCRUB.gh(["issue", "list", "--repo", "o/r"]), "ok")
        self.assertEqual(f.calls(), 2)
        f2 = self.fake([(1, "", "HTTP 503: Service Unavailable\n"), (0, "ok", "")])
        self.assertEqual(CAUSE.run(["gh", "issue", "list"]), "ok")
        self.assertEqual(f2.calls(), 2)

    def test_404_is_not_retried(self):
        f = self.fake([(1, "", "HTTP 404: Not Found (https://api.github.com/repos/o/r)\n"), (0, "ok", "")])
        with self.assertRaises(RuntimeError) as cm:
            SCRUB.gh(["issue", "view", "9", "--repo", "o/r"])
        self.assertIn("404", str(cm.exception))
        self.assertEqual(f.calls(), 1)
        self.sleep.assert_not_called()

    def test_other_4xx_are_not_retried(self):
        for code in ("401", "403", "422"):
            f = self.fake([(1, "", f"HTTP {code}: nope\n"), (0, "ok", "")])
            self.assertEqual(ghcall.call(["gh", "issue", "list"]).returncode, 1)
            self.assertEqual(f.calls(), 1, code)
        self.sleep.assert_not_called()

    def test_502_four_times_finally_raises(self):
        f = self.fake([(1, "", BAD_GATEWAY)])
        with self.assertRaises(RuntimeError) as cm:
            SCRUB.gh(["issue", "list", "--repo", "o/r"])
        self.assertIn("502", str(cm.exception))
        self.assertEqual(f.calls(), 4)  # the first try and three retries
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [5, 15, 45])

    def test_429_honours_retry_after(self):
        f = self.fake([(1, "", "HTTP 429: rate limited\nretry-after: 7\n"), (0, "ok", "")])
        self.assertEqual(ghcall.call(["gh", "issue", "list"]).returncode, 0)
        self.assertEqual(f.calls(), 2)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [7])

    def test_429_without_hint_uses_backoff_and_hint_is_capped(self):
        self.fake([(1, "", "HTTP 429: slow down\n"), (0, "ok", "")])
        ghcall.call(["gh", "issue", "list"])
        self.assertEqual(self.sleep.call_args_list[0].args[0], 5)
        self.sleep.reset_mock()
        self.fake([(1, "", "HTTP 429\nRetry-After: 9999\n"), (0, "ok", "")])
        ghcall.call(["gh", "issue", "list"])
        self.assertEqual(self.sleep.call_args_list[0].args[0], ghcall.RETRY_AFTER_CAP)

    def test_connection_reset_is_retried(self):
        f = self.fake([(1, "", "read tcp 10.0.0.1:1->10.0.0.2:443: connection reset by peer\n"), (0, "ok", "")])
        self.assertEqual(ghcall.call(["gh", "issue", "list"]).returncode, 0)
        self.assertEqual(f.calls(), 2)

    def test_hung_call_times_out_and_retries(self):
        seen = []

        def flaky(args, **kw):
            seen.append(kw.get("timeout"))
            if len(seen) == 1:
                raise subprocess.TimeoutExpired(args, kw["timeout"])
            return subprocess.CompletedProcess(args, 0, "fine", "")

        with mock.patch.object(ghcall.subprocess, "run", flaky):
            r = ghcall.call(["gh", "issue", "list"], timeout=3)
        self.assertEqual(r.stdout, "fine")
        self.assertEqual(seen, [3, 3])

    def test_not_gh_runs_once(self):
        calls = []

        def fail(args, **kw):
            calls.append(args)
            return subprocess.CompletedProcess(args, 1, "", BAD_GATEWAY)

        with mock.patch.object(ghcall.subprocess, "run", fail):
            self.assertEqual(ghcall.call(["git", "push"]).returncode, 1)
        self.assertEqual(len(calls), 1)

    def test_stdin_is_passed_on_every_try(self):
        f = self.fake([(1, "", BAD_GATEWAY), (0, "ok", "")])
        self.assertEqual(ghcall.call(["gh", "issue", "edit"], input="body").returncode, 0)
        self.assertEqual(f.calls(), 2)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class WriteSafetyTests(unittest.TestCase):
    """A write that failed may still have happened: look before retrying (FT-1265)."""

    def setUp(self):
        self.sleep = mock.patch.object(ghcall.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)
        self.log = []
        self.script = {}  # key -> list of (rc, out, err); last repeats

    def fake_run(self, args, **kw):
        key = " ".join(args[1:3])
        self.log.append((key, list(args)))
        steps = self.script.get(key, [(0, "", "")])
        n = sum(1 for k, _ in self.log if k == key)
        rc, out, err = steps[min(n, len(steps)) - 1]
        return subprocess.CompletedProcess(args, rc, out, err)

    def run_call(self, args, **kw):
        with mock.patch.object(ghcall.subprocess, "run", self.fake_run):
            return ghcall.call(args, **kw)

    def count(self, key):
        return sum(1 for k, _ in self.log if k == key)

    ISSUE = ["gh", "issue", "create", "--repo", "o/r", "--title", "T one", "--body", "b"]

    def test_create_that_502s_but_was_made_is_not_made_twice(self):
        self.script["issue create"] = [(1, "", BAD_GATEWAY), (0, "https://x/issues/9\n", "")]
        self.script["issue list"] = [(0, json.dumps([{"number": 9, "title": "T one", "url": "https://x/issues/9",
                                                        "createdAt": now_iso()}]), "")]
        r = self.run_call(self.ISSUE)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "https://x/issues/9"))
        self.assertEqual(self.count("issue create"), 1)

    def test_create_that_502s_and_was_not_made_is_retried(self):
        self.script["issue create"] = [(1, "", BAD_GATEWAY), (0, "https://x/issues/10\n", "")]
        self.script["issue list"] = [(0, "[]", "")]
        r = self.run_call(self.ISSUE)
        self.assertEqual(r.stdout.strip(), "https://x/issues/10")
        self.assertEqual(self.count("issue create"), 2)

    def test_an_old_issue_with_the_same_title_does_not_count(self):
        self.script["issue create"] = [(1, "", BAD_GATEWAY), (0, "new\n", "")]
        self.script["issue list"] = [(0, json.dumps([{"number": 3, "title": "T one", "url": "old",
                                                        "createdAt": "2020-01-01T00:00:00Z"}]), "")]
        self.assertEqual(self.run_call(self.ISSUE).stdout, "new\n")
        self.assertEqual(self.count("issue create"), 2)

    def test_create_that_times_out_is_checked_too(self):
        self.script["issue create"] = [(124, "", "gh timed out after 300s"), (0, "again\n", "")]
        self.script["issue list"] = [(0, json.dumps([{"number": 4, "title": "T one", "url": "made",
                                                        "createdAt": now_iso()}]), "")]
        self.assertEqual(self.run_call(self.ISSUE).stdout, "made\n")
        self.assertEqual(self.count("issue create"), 1)

    def test_create_with_connection_refused_is_retried_without_a_look(self):
        self.script["issue create"] = [(1, "", "dial tcp 1.2.3.4:443: connect: connection refused\n"),
                                       (0, "ok\n", "")]
        self.assertEqual(self.run_call(self.ISSUE).stdout, "ok\n")
        self.assertEqual(self.count("issue create"), 2)
        self.assertEqual(self.count("issue list"), 0)

    def test_failed_look_means_no_blind_retry(self):
        self.script["issue create"] = [(1, "", BAD_GATEWAY), (0, "dup\n", "")]
        self.script["issue list"] = [(1, "", "HTTP 403: nope\n")]
        self.assertEqual(self.run_call(self.ISSUE).returncode, 1)
        self.assertEqual(self.count("issue create"), 1)

    def test_pr_create_looks_for_the_head_branch(self):
        self.script["pr create"] = [(1, "", "HTTP 504: Gateway Timeout\n"), (0, "dup\n", "")]
        self.script["pr list"] = [(0, json.dumps([{"url": "https://x/pull/5", "createdAt": now_iso()}]), "")]
        r = self.run_call(["gh", "pr", "create", "--repo", "o/r", "--draft", "--head", "forge/b", "--title", "t"])
        self.assertEqual(r.stdout.strip(), "https://x/pull/5")
        self.assertEqual(self.count("pr create"), 1)
        pl = [a for k, a in self.log if k == "pr list"][0]
        self.assertIn("forge/b", pl)

    def test_comment_rechecks_the_last_comments_for_the_body(self):
        self.script["issue comment"] = [(1, "", BAD_GATEWAY), (0, "", "")]
        self.script["issue view"] = [(0, json.dumps({"comments": [
            {"body": "something else", "createdAt": now_iso()},
            {"body": "hello there\n", "createdAt": now_iso()}]}), "")]
        r = self.run_call(["gh", "issue", "comment", "7", "--repo", "o/r", "--body", "hello there"])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.count("issue comment"), 1)

    def test_comment_not_there_is_retried(self):
        self.script["issue comment"] = [(1, "", BAD_GATEWAY), (0, "", "")]
        self.script["issue view"] = [(0, json.dumps({"comments": [{"body": "other", "createdAt": now_iso()}]}), "")]
        self.run_call(["gh", "issue", "comment", "7", "--repo", "o/r", "--body", "hello"])
        self.assertEqual(self.count("issue comment"), 2)

    def test_state_edits_retry_normally(self):
        self.script["issue edit"] = [(1, "", BAD_GATEWAY), (0, "", "")]
        self.assertEqual(self.run_call(["gh", "issue", "edit", "7", "--repo", "o/r", "--body", "x"]).returncode, 0)
        self.assertEqual(self.count("issue edit"), 2)
        self.assertEqual(self.count("issue view"), 0)

    def test_label_create_already_exists_is_success(self):
        self.script["label create"] = [(1, "", 'label with name "forge" already exists; use `--force` to update\n')]
        r = self.run_call(["gh", "label", "create", "forge", "--repo", "o/r"])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.count("label create"), 1)

    def test_label_create_502_is_retried(self):
        self.script["label create"] = [(1, "", BAD_GATEWAY), (0, "", "")]
        self.assertEqual(self.run_call(["gh", "label", "create", "forge", "--repo", "o/r"]).returncode, 0)
        self.assertEqual(self.count("label create"), 2)

    def test_api_writes_are_not_blindly_retried_but_gets_are(self):
        self.script["api -X"] = [(1, "", BAD_GATEWAY), (0, "", "")]
        self.assertEqual(self.run_call(["gh", "api", "-X", "POST", "repos/o/r/issues"]).returncode, 1)
        self.assertEqual(self.count("api -X"), 1)
        self.script["api repos/o/r/issues"] = [(1, "", BAD_GATEWAY), (0, "[]", "")]
        self.assertEqual(self.run_call(["gh", "api", "repos/o/r/issues"]).returncode, 0)
        self.assertEqual(self.count("api repos/o/r/issues"), 2)

    def test_kinds(self):
        k = ghcall.kind_of
        self.assertEqual(k(["gh", "issue", "list"]), "read")
        self.assertEqual(k(["gh", "run", "list"]), "read")
        self.assertEqual(k(["gh", "repo", "clone", "o/r"]), "read")
        self.assertEqual(k(["gh", "issue", "reopen", "1"]), "edit")
        self.assertEqual(k(["gh", "api", "x", "-f", "a=b"]), "write")
        self.assertEqual(k(["gh", "api", "x"]), "read")


if __name__ == "__main__":
    unittest.main()
