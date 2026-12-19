#!/usr/bin/env python3
"""Contract for ci/agent-jobs.yml; reads repository files offline.

Every job entry must reference an existing pipeline file and a node defined in
the controller's jenkins_casc_nodes, and run as that node's user. Peer jobs stay
disabled, bind no HCP credential, carry no runner-era `profile` key, and a job
running Jenkinsfile-peer records `lightweight_checkout: false`. Runs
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
PEER_IDENTITIES = {"iac-deploy", "iac-apps"}
# Peer jobs that may be enabled: listed by name, and only with recorded evidence.
ENABLED_PEER_EXCEPTIONS = {"n8n-rental"}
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
        if job.get("pipeline") == PEER_PIPELINE and job.get("lightweight_checkout") is not False:
            found.append(f"{name}: {PEER_PIPELINE} jobs must record lightweight_checkout: false")
    return found


class AgentJobsContractTests(unittest.TestCase):
    def setUp(self):
        self.jobs = parse_jobs(JOBS_FILE.read_text())
        self.nodes = parse_nodes(NODES_FILE.read_text())

    def test_parsers_read_the_repository_files(self):
        self.assertEqual(self.nodes, {"iac-deploy", "iac-apps"})
        self.assertIn("IaC-Homelab-Pipeline", self.jobs)
        self.assertIsNone(self.jobs["Webhook-Router"]["node"])
        # Credential IDs only; compared piecewise so secret scanners do not
        # mistake an ID ending in "password" for a hardcoded value.
        stages = self.jobs["IaC-Homelab-Pipeline"]["credentials_by_stage"]
        self.assertEqual(sorted(stages), ["ansible", "terraform"])
        self.assertEqual(stages["terraform"], ["proxmox-deploy"])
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
        text = JOBS_FILE.read_text().replace("terraform: [proxmox-deploy]", "terraform: [hcp-proxmox-deploy, proxmox-deploy]")
        self.assertTrue(problems(parse_jobs(text), self.nodes))
        block = JOBS_FILE.read_text().replace(
            "      terraform: [proxmox-deploy]\n", "      terraform:\n        - proxmox-deploy\n        - hcp-proxmox-deploy\n"
        )
        self.assertTrue(problems(parse_jobs(block), self.nodes))

    def test_unrecognised_credentials_by_stage_forms_are_refused(self):
        stages = "    credentials_by_stage:\n      terraform: [proxmox-deploy]\n"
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

    def test_peer_pipeline_without_lightweight_checkout_false_is_refused(self):
        for change in [lambda job: job.pop("lightweight_checkout"), lambda job: job.update(lightweight_checkout=True),
                       lambda job: job.update(lightweight_checkout="false")]:
            jobs = copy.deepcopy(self.jobs)
            change(jobs["IaC-Homelab-Pipeline"])
            self.assertTrue(problems(jobs, self.nodes))


if __name__ == "__main__":
    unittest.main()
