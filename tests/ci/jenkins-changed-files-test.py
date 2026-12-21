#!/usr/bin/env python3
"""Behavior of scripts/jenkins/changed-files.sh in throwaway git repositories."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/jenkins/changed-files.sh"


class ChangedFilesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name)
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        self.git("init", "-q", "-b", "main")
        self.base = self.commit({"README.md": "base"})

    def git(self, *arguments):
        return subprocess.run(["git", *arguments], cwd=self.repo, env=self.env, check=True,
                              text=True, capture_output=True).stdout.strip()

    def commit(self, files):
        for name, content in files.items():
            path = self.repo / name
            if content is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def run_script(self, override="", previous=""):
        return subprocess.run([str(SCRIPT), override, previous], cwd=self.repo, env=self.env, text=True, capture_output=True)

    def files(self, **arguments):
        result = self.run_script(**arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def test_every_commit_since_the_last_success_counts(self):
        self.commit({"ansible/roles/gitea/a": "1"})
        self.commit({"terraform/proxmox/x.tf": "1"})
        self.commit({"docs/a.md": "1"})
        self.assertEqual(self.files(previous=self.base), ["ansible/roles/gitea/a", "docs/a.md", "terraform/proxmox/x.tf"])

    def test_a_reverted_change_is_still_listed(self):
        self.commit({"ansible/roles/gitea/a": "1"})
        self.commit({"ansible/roles/gitea/a": None})
        self.assertEqual(self.files(previous=self.base), ["ansible/roles/gitea/a"])

    def test_merge_commits_list_what_the_branch_brought(self):
        self.git("checkout", "-q", "-b", "topic")
        self.commit({"ansible/roles/caddy/a": "1"})
        self.git("checkout", "-q", "main")
        self.commit({"docs/a.md": "1"})
        self.git("merge", "-q", "--no-ff", "-m", "merge", "topic")
        self.assertEqual(self.files(previous=self.base), ["ansible/roles/caddy/a", "docs/a.md"])

    def test_renames_list_both_paths_and_names_stay_unquoted(self):
        base = self.commit({"ansible/playbooks/deploy-old.yml": "same content\n" * 20})
        self.git("mv", "ansible/playbooks/deploy-old.yml", "ansible/playbooks/deploy-new.yml")
        self.commit({"docs/说明.md": "1"})
        self.assertEqual(self.files(previous=base),
                         ["ansible/playbooks/deploy-new.yml", "ansible/playbooks/deploy-old.yml", "docs/说明.md"])

    def test_same_commit_lists_nothing(self):
        self.assertEqual(self.files(previous=self.base), [])

    def test_unusable_previous_commit_lists_every_file_with_a_warning(self):
        self.commit({"a": "1"})
        self.commit({"b": "1", "README.md": None})
        self.git("checkout", "-q", "--orphan", "other")
        foreign = self.commit({"c": "1"})
        self.git("checkout", "-q", "main")
        for previous in ["", "0" * 40, "HEAD~2", foreign]:
            with self.subTest(previous=previous):
                result = self.run_script(previous=previous)
                self.assertEqual((result.returncode, result.stdout.splitlines()), (0, ["a", "b"]))
                self.assertIn("WARNING", result.stderr)

    def test_override_wins_and_skips_earlier_changes(self):
        skipped = self.commit({"ansible/roles/broken/a": "1"})
        self.commit({"ansible/roles/gitea/a": "1"})
        self.assertEqual(self.files(override=skipped, previous=self.base), ["ansible/roles/gitea/a"])

    def test_invalid_override_fails_without_output(self):
        self.commit({"a": "1"})
        for override in ["HEAD~1", self.base[:12], "0" * 40, "$(id)"]:
            with self.subTest(override=override):
                result = self.run_script(override=override, previous=self.base)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_first_build_on_a_root_commit_lists_every_file(self):
        self.assertEqual(self.files(), ["README.md"])

    def test_no_repository_fails(self):
        for previous in ["", self.base]:
            with self.subTest(previous=previous), tempfile.TemporaryDirectory() as empty:
                result = subprocess.run([str(SCRIPT), "", previous], cwd=empty,
                                        env={**self.env, "GIT_CEILING_DIRECTORIES": str(Path(empty).parent)},
                                        text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
