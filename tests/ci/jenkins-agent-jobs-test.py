#!/usr/bin/env python3
"""Contract for ci/agent-jobs.yml; reads repository files offline.

Every job entry must reference an existing pipeline file and a node defined in
the controller's jenkins_casc_nodes, and run as that node's user. Peer jobs stay
disabled unless listed by name with recorded evidence, bind no HCP credential, carry no runner-era `profile` key, and a job
running Jenkinsfile-peer records `lightweight_checkout: false`. Pull-request,
oink and mirror-check jobs run only on iac-validate, deployment jobs never do,
and iac-validate jobs bind only the three lane tokens, each in the one stage the
migration design names (D1, D9). Runs
unconditionally in repo-validation, where PyYAML is not guaranteed, so the two
simple files are parsed with the standard library only.
"""

from pathlib import Path
import copy
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
JOBS_FILE = ROOT / "ci/agent-jobs.yml"
NODES_FILE = ROOT / "ansible/roles/jenkins/defaults/main.yml"
PEER_IDENTITIES = {"iac-deploy", "iac-apps", "iac-validate"}
# Gitea migration lane (docs/planning/2026-12-18-iac-gitea-primary-migration.md D1).
LANE_IDENTITY = "iac-validate"
LANE_PREFIXES = ("pr/", "oink/")
LANE_JOBS = {"mirror-check"}
LANE_CREDENTIALS = {"claude-code-oauth-token", "claude-review-gitea-token", "oink-bot-gitea-token"}
# The only stage of each lane job that binds a token (design §5, ci/agent-jobs.yml).
EXPECTED_LANE_STAGES = {
    "pr/repo-validation": {},
    "pr/claude-review": {"claude_review": ["claude-code-oauth-token"], "comment": ["claude-review-gitea-token"]},
    "pr/doc-discovery": {"discover": ["claude-code-oauth-token"]},
    "oink/doc-proposal": {"proposal": ["claude-code-oauth-token"]},
    "oink/doc-publisher": {"publish": ["oink-bot-gitea-token"]},
    "mirror-check": {},
}
# Peer jobs that may be enabled: listed by name, and only with recorded evidence.
ENABLED_PEER_EXCEPTIONS = {"n8n-rental", "pr/repo-validation", "pr/claude-review", "mirror-check"}
PEER_PIPELINE = "Jenkinsfile-peer"
UNRECOGNISED = "credentials_by_stage_unrecognised"


def scalar(value):
    value = value.strip()
    if value in {"null", "~", ""}:
        return None
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def value(raw):
    """Scalar, except that only a bare true/false becomes a bool."""
    if raw.strip() in {"true", "false"}:
        return raw.strip() == "true"
    return scalar(raw)


def flow_list(raw):
    """Return the items of a one-line [a, b] list, or None if raw is not one."""
    raw = raw.strip()
    if not (raw.startswith("[") and raw.endswith("]")):
        return None
    return [scalar(item) for item in raw[1:-1].split(",") if item.strip()]


def parse_jobs(text):
    """Return {job: {key: value}} for the direct keys of each entry under jobs:.

    credentials_by_stage becomes {stage: [credential, ...]}, read from one-line
    or block lists nested under it. Any other form there is recorded under
    UNRECOGNISED so problems() refuses it instead of skipping it.
    """

    def unrecognised(job, text):
        job.setdefault(UNRECOGNISED, []).append(text.strip())

    jobs, in_jobs, current, nested, stage = {}, False, None, None, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            in_jobs = line.rstrip() == "jobs:"
            current = nested = stage = None
            continue
        if not in_jobs:
            continue
        match = re.match(r"^  ([^\s:#][^:]*):\s*$", line)
        if match:
            current = jobs.setdefault(match.group(1), {})
            nested = stage = None
            continue
        match = re.match(r"^    ([A-Za-z_][\w-]*):(.*)$", line)
        if match and current is not None:
            key, raw = match.groups()
            nested = stage = None
            if key == "credentials_by_stage":
                nested = current[key] = {}
                if raw.strip():
                    unrecognised(current, line)
            else:
                current[key] = value(raw)
            continue
        match = re.match(r"^      ([A-Za-z_][\w-]*):(.*)$", line)
        if match and nested is not None:
            stage, raw = match.groups()
            items = flow_list(raw)
            if items is None and raw.strip():
                unrecognised(current, line)
            nested[stage] = items if items is not None else []
            continue
        match = re.match(r"^        - (.*)$", line)
        if match and nested is not None and stage is not None:
            nested[stage].append(scalar(match.group(1)))
            continue
        if nested is not None:
            unrecognised(current, line)
    return jobs


def parse_nodes(text):
    """Return the node names listed under jenkins_casc_nodes."""
    nodes, in_nodes = set(), False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            in_nodes = line.rstrip() == "jenkins_casc_nodes:"
            continue
        match = re.match(r"^  - name:(.*)$", line)
        if in_nodes and match:
            nodes.add(scalar(match.group(1)))
    return nodes


def is_lane_job(name):
    return name.startswith(LANE_PREFIXES) or name in LANE_JOBS


def problems(jobs, nodes, root=ROOT):
    found = []
    for name, job in jobs.items():
        if "pipeline" in job:
            pipeline = job.get("pipeline")
            base = Path(root).resolve()
            relative = Path(pipeline) if pipeline else None
            # Only plain repository-relative paths; the resolve check also stops symlink escapes.
            if relative is None or relative.is_absolute() or ".." in relative.parts:
                target = None
            else:
                target = (base / relative).resolve()
            if target is None or not target.is_relative_to(base) or not target.is_file():
                found.append(f"{name}: missing pipeline file {pipeline!r}")
        node = job.get("node")
        if node is not None:
            if node not in nodes:
                found.append(f"{name}: unknown node {node!r}")
            if job.get("unix_user") != node:
                found.append(f"{name}: unix_user must equal node {node!r}")
        if "profile" in job:
            found.append(f"{name}: runner-era profile key is not allowed")
        enabled = job.get("enabled")
        if not isinstance(enabled, bool):
            found.append(f"{name}: enabled must be a bare true or false, not {enabled!r}")
        elif enabled and node in PEER_IDENTITIES:
            evidence = job.get("evidence")
            if name not in ENABLED_PEER_EXCEPTIONS:
                found.append(f"{name}: peer job on {node!r} must stay enabled: false")
            elif not isinstance(evidence, str) or not evidence.strip():
                found.append(f"{name}: enabled peer job needs a non-empty evidence entry")
        for line in job.get(UNRECOGNISED, []):
            found.append(f"{name}: unrecognised credentials_by_stage line {line!r}")
        stages = job.get("credentials_by_stage", {})
        if not isinstance(stages, dict):
            found.append(f"{name}: credentials_by_stage must map stages to lists")
            stages = {}
        credentials = [item for items in stages.values() for item in items]
        secrets = job.get("secrets")
        if isinstance(secrets, str):
            credentials += flow_list(secrets) or [secrets]
        for credential in credentials:
            if str(credential).lower().startswith("hcp-"):
                found.append(f"{name}: HCP credential {credential!r} is not allowed")
        if is_lane_job(name) and node != LANE_IDENTITY:
            found.append(f"{name}: lane job must run on {LANE_IDENTITY!r}, not {node!r}")
        if node == LANE_IDENTITY and not is_lane_job(name):
            found.append(f"{name}: only pull-request, oink and mirror-check jobs may run on {LANE_IDENTITY!r}")
        if node == LANE_IDENTITY:
            for credential in credentials:
                if credential not in LANE_CREDENTIALS:
                    found.append(f"{name}: {LANE_IDENTITY} may bind only {sorted(LANE_CREDENTIALS)}, not {credential!r}")
        if job.get("pipeline") == PEER_PIPELINE and job.get("lightweight_checkout") is not False:
            found.append(f"{name}: {PEER_PIPELINE} jobs must record lightweight_checkout: false")
    return found


class AgentJobsContractTests(unittest.TestCase):
    def setUp(self):
        self.jobs = parse_jobs(JOBS_FILE.read_text())
        self.nodes = parse_nodes(NODES_FILE.read_text())

    def test_parsers_read_the_repository_files(self):
        self.assertEqual(self.nodes, PEER_IDENTITIES)
        self.assertIn("IaC-Homelab-Pipeline", self.jobs)
        self.assertIsNone(self.jobs["Webhook-Router"]["node"])
        # Credential IDs only; compared piecewise so secret scanners do not
        # mistake an ID ending in "password" for a hardcoded value.
        stages = self.jobs["IaC-Homelab-Pipeline"]["credentials_by_stage"]
        self.assertEqual(sorted(stages), ["ansible", "inventory", "terraform"])
        self.assertEqual(stages["terraform"], ["tfstate-pg-proxmox-writer", "proxmox-deploy"])
        self.assertEqual(stages["inventory"], ["tfstate-pg-reader"])
        self.assertEqual(len(stages["ansible"]), 2)
        self.assertTrue(stages["ansible"][0].startswith("ansible-vault-"))
        self.assertEqual(stages["ansible"][1], "ansible-deploy-ssh")
        self.assertIs(self.jobs["IaC-Homelab-Pipeline"]["lightweight_checkout"], False)

    def test_current_job_list_passes(self):
        self.assertEqual(problems(self.jobs, self.nodes), [])

    def test_missing_pipeline_file_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["IaC-Homelab-Pipeline"]["pipeline"] = "Jenkinsfile-missing"
        self.assertTrue(problems(jobs, self.nodes))

    def test_unknown_node_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["n8n-rental"].update(node="iac-retired", unix_user="iac-retired")
        self.assertTrue(problems(jobs, self.nodes))

    def test_node_user_mismatch_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["n8n-rental"]["unix_user"] = "iac-deploy"
        self.assertTrue(problems(jobs, self.nodes))

    def test_absolute_pipeline_path_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["IaC-Homelab-Pipeline"]["pipeline"] = str(ROOT / "Jenkinsfile-peer")
        self.assertTrue(problems(jobs, self.nodes))

    def test_pipeline_path_escaping_the_checkout_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["IaC-Homelab-Pipeline"]["pipeline"] = "../" + ROOT.name + "/Jenkinsfile-peer"
        self.assertTrue(problems(jobs, self.nodes))

    def test_webhook_router_without_node_passes(self):
        self.assertFalse([item for item in problems(self.jobs, self.nodes) if item.startswith("Webhook-Router")])

    def test_profile_key_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["n8n-rental"]["profile"] = "apps-publish"
        self.assertTrue(problems(jobs, self.nodes))

    def test_hcp_credential_in_nested_stage_is_refused(self):
        text = JOBS_FILE.read_text().replace("terraform: [tfstate-pg-proxmox-writer, proxmox-deploy]", "terraform: [hcp-proxmox-deploy, proxmox-deploy]")
        self.assertTrue(problems(parse_jobs(text), self.nodes))
        block = JOBS_FILE.read_text().replace(
            "      terraform: [tfstate-pg-proxmox-writer, proxmox-deploy]\n", "      terraform:\n        - proxmox-deploy\n        - hcp-proxmox-deploy\n"
        )
        self.assertTrue(problems(parse_jobs(block), self.nodes))

    def test_unrecognised_credentials_by_stage_forms_are_refused(self):
        stages = "    credentials_by_stage:\n      terraform: [tfstate-pg-proxmox-writer, proxmox-deploy]\n"
        self.assertIn(stages, JOBS_FILE.read_text())
        for replacement in [
            "    credentials_by_stage: {terraform: [hcp-proxmox-deploy]}\n",
            "    credentials_by_stage:\n      terraform: hcp-proxmox-deploy\n",
            "    credentials_by_stage:\n      'terraform': [hcp-proxmox-deploy]\n",
            "    credentials_by_stage:\n       terraform: [hcp-proxmox-deploy]\n",
        ]:
            text = JOBS_FILE.read_text().replace(stages, replacement, 1)
            with self.subTest(replacement=replacement):
                self.assertTrue(problems(parse_jobs(text), self.nodes))

    def test_quoted_or_non_boolean_enabled_is_refused(self):
        for raw in ['"false"', "'false'", "no", "null"]:
            text = JOBS_FILE.read_text().replace("    enabled: false", "    enabled: " + raw, 1)
            with self.subTest(enabled=raw):
                self.assertTrue(problems(parse_jobs(text), self.nodes))

    def test_enabled_peer_job_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["IaC-Homelab-Pipeline"]["enabled"] = True
        jobs["IaC-Homelab-Pipeline"]["evidence"] = "some evidence"
        self.assertTrue(problems(jobs, self.nodes))

    def test_enabled_exception_without_evidence_is_refused(self):
        for evidence in [None, "", "  "]:
            jobs = copy.deepcopy(self.jobs)
            jobs["n8n-rental"]["enabled"] = True
            jobs["n8n-rental"]["evidence"] = evidence
            with self.subTest(evidence=evidence):
                self.assertTrue(problems(jobs, self.nodes))

    def test_n8n_rental_is_enabled_with_evidence(self):
        job = self.jobs["n8n-rental"]
        self.assertIs(job["enabled"], True)
        self.assertTrue(job["evidence"])
        self.assertEqual(problems(self.jobs, self.nodes), [])

    def test_fourth_identity_is_refused(self):
        text = NODES_FILE.read_text()
        self.assertEqual(len(PEER_IDENTITIES), 3)
        extra = text.replace("jenkins_casc_nodes:\n", "jenkins_casc_nodes:\n  - name: iac-docbot\n", 1)
        self.assertNotEqual(parse_nodes(extra), PEER_IDENTITIES)
        jobs = copy.deepcopy(self.jobs)
        jobs["oink/doc-publisher"].update(node="iac-docbot", unix_user="iac-docbot")
        self.assertTrue(problems(jobs, self.nodes))

    def test_lane_jobs_bind_only_their_stage_tokens(self):
        lane = {name: job for name, job in self.jobs.items() if is_lane_job(name)}
        self.assertEqual(sorted(lane), sorted(EXPECTED_LANE_STAGES))
        for name, job in lane.items():
            with self.subTest(job=name):
                self.assertEqual(job["node"], LANE_IDENTITY)
                self.assertIs(job["enabled"], name in ENABLED_PEER_EXCEPTIONS)
                self.assertEqual(job.get("credentials_by_stage", {}), EXPECTED_LANE_STAGES[name])
                self.assertTrue(job["pipeline"].startswith("ci/jenkins/Jenkinsfile-"))

    def test_deployment_jobs_never_run_on_the_lane(self):
        for name, job in self.jobs.items():
            if not is_lane_job(name):
                with self.subTest(job=name):
                    self.assertNotEqual(job.get("node"), LANE_IDENTITY)

    def test_lane_job_on_a_deployment_identity_is_refused(self):
        for identity in ["iac-deploy", "iac-apps"]:
            jobs = copy.deepcopy(self.jobs)
            jobs["pr/repo-validation"].update(node=identity, unix_user=identity)
            with self.subTest(identity=identity):
                self.assertTrue(problems(jobs, self.nodes))

    def test_deployment_job_on_the_lane_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["IaC-Homelab-Pipeline"].update(node=LANE_IDENTITY, unix_user=LANE_IDENTITY)
        self.assertTrue(problems(jobs, self.nodes))

    def test_deployment_or_scan_credential_on_the_lane_is_refused(self):
        for credential in ["proxmox-deploy", "ansible-deploy-ssh", "n8n-api-key", "jenkins-ci-gitea-token"]:
            text = JOBS_FILE.read_text().replace(
                "      claude_review: [claude-code-oauth-token]\n",
                f"      claude_review: [claude-code-oauth-token, {credential}]\n",
            )
            with self.subTest(credential=credential):
                self.assertTrue(problems(parse_jobs(text), self.nodes))
            text = JOBS_FILE.read_text().replace("comment: [claude-review-gitea-token]", f"comment: [{credential}]")
            with self.subTest(credential=credential, stage="comment"):
                self.assertTrue(problems(parse_jobs(text), self.nodes))

    def test_enabled_unlisted_lane_job_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["oink/doc-publisher"].update(enabled=True, evidence="some evidence")
        self.assertTrue(problems(jobs, self.nodes))

    def test_peer_pipeline_without_lightweight_checkout_false_is_refused(self):
        for change in [lambda job: job.pop("lightweight_checkout"), lambda job: job.update(lightweight_checkout=True),
                       lambda job: job.update(lightweight_checkout="false")]:
            jobs = copy.deepcopy(self.jobs)
            change(jobs["IaC-Homelab-Pipeline"])
            self.assertTrue(problems(jobs, self.nodes))


if __name__ == "__main__":
    unittest.main()
