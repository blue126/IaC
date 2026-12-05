#!/usr/bin/env python3
"""Hermetic test of scripts/ha-t7910-sync.sh against a fake Home Assistant.

A stub `ssh` on PATH runs the remote command locally with /config rewritten to
a temporary directory; `sudo` and `ha` are stubs too. Nothing leaves the host.
"""

from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/ha-t7910-sync.sh"
FILES = ("scripts/t7910_engine.py", "packages/t7910-power.yaml", "packages/t7910-coordinator.yaml")

SSH_STUB = """#!/bin/bash
# Drop ssh options and the target, then run the remote command locally.
[[ -n "${FAKE_SSH_FAIL:-}" ]] && { echo "ssh: connect to host: unreachable" >&2; exit 255; }
while [[ "$1" == -* ]]; do [[ "$1" == -F || "$1" == -o ]] && shift; shift; done
shift
# Map the fake root back so output paths read /config, as on the real host.
set -o pipefail
bash -c "${*//\\/config/${FAKE_HA_ROOT}/config}" | sed "s#${FAKE_HA_ROOT}/config#/config#g"
"""
SUDO_STUB = """#!/bin/bash
while [[ "$1" == -n || "$1" == -i ]]; do shift; done
exec "$@"
"""
HA_STUB = """#!/bin/bash
echo "$*" >>"${FAKE_HA_ROOT}/ha-calls"
"""
SHA_STUB = """#!/bin/bash
for f; do printf '%s  %s\\n' "$(shasum -a 256 <"$f" | awk '{print $1}')" "$f"; done
"""


class SyncScript(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for name, body in (("ssh", SSH_STUB), ("sudo", SUDO_STUB), ("ha", HA_STUB), ("sha256sum", SHA_STUB)):
            stub = bin_dir / name
            stub.write_text(body)
            stub.chmod(0o755)
        self.config = self.tmp / "config"
        for name in FILES:
            target = self.config / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / "homeassistant" / name, target)
        self.env = dict(os.environ, PATH="%s:%s" % (bin_dir, os.environ["PATH"]), FAKE_HA_ROOT=str(self.tmp))
        # A throwaway repository with the files committed, so deploy's
        # clean-HEAD gate does not depend on the state of this checkout.
        self.repo = self.tmp / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        shutil.copy2(SCRIPT, self.repo / "scripts/ha-t7910-sync.sh")
        for name in FILES:
            target = self.repo / "homeassistant" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / "homeassistant" / name, target)
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "fixture")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, env=self.env)

    def run_script(self, *args, **extra_env):
        env = dict(self.env, **extra_env)
        return subprocess.run(["bash", str(self.repo / "scripts/ha-t7910-sync.sh"), *args],
                              env=env, capture_output=True, text=True)

    def snapshot(self):
        return {p.relative_to(self.config): p.read_bytes() for p in self.config.rglob("*") if p.is_file()}

    def test_check_in_sync(self):
        result = self.run_script("check")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in FILES:
            self.assertIn("in_sync %s" % name, result.stdout)

    def test_drift_is_reported_and_deploy_refuses_without_force(self):
        engine = self.config / FILES[0]
        engine.write_text(engine.read_text() + "# hand edit\n")
        before = self.snapshot()
        check = self.run_script("check")
        self.assertEqual(check.returncode, 1)
        self.assertIn("drift %s" % FILES[0], check.stdout)
        deploy = self.run_script("deploy")
        self.assertEqual(deploy.returncode, 1)
        self.assertIn("refusing", deploy.stderr)
        self.assertEqual(self.snapshot(), before, "a refused deploy must write nothing")

    def test_deploy_force_backs_up_then_writes(self):
        engine = self.config / FILES[0]
        edited = engine.read_text() + "# hand edit\n"
        engine.write_text(edited)
        deploy = self.run_script("deploy", "--force")
        self.assertEqual(deploy.returncode, 0, deploy.stderr)
        backups = list(engine.parent.glob("t7910_engine.py.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), edited)
        self.assertEqual(engine.read_bytes(), (ROOT / "homeassistant" / FILES[0]).read_bytes())
        self.assertIn("core check", (self.tmp / "ha-calls").read_text())
        self.assertEqual(self.run_script("check").returncode, 0)

    def test_deploy_refuses_uncommitted_repository_files(self):
        engine = self.config / FILES[0]
        engine.write_text(engine.read_text() + "# hand edit\n")
        before = self.snapshot()
        repo_engine = self.repo / "homeassistant" / FILES[0]
        repo_engine.write_text(repo_engine.read_text() + "# uncommitted\n")
        deploy = self.run_script("deploy", "--force")
        self.assertEqual(deploy.returncode, 1)
        self.assertIn("differ from HEAD", deploy.stderr)
        self.assertEqual(self.snapshot(), before)
        self.git("checkout", "--", ".")
        # A deploy file that exists only untracked must also block.
        self.git("rm", "-q", "--cached", "homeassistant/" + FILES[1])
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "untrack")
        untracked = self.run_script("deploy", "--force")
        self.assertEqual(untracked.returncode, 1)
        self.assertEqual(self.snapshot(), before)

    def test_deploy_replaces_files_by_rename(self):
        engine = self.config / FILES[0]
        engine.write_text(engine.read_text() + "# hand edit\n")
        engine.chmod(0o750)
        inode = engine.stat().st_ino
        deploy = self.run_script("deploy", "--force")
        self.assertEqual(deploy.returncode, 0, deploy.stderr)
        self.assertNotEqual(engine.stat().st_ino, inode, "the file must be replaced, not truncated")
        self.assertEqual(engine.stat().st_mode & 0o777, 0o750)
        self.assertEqual(list(engine.parent.glob("*.tmp-*")), [])

    def test_write_failure_reports_written_files_and_exits_2(self):
        for name in FILES:
            target = self.config / name
            target.write_text(target.read_text() + "# hand edit\n")
        # Fail the SSH call that writes the second package.
        ssh = self.tmp / "bin/ssh"
        ssh.write_text(ssh.read_text().replace(
            "shift\n# Map", 'shift\n[[ "$*" == *mv*t7910-coordinator* ]] && exit 255\n# Map', 1))
        deploy = self.run_script("deploy", "--force")
        self.assertEqual(deploy.returncode, 2, deploy.stderr)
        self.assertIn("files already written: %s %s" % FILES[:2], deploy.stderr)
        self.assertIn(".bak-", deploy.stderr)

    def test_unreachable_host_writes_nothing(self):
        before = self.snapshot()
        for args in (("check",), ("deploy", "--force")):
            result = self.run_script(*args, FAKE_SSH_FAIL="1")
            self.assertEqual(result.returncode, 2, args)
            self.assertIn("unreachable", result.stderr)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
