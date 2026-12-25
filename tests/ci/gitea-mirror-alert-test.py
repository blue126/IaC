#!/usr/bin/env python3
"""Behavior of the GitHub mirror alert script of the gitea role, with a fake curl."""

from pathlib import Path
import json
import os
import subprocess
import tempfile
import time
import unittest


ROLE = Path(__file__).resolve().parents[2] / "ansible/roles/gitea"
SCRIPT = ROLE / "files/gitea-github-mirror-alert.sh"
KEY = "fixture" * 3


class MirrorAlertTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        work = Path(self.temporary.name)
        self.state, self.sent, self.argv, shims = work / "state", work / "sent", work / "argv", work / "bin"
        self.state.mkdir()
        shims.mkdir()
        (shims / "curl").write_text(
            f'#!/bin/bash\nprintf "%s\\n" "$@" >> "{self.argv}"\n[[ -z "${{CURL_FAILS:-}}" ]] || exit 22\n'
            f'cat >> "{self.sent}"\necho >> "{self.sent}"\n')
        (shims / "curl").chmod(0o755)
        self.env = {**os.environ, "PATH": f"{shims}:{os.environ['PATH']}", "STATE_DIRECTORY": str(self.state), "BARK_KEY": KEY}

    def run_script(self, result, **env):
        return subprocess.run([SCRIPT], env={**self.env, "SERVICE_RESULT": result, **env}, text=True, capture_output=True)

    def ago(self, name, seconds):
        (self.state / name).write_text(f"{int(time.time()) - seconds}\n")

    def titles(self):
        return [json.loads(line)["title"] for line in self.sent.read_text().splitlines()] if self.sent.exists() else []

    def files(self):
        return sorted(path.name for path in self.state.iterdir())

    def test_a_short_outage_is_silent(self):
        self.assertEqual(self.run_script("exit-code").returncode, 0)
        self.assertEqual(self.files(), ["failing-since"])
        self.ago("failing-since", 500)
        self.assertEqual(self.run_script("exit-code").returncode, 0)
        self.assertEqual(self.run_script("success").returncode, 0)
        self.assertEqual((self.titles(), self.files()), ([], []))

    def test_a_long_outage_alerts_once_then_every_four_hours_then_recovers(self):
        self.ago("failing-since", 700)
        for _ in range(3):
            self.assertEqual(self.run_script("timeout").returncode, 0)
        self.assertEqual(self.titles(), ["GitHub 镜像推送失败"])
        self.ago("failing-since", 15200)
        self.ago("alerted-at", 14500)
        self.assertEqual(self.run_script("exit-code").returncode, 0)
        self.assertEqual(len(self.titles()), 2)
        for _ in range(2):
            self.assertEqual(self.run_script("success").returncode, 0)
        self.assertEqual(self.titles()[2:], ["GitHub 镜像已恢复"])
        self.assertEqual(self.files(), [])

    def test_an_unsent_message_is_retried(self):
        self.ago("failing-since", 700)
        self.assertNotEqual(self.run_script("exit-code", CURL_FAILS="1").returncode, 0)
        self.assertEqual(self.files(), ["failing-since"])
        self.assertEqual(self.run_script("exit-code").returncode, 0)
        self.assertNotEqual(self.run_script("success", CURL_FAILS="1").returncode, 0)
        self.assertEqual(self.files(), ["alerted-at", "failing-since"])
        self.assertEqual(self.run_script("success").returncode, 0)
        self.assertEqual(self.titles(), ["GitHub 镜像推送失败", "GitHub 镜像已恢复"])

    def test_a_missing_key_fails_and_damaged_state_does_not(self):
        self.ago("failing-since", 700)
        self.assertNotEqual(self.run_script("exit-code", BARK_KEY="").returncode, 0)
        (self.state / "failing-since").write_text("garbage\n")
        self.assertEqual(self.run_script("exit-code").returncode, 0)
        self.assertEqual(self.titles(), [])

    def test_the_key_stays_out_of_argv_and_output(self):
        self.ago("failing-since", 700)
        result = self.run_script("exit-code")
        self.assertEqual(json.loads(self.sent.read_text())["device_key"], KEY)
        self.assertNotIn(KEY, self.argv.read_text() + result.stdout + result.stderr)

    def test_the_unit_runs_it_after_every_push(self):
        unit = (ROLE / "templates/gitea-github-mirror.service.j2").read_text()
        # "-": a failed alert must not turn a successful push into a failed unit.
        self.assertIn("\nExecStopPost=-/usr/local/bin/gitea-github-mirror-alert\n", unit)
        self.assertIn("\nStateDirectory=gitea-github-mirror\n", unit)


if __name__ == "__main__":
    unittest.main()
