#!/usr/bin/env python3
"""Behavior of scripts/ci/post-review-comment.sh against a fake Gitea on loopback.

The body comes from the real `review-verdict.sh summary`. That a failure leaves
the check result alone is the pipeline's part: tests/ci/jenkins-pr-lane-test.py.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/ci/post-review-comment.sh"
VERDICT = ROOT / "scripts/ci/review-verdict.sh"
MARKER = "<!-- iac-claude-review -->"
BOT = "claude-review"
TOKEN = "fixture" * 5
HEAD = "0123456789abcdef0123456789abcdef01234567"
BUILD = "http://jenkins.invalid:8080/job/pr/job/claude-review/job/PR-7/3/"


class FakeGitea(BaseHTTPRequestHandler):
    def log_message(self, *arguments):
        pass

    def reply(self, status, payload, headers=()):
        body = json.dumps(payload).encode()
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self):
        gitea = self.server
        url = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length)) if length else None
        gitea.requests.append((self.command, url.path, payload))
        if self.headers.get("Authorization") != "token " + TOKEN:
            return self.reply(401, {"message": "token is required"})
        if self.command in gitea.failing:
            return self.reply(403, {"message": "token does not have at least one of required scope(s)"})
        if self.command == "GET" and url.path == "/repo/issues/7/comments":
            query = {key: int(value[0]) for key, value in parse_qs(url.query).items()}
            page = gitea.comments
            if gitea.page_size:
                start = (query["page"] - 1) * gitea.page_size
                page = page[start:start + gitea.page_size]
            total = [] if gitea.total is None else [("X-Total-Count", str(gitea.total(gitea.comments)))]
            return self.reply(200, page, total)
        if self.command == "POST" and url.path == "/repo/issues/7/comments":
            comment = {"id": 900 + len(gitea.comments), "user": {"login": BOT}, "body": payload["body"], "html_url": "http://gitea.invalid/new"}
            gitea.comments.append(comment)
            return self.reply(201, comment)
        if self.command == "PATCH":
            for comment in gitea.comments:
                if url.path == f"/repo/issues/comments/{comment['id']}":
                    comment["body"] = payload["body"]
                    return self.reply(200, comment)
        return self.reply(404, {"message": "not found"})

    do_GET = do_POST = do_PATCH = handle_request


def comment(number, login, body):
    return {"id": number, "user": {"login": login}, "body": body}


class ReviewCommentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.gitea = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitea)
        self.addCleanup(self.gitea.server_close)
        self.addCleanup(self.gitea.shutdown)
        self.gitea.comments, self.gitea.requests, self.gitea.failing = [], [], set()
        # Gitea 28.5.0: every comment on every page, with the total in a header.
        self.gitea.page_size, self.gitea.total = None, len
        threading.Thread(target=self.gitea.serve_forever, daemon=True).start()

        # curl wrapper that records argv, to prove the token is not in it.
        shims = self.work / "bin"
        shims.mkdir()
        self.argv = self.work / "argv"
        (shims / "curl").write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" >> "{self.argv}"\nexec "{shutil.which("curl")}" "$@"\n')
        (shims / "curl").chmod(0o755)
        self.env = {
            **os.environ, "PATH": f"{shims}:{os.environ['PATH']}", "TMPDIR": str(self.work), "no_proxy": "127.0.0.1",
            "GITEA_API": f"http://127.0.0.1:{self.gitea.server_address[1]}/repo", "CHANGE_ID": "7",
            "REVIEW_GITEA_USER": BOT, "CLAUDE_REVIEW_GITEA_TOKEN": TOKEN, "BUILD_URL": BUILD,
        }

    def post(self, status="pass", findings=(), **env):
        verdict, summary = self.work / "verdict.json", self.work / "review-summary.md"
        verdict.write_text(json.dumps({"status": status, "findings": list(findings)}))
        summary.write_text(subprocess.run([VERDICT, "summary", verdict, HEAD], check=True, text=True, capture_output=True).stdout)
        return subprocess.run([SCRIPT, summary], env={**self.env, **env}, text=True, capture_output=True)

    def writes(self):
        return [(method, path) for method, path, _ in self.gitea.requests if method != "GET"]

    def test_creates_the_comment_for_every_verdict(self):
        blocking = {"fingerprint": "f-1", "severity": "blocking", "actionable": True, "path": "a/b.sh",
                    "summary": "Bad </ul> <!-- x --> @admin"}
        for status, findings in [("pass", []), ("needs_fix", [blocking]), ("human_required", [blocking])]:
            with self.subTest(status=status):
                self.gitea.comments.clear()
                self.gitea.requests.clear()
                result = self.post(status, findings)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.writes(), [("POST", "/repo/issues/7/comments")])
                body = self.gitea.comments[0]["body"]
                self.assertTrue(body.startswith(MARKER + "\n## Claude Review\n"))
                self.assertIn(f"- Head: `{HEAD}`", body)
                self.assertIn(f"- Status: `{status}`", body)
                self.assertTrue(body.endswith(f"\n\n- Jenkins build: <{BUILD}>\n"))
                if findings:
                    self.assertIn("<code>a/b.sh</code> — Bad &lt;/ul&gt; &lt;!-- x --&gt; &#64;admin", body)

    def test_second_run_updates_the_same_comment(self):
        self.assertEqual(self.post("human_required").returncode, 0)
        self.assertEqual(self.post("pass").returncode, 0)
        self.assertEqual(self.writes(), [("POST", "/repo/issues/7/comments"), ("PATCH", "/repo/issues/comments/900")])
        self.assertEqual(len(self.gitea.comments), 1)
        self.assertIn("- Status: `pass`", self.gitea.comments[0]["body"])

    def test_other_comments_are_never_edited(self):
        others = [comment(1, "admin", MARKER + "\nquoted"), comment(2, BOT, "no marker"), comment(3, BOT, f"> {MARKER}")]
        self.gitea.comments = [dict(item) for item in others]
        self.assertEqual(self.post().returncode, 0)
        self.assertEqual(self.writes(), [("POST", "/repo/issues/7/comments")])
        self.assertEqual(self.gitea.comments[:3], others)

    def test_the_comment_is_found_on_a_later_page(self):
        for total in [len, None]:
            with self.subTest(total=total):
                self.gitea.page_size, self.gitea.total = 50, total
                self.gitea.requests.clear()
                self.gitea.comments = [comment(number, "admin", "x") for number in range(1, 121)] + [comment(121, BOT, MARKER + "\nold")]
                result = self.post()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.writes(), [("PATCH", "/repo/issues/comments/121")])

    def test_an_incomplete_list_posts_nothing(self):
        self.gitea.comments = [comment(1, "admin", "x")]
        self.gitea.total = lambda comments: len(comments) + 1
        self.assertNotEqual(self.post().returncode, 0)
        self.assertEqual(self.writes(), [])

    def test_api_errors_fail_with_the_reason(self):
        for method in ["GET", "POST"]:
            with self.subTest(method=method):
                self.gitea.requests.clear()
                self.gitea.failing = {method}
                result = self.post()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("required scope", result.stderr)
                self.assertEqual(self.gitea.comments, [])
                if method == "GET":
                    self.assertEqual(self.writes(), [])

    def test_the_token_stays_out_of_argv_and_output(self):
        result = self.post()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--config", self.argv.read_text())
        self.assertNotIn(TOKEN, self.argv.read_text() + result.stdout + result.stderr)

    def test_bad_input_sends_nothing(self):
        for env in [{"CLAUDE_REVIEW_GITEA_TOKEN": ""}, {"CLAUDE_REVIEW_GITEA_TOKEN": 'x"\nurl = "http://evil.invalid'},
                    {"CHANGE_ID": "7/../8"}, {"GITEA_API": ""}, {"REVIEW_GITEA_USER": ""}]:
            with self.subTest(env=env):
                self.assertNotEqual(self.post(**env).returncode, 0)
        self.assertEqual(self.gitea.requests, [])


if __name__ == "__main__":
    unittest.main()
