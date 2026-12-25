#!/usr/bin/env python3
"""Static contract for the Gitea migration lane pipelines (ci/jenkins/Jenkinsfile-*).

Design: docs/planning/2026-12-18-iac-gitea-primary-migration.md D1, D2, D6, D9, G1.
Every lane pipeline runs on iac-validate, skips the default checkout, takes no
lock and writes no marker. A pull-request pipeline names no deployment or
Multibranch scan credential; the Claude, claude-review and oink-bot tokens are
bound only in the stage ci/agent-jobs.yml names for that job. The shared lane helpers are
byte-identical in every file, and every step's plugin is pinned in
ci/toolchain-bom.yml. Reads repository files only; negative cases run the same
checks on modified copies.
"""

from importlib.machinery import SourceFileLoader
from pathlib import Path
import json
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
BOM = ROOT / "ci/toolchain-bom.yml"
jobs_contract = SourceFileLoader("lane_jobs_contract", str(ROOT / "tests/ci/jenkins-agent-jobs-test.py")).load_module()
peer_contract = SourceFileLoader("lane_peer_contract", str(ROOT / "tests/ci/jenkins-peer-pipeline-test.py")).load_module()
mask, block_after, calls = peer_contract.mask, peer_contract.block_after, peer_contract.calls

HELPERS_START = "// --- iac-validate lane helpers"
HELPERS_END = "// --- end iac-validate lane helpers ---"
LOCAL_FUNCTIONS = {
    "laneAgentTmp", "laneRunName", "laneRepositoryUrl", "laneRun", "laneSources",
    "laneHeadUnchanged", "laneTool", "laneCleanupProof", "reviewSchema", "reviewPrompt", "body",
}
LANE_STEP_PLUGINS = dict(peer_contract.STEP_PLUGINS)
LANE_STEP_PLUGINS.update({name: None for name in LOCAL_FUNCTIONS | {"return", "else", "String"}})
LANE_STEP_PLUGINS.update({
    "writeFile": ["workflow-basic-steps"], "stash": ["workflow-basic-steps"],
    "unstash": ["workflow-basic-steps"], "archiveArtifacts": ["workflow-basic-steps"],
    "catchError": ["workflow-basic-steps"],
    "copyArtifacts": ["copyartifact"], "specific": ["copyartifact"],
    "parameters": ["pipeline-model-definition"], "triggers": ["pipeline-model-definition"],
    "cron": ["pipeline-model-definition"], "post": ["pipeline-model-definition"],
    "failure": ["pipeline-model-definition"], "mail": ["workflow-basic-steps", "mailer"],
})
# Plugins the job type needs whatever steps it calls (D2, D3, D5).
JOB_PLUGINS = {
    "pr/": ["gitea", "remote-file", "workflow-multibranch", "branch-api", "scm-api"],
    "oink/": ["copyartifact"],
    "mirror-check": ["generic-webhook-trigger"],
}
# Steps that would check out the PR through the Multibranch scan credential.
CHECKOUT_STEPS = {"checkout", "git", "gitea", "readTrusted", "load", "library"}
# Credential helpers other than the stage-scoped withCredentials string binding.
FORBIDDEN_BINDINGS = {"credentials", "sshagent", "usernamePassword", "usernameColonPassword", "sshUserPrivateKey", "file"}
# Possible IDs of the Multibranch scan / status credential (D1: controller only).
SCAN_CREDENTIAL_HINTS = ("jenkins-ci", "gitea-scan", "gitea-status")


def code(text):
    """Text without whole-line // comments."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))


def lane_jobs():
    jobs = jobs_contract.parse_jobs(jobs_contract.JOBS_FILE.read_text())
    return {name: job for name, job in jobs.items() if jobs_contract.is_lane_job(name)}


def deployment_credentials():
    jobs = jobs_contract.parse_jobs(jobs_contract.JOBS_FILE.read_text())
    return {
        credential
        for name, job in jobs.items() if not jobs_contract.is_lane_job(name)
        for items in job.get("credentials_by_stage", {}).values() for credential in items
    }


def lane_plugin_pins(text):
    """id -> {version, sha256} from jenkins.pr_lane_plugins (record-only pins)."""
    match = re.search(r"\n  pr_lane_plugins:\n((?:    .*\n|\s*#.*\n|\s*\n)+)", text)
    pins = {}
    if match:
        for entry in re.split(r"\n    - ", "\n" + match.group(1)):
            plugin = re.match(r"id:\s*(\S+)", entry.strip())
            if plugin:
                pins[plugin.group(1)] = {
                    key: value.strip('"') for key, value in re.findall(r"\n      (version|sha256):\s*(\S+)", "\n" + entry)
                }
    return pins


def stage_names_around(text, masked, position):
    """Names of the stage(...) blocks enclosing position, outermost first."""
    names = []
    for offset in calls(text, masked, "stage"):
        span = block_after(masked, offset)
        if span and span[0] < position < span[1]:
            argument = re.match(r"stage\s*\(\s*(['\"])(.*?)\1", text[offset:])
            names.append(argument.group(2) if argument else "")
    return names


def stage_key(name):
    """'Claude review' -> claude_review; dynamic 'Discover ${id}' -> discover."""
    return re.sub(r"[^a-z0-9]+", "_", name.split("$", 1)[0].lower()).strip("_")


def lane_problems(name, job, text, bom_text):
    found, masked = [], mask(text)

    def need(condition, message):
        if not condition:
            found.append(f"{name}: {message}")

    labels = re.findall(r"\blabel\s+'([^']*)'", text)
    need(labels == ["iac-validate"], f"must declare exactly agent {{ label 'iac-validate' }}, got {labels}")
    need(not re.search(r"\bagent\s+any\b|\bagent\s+none\b|\bnode\s*\(", masked), "no other agent or node allocation")
    need("skipDefaultCheckout(true)" in text, "must skip the default checkout")
    need("disableResume()" in text, "must disable resume")
    steps = peer_contract.step_names(text)
    checkout = sorted(steps & CHECKOUT_STEPS | set(re.findall(r"(?<![\w.-])(" + "|".join(CHECKOUT_STEPS) + r")\b(?!\s*=)", masked)))
    need(not checkout, f"must not call {checkout}; sources come from anonymous Gitea HTTP")
    need(not calls(text, masked, "lock"), "lane jobs take no iac-global lock")
    need("jenkins-agent-markers" not in text and "in-progress" not in text, "lane jobs write no marker")
    need(not steps & FORBIDDEN_BINDINGS, f"only withCredentials string bindings are allowed, got {sorted(steps & FORBIDDEN_BINDINGS)}")
    need("set -x" not in text, "no shell tracing near tokens")
    need("sudo" not in text, "iac-validate has no sudo")

    # Helpers are identical everywhere.
    start, end = text.find(HELPERS_START), text.find(HELPERS_END)
    need(0 <= start < end, "must contain the shared lane helpers")

    # Credential IDs: only lane tokens, only inside withCredentials, only in the named stage.
    deploy = deployment_credentials()
    for credential in sorted(deploy):
        need(not re.search(r"(?<![\w-])" + re.escape(credential) + r"(?![\w-])", text), f"names deployment credential {credential!r}")
    for hint in SCAN_CREDENTIAL_HINTS:
        need(hint not in text, f"names a Multibranch scan credential ({hint!r})")
    need("hcp" not in text.lower(), "no HCP reference")
    bindings = calls(text, masked, "withCredentials")
    ids = [(match.start(), match.group(1)) for match in re.finditer(r"credentialsId:\s*'([^']*)'", text)]
    need(len(re.findall(r"credentialsId", text)) == len(ids), "credentialsId must be a literal string")
    for credential in sorted(jobs_contract.LANE_CREDENTIALS):
        need(code(text).count(credential) == sum(1 for _, item in ids if item == credential),
             f"{credential!r} may appear only as a withCredentials credentialsId")
    binding_spans = [(offset, text.find("]", offset)) for offset in bindings]
    bound = {}
    for position, credential in ids:
        need(any(start < position < end for start, end in binding_spans), f"{credential!r} must be bound by withCredentials")
        need(credential in jobs_contract.LANE_CREDENTIALS, f"binds {credential!r}, not a lane token")
        stages = stage_names_around(text, masked, position)
        need(stages, f"{credential!r} must be bound inside a stage")
        if stages:
            bound.setdefault(stage_key(stages[-1]), []).append(credential)
    expected = job.get("credentials_by_stage", {})
    need(bound == expected, f"binds {bound} but ci/agent-jobs.yml records {expected}")
    for offset in bindings:
        span = block_after(masked, offset)
        body = text[span[0]:span[1]] if span else ""
        need(not re.search(r"\binput\b|\bstage\s*\(", mask(body)), "a binding must not span an input or a nested stage")

    # Reading `scm` once, before the pipeline block, records the revision the
    # Gitea plugin reports the final status for; it must never be checked out.
    head = masked[:masked.find("\npipeline {")]
    recorded = len(re.findall(r"(?m)^def pullRequestScm = scm$", head))
    need(recorded == (1 if name.startswith("pr/") else 0) == len(re.findall(r"\bscm\b", masked)),
         "pr/ jobs read scm exactly once, before the pipeline block; other lane jobs never do")
    need(len(re.findall(r"\bpullRequestScm\b", masked)) == recorded, "the recorded scm must not be used")

    # Only the venv's own path finds PyYAML; the bin/python3 link does not.
    need(text.count("fetch-pr-tool.py") == text.count("/opt/jenkins-toolchain/python/bin/python3 trusted/scripts/ci/fetch-pr-tool.py") > 0,
         "fetch-pr-tool.py must run with the toolchain venv's Python")

    # Every step and job-type plugin is pinned.
    found += [f"{name}: {problem}" for problem in plugin_problems(name, text, bom_text)]
    return found


def plugin_problems(name, text, bom_text):
    pins = peer_contract.bom_pins(bom_text)
    pins.update(lane_plugin_pins(bom_text))
    required, found = set(peer_contract.BASE_PLUGINS), []
    for prefix, plugins in JOB_PLUGINS.items():
        if name.startswith(prefix):
            required |= set(plugins)
    for step in sorted(peer_contract.step_names(text)):
        if step not in LANE_STEP_PLUGINS:
            found.append(f"step {step} has no plugin mapping")
        else:
            required |= set(LANE_STEP_PLUGINS[step] or [])
    for plugin in sorted(required):
        pin = pins.get(plugin, {})
        if not pin.get("version") or not re.fullmatch(r"[0-9a-f]{64}", pin.get("sha256", "")):
            found.append(f"plugin {plugin} lacks a version and sha256 pin in ci/toolchain-bom.yml")
    return found


class LanePipelineTests(unittest.TestCase):
    def setUp(self):
        self.jobs = lane_jobs()
        self.bom = BOM.read_text()
        self.texts = {name: (ROOT / job["pipeline"]).read_text() for name, job in self.jobs.items()}

    def refused(self, name, old, new):
        text = self.texts[name]
        self.assertTrue(old in text, old)
        return lane_problems(name, self.jobs[name], text.replace(old, new, 1), self.bom)

    def test_every_lane_pipeline_passes(self):
        self.assertEqual(len(self.jobs), 6)
        for name, text in self.texts.items():
            with self.subTest(job=name):
                self.assertEqual(lane_problems(name, self.jobs[name], text, self.bom), [])

    def test_lane_pipelines_are_the_files_in_ci_jenkins(self):
        files = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "ci/jenkins").glob("Jenkinsfile-*"))
        self.assertEqual(files, sorted(job["pipeline"] for job in self.jobs.values()))

    def test_helpers_are_identical(self):
        blocks = {text[text.find(HELPERS_START):text.find(HELPERS_END)] for text in self.texts.values()}
        self.assertEqual(len(blocks), 1)

    def test_other_node_label_fails(self):
        for label in ["iac-deploy", "iac-apps", "built-in"]:
            with self.subTest(label=label):
                self.assertTrue(self.refused("pr/repo-validation", "label 'iac-validate'", f"label '{label}'"))

    def test_default_or_explicit_checkout_fails(self):
        self.assertTrue(self.refused("pr/claude-review", "skipDefaultCheckout(true)", "skipDefaultCheckout(false)"))
        self.assertTrue(self.refused("pr/repo-validation", "laneSources(repositoryUrl, true)", "checkout scm"))

    def test_missing_or_used_revision_record_fails(self):
        for name in ["pr/repo-validation", "pr/claude-review", "pr/doc-discovery"]:
            with self.subTest(name=name):
                self.assertTrue(self.refused(name, "def pullRequestScm = scm\n", ""))
        self.assertTrue(self.refused("pr/repo-validation", "laneSources(repositoryUrl, true)", "echo pullRequestScm.toString()"))

    def test_tool_fetch_through_the_bin_link_fails(self):
        self.assertTrue(self.refused("pr/repo-validation", "/opt/jenkins-toolchain/python/bin/python3 trusted", "python3 trusted"))

    def test_deployment_or_scan_credential_fails(self):
        # Built piecewise so secret scanners do not read an ID ending in "password" as a value.
        for credential in ["proxmox-deploy", "ansible-vault-" + "password", "ct106-publish-ssh", "jenkins-ci-gitea-token"]:
            with self.subTest(credential=credential):
                self.assertTrue(self.refused("pr/claude-review", "credentialsId: 'claude-code-oauth-token'", f"credentialsId: '{credential}'"))
                self.assertTrue(self.refused("pr/repo-validation", "stage('Source') {", f"stage('Source') {{\n// {credential}"))

    def test_token_in_another_stage_fails(self):
        # Bound in the Source stage instead of Claude review.
        self.assertTrue(self.refused(
            "pr/claude-review", "laneTool('claude_code')",
            "withCredentials([string(credentialsId: 'claude-code-oauth-token', variable: 'T')]) { echo 'x' }",
        ))
        # oink-bot token in the review pipeline.
        self.assertTrue(self.refused("pr/claude-review", "credentialsId: 'claude-code-oauth-token'", "credentialsId: 'oink-bot-gitea-token'"))
        # A token bound in a lane job that records none.
        self.assertTrue(self.refused(
            "pr/repo-validation", "laneTool('gitleaks')",
            "withCredentials([string(credentialsId: 'claude-code-oauth-token', variable: 'T')]) { laneTool('gitleaks') }",
        ))

    def test_unbound_or_variable_credential_fails(self):
        self.assertTrue(self.refused("oink/doc-publisher", "credentialsId: 'oink-bot-gitea-token'", "credentialsId: tokenId"))
        self.assertTrue(self.refused("mirror-check", "laneRun {", "sh \"echo ${credentials('claude-code-oauth-token')}\"\n                    laneRun {"))

    def test_lock_or_marker_fails(self):
        self.assertTrue(self.refused("mirror-check", "laneRun {", "lock('iac-global') {}\n                    laneRun {"))
        self.assertTrue(self.refused("mirror-check", "set -eu\n", "set -eu\ntouch /var/lib/jenkins-agent-markers/iac-validate/in-progress\n"))

    def test_divergent_helpers_fail(self):
        name = "oink/doc-proposal"
        changed = self.texts[name].replace("test \"$(id -un)\" = iac-validate", "true", 1)
        self.assertNotEqual(changed, self.texts[name])
        blocks = {changed[changed.find(HELPERS_START):changed.find(HELPERS_END)], self.texts["mirror-check"][self.texts["mirror-check"].find(HELPERS_START):self.texts["mirror-check"].find(HELPERS_END)]}
        self.assertEqual(len(blocks), 2)

    def test_missing_lane_plugin_pin_fails(self):
        for plugin, job in [("gitea", "pr/repo-validation"), ("copyartifact", "oink/doc-proposal"), ("generic-webhook-trigger", "mirror-check")]:
            entry = re.search(r"\n    - id: " + plugin + r"\n(?:      .*\n)+", self.bom).group(0)
            with self.subTest(plugin=plugin):
                self.assertTrue(plugin_problems(job, self.texts[job], self.bom.replace(entry, "\n")))
        self.assertTrue(plugin_problems("mirror-check", self.texts["mirror-check"].replace("laneRun {", "junit 'x'\nlaneRun {", 1), self.bom))

    def test_validation_reports_root_tests_as_not_run(self):
        text = code(self.texts["pr/repo-validation"])
        # G1: no root, no apt, and NOT RUN stays a report rather than a failure.
        for forbidden in ["REPO_VALIDATION_REQUIRE_ALL", "REPO_VALIDATION_ALLOW_ROOT", "apt-get", "sudo"]:
            with self.subTest(forbidden=forbidden):
                self.assertFalse(forbidden in text, forbidden)
        self.assertTrue('scripts/ci/validate-repository.sh "$BASE_SHA" "$HEAD_SHA"' in text)
        # gitleaks uses main's binary and configuration and runs before any PR code.
        self.assertLess(text.find("gitleaks\" git"), text.find("classify-pr.sh"))
        self.assertTrue("--config trusted/.gitleaks.toml" in text)

    def test_validation_points_the_test_suites_at_the_lane_venv(self):
        self.assertIn('"TEST_SUITES_VENV_BIN=${env.RUN_ROOT}/venv/bin"', code(self.texts["pr/repo-validation"]))

    def test_review_never_executes_the_pull_request(self):
        text = code(self.texts["pr/claude-review"])
        self.assertFalse("src/scripts" in text)
        self.assertFalse("tests/ci" in text)
        self.assertEqual(set(re.findall(r"([\w.]+)/scripts/ci/review-verdict\.sh", text)), {"trusted"})
        self.assertTrue("--setting-sources user --strict-mcp-config" in text)
        self.assertTrue("startsWith('WIP:')" in text)

    def review_base_problems(self, text):
        """The review compares with the merge base, not with the tip of main."""
        text, found = code(text), []
        resolve = """String mergeBase = sh(returnStdout: true, script: 'git -C src merge-base "$BASE_SHA" "$HEAD_SHA"').trim()"""
        order = [text.find(item) for item in ["laneSources(repositoryUrl, true)", resolve, "if (!(mergeBase ==~ /[0-9a-f]{40}/)) {\n"
                                              "                                error ", "reviewPrompt(env.HEAD_SHA, mergeBase)"]]
        if -1 in order or order != sorted(order):
            found.append("the merge base must be resolved and checked before the prompt is written")
        if re.findall(r"text: reviewPrompt\(([^)]*)\)", text) != ["env.HEAD_SHA, mergeBase"]:
            found.append("the prompt must name the merge base as its base commit")
        return found

    def test_review_base_is_the_merge_base(self):
        text = self.texts["pr/claude-review"]
        self.assertEqual(self.review_base_problems(text), [])
        for old, new in [
            ("reviewPrompt(env.HEAD_SHA, mergeBase)", "reviewPrompt(env.HEAD_SHA, env.BASE_SHA)"),
            ("git -C src merge-base ", "git -C src rev-parse "),
            ("sh(returnStdout: true, script: 'git -C src merge-base", "sh(returnStatus: true, script: 'git -C src merge-base"),
            ("error 'Could not resolve the merge base", "echo 'Could not resolve the merge base"),
        ]:
            with self.subTest(old=old):
                self.assertTrue(old in text, old)
                self.assertTrue(self.review_base_problems(text.replace(old, new, 1)))

    def comment_problems(self, text):
        """The Comment stage runs between the head check and the gate, and cannot change the result."""
        text, found = code(text), []
        masked = mask(text)
        order = [text.find(item) for item in ["review-verdict.sh summary", "laneHeadUnchanged(repositoryUrl)\n",
                                              "stage('Comment')", "post-review-comment.sh", "review-verdict.sh evaluate"]]
        if -1 in order or order != sorted(order):
            found.append("the comment must follow the summary and head check and precede the gate")
        catches = calls(text, masked, "catchError")
        if len(catches) != 1:
            return found + ["exactly one catchError"]
        span = block_after(masked, catches[0])
        arguments = text[catches[0]:span[0]]
        for argument in ["buildResult: 'SUCCESS'", "catchInterruptions: false"]:
            if argument not in arguments:
                found.append(f"catchError needs {argument}")
        # The binding itself is inside, so a missing credential is caught too.
        for item in ["claude-review-gitea-token", "post-review-comment.sh"]:
            if not span[0] < text.find(item) < span[1]:
                found.append(f"{item} must be inside catchError")
        for item in ["laneHeadUnchanged", "review-verdict.sh", "claude-code-oauth-token"]:
            if item in text[span[0]:span[1]]:
                found.append(f"{item} must not be inside catchError")
        if set(re.findall(r"([\w./]+)/scripts/ci/post-review-comment\.sh", text)) != {"trusted"}:
            found.append("the comment script must come from main")
        return found

    def test_review_comment_cannot_change_the_check(self):
        text = self.texts["pr/claude-review"]
        self.assertEqual(self.comment_problems(text), [])
        for old, new in [
            ("buildResult: 'SUCCESS'", "buildResult: 'FAILURE'"),
            ("catchInterruptions: false", "catchInterruptions: true"),
            ("catchError(", "echo("),
            ("trusted/scripts/ci/post-review-comment.sh", "src/scripts/ci/post-review-comment.sh"),
            ("                            laneHeadUnchanged(repositoryUrl)\n", ""),
        ]:
            with self.subTest(old=old):
                self.assertTrue(old in text, old)
                self.assertTrue(self.comment_problems(text.replace(old, new, 1)))

    def test_comment_token_stays_in_its_stage(self):
        # The Claude stage must not see the comment token, nor the Comment stage the Claude token.
        comment, claude = "credentialsId: 'claude-review-gitea-token'", "credentialsId: 'claude-code-oauth-token'"
        self.assertTrue(self.refused("pr/claude-review", claude, comment))
        self.assertTrue(self.refused("pr/claude-review", comment, claude))
        self.assertTrue(self.refused("pr/claude-review", comment, "credentialsId: 'jenkins-ci-gitea-token'"))
        self.assertTrue(self.refused(
            "pr/repo-validation", "laneTool('gitleaks')",
            "withCredentials([string(" + comment + ", variable: 'T')]) { laneTool('gitleaks') }",
        ))

    def test_review_schema_bounds_the_verdict(self):
        text = self.texts["pr/claude-review"]
        schema = json.loads(re.search(r"return '(\{.*\})'", text).group(1))
        self.assertEqual(schema["required"], ["status", "findings"])
        self.assertEqual(sorted(schema["properties"]), ["findings", "status"])
        self.assertEqual(schema["properties"]["findings"]["maxItems"], 20)

    def test_lane_plugin_pins_do_not_repeat_other_pins(self):
        # pipeline_plugins records the CT107 versions; pr_lane_plugins adds only what it lacks.
        repeated = set(lane_plugin_pins(self.bom)) & set(peer_contract.bom_pins(self.bom))
        self.assertEqual(repeated, set())

    def test_agent_role_installs_lane_tools(self):
        # Both pr/ lanes call jq, and the jenkins role tests call unzip; CT110 had neither.
        # Pipelines under ci/jenkins/ call curl.
        runtime = (ROOT / "ansible/roles/jenkins-agent/tasks/runtime.yml").read_text()
        packages = re.search(r"ansible\.builtin\.apt:\n(?:    #.*\n)*    name:\n\s+\[([^\]]+)\]", runtime).group(1)
        self.assertLessEqual({"curl", "jq", "unzip"}, {name.strip() for name in packages.split(",")})

    def test_lane_tools_are_pinned(self):
        for tool in ["gitleaks", "claude_code", "go", "hugo"]:
            block = re.search(r"\n    " + tool + r":\n((?:      .*\n)+)", self.bom)
            with self.subTest(tool=tool):
                self.assertIsNotNone(block)
                self.assertRegex(block.group(1), r'sha256: "[0-9a-f]{64}"')
                self.assertRegex(block.group(1), r"url: https://")


if __name__ == "__main__":
    unittest.main()
