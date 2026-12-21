"""The shared gh-call helper retries transient GitHub errors and nothing else (FT-1265).

A fake ``gh`` on PATH answers from a script of (exit code, stderr) steps and
counts its calls; ``time.sleep`` is replaced so no test waits."""
import os
import subprocess
import tempfile
import unittest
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
            self.assertEqual(ghcall.call(["gh", "x"]).returncode, 1)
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
        self.assertEqual(ghcall.call(["gh", "x"]).returncode, 0)
        self.assertEqual(f.calls(), 2)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [7])

    def test_429_without_hint_uses_backoff_and_hint_is_capped(self):
        self.fake([(1, "", "HTTP 429: slow down\n"), (0, "ok", "")])
        ghcall.call(["gh", "x"])
        self.assertEqual(self.sleep.call_args_list[0].args[0], 5)
        self.sleep.reset_mock()
        self.fake([(1, "", "HTTP 429\nRetry-After: 9999\n"), (0, "ok", "")])
        ghcall.call(["gh", "x"])
        self.assertEqual(self.sleep.call_args_list[0].args[0], ghcall.RETRY_AFTER_CAP)

    def test_connection_reset_is_retried(self):
        f = self.fake([(1, "", "read tcp 10.0.0.1:1->10.0.0.2:443: connection reset by peer\n"), (0, "ok", "")])
        self.assertEqual(ghcall.call(["gh", "x"]).returncode, 0)
        self.assertEqual(f.calls(), 2)

    def test_hung_call_times_out_and_retries(self):
        seen = []

        def flaky(args, **kw):
            seen.append(kw.get("timeout"))
            if len(seen) == 1:
                raise subprocess.TimeoutExpired(args, kw["timeout"])
            return subprocess.CompletedProcess(args, 0, "fine", "")

        with mock.patch.object(ghcall.subprocess, "run", flaky):
            r = ghcall.call(["gh", "x"], timeout=3)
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


if __name__ == "__main__":
    unittest.main()
