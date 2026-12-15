#!/usr/bin/env python3
"""Contract for ci/agent-jobs.yml; reads repository files offline.

Every job entry must reference an existing pipeline file, a node defined in the
controller's jenkins_casc_nodes and run as that node's user, and a surviving
execution profile. Runs unconditionally in repo-validation, where PyYAML is not
guaranteed, so the two simple files are parsed with the standard library only.
"""

from pathlib import Path
import copy
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
JOBS_FILE = ROOT / "ci/agent-jobs.yml"
NODES_FILE = ROOT / "ansible/roles/jenkins/defaults/main.yml"
PROFILES = {"deploy", "apps-publish", "apps-validation"}


def scalar(value):
    value = value.strip()
    if value in {"null", "~", ""}:
        return None
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def parse_jobs(text):
    """Return {job: {key: scalar}} for the direct keys of each entry under jobs:."""
    jobs, in_jobs, current = {}, False, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            in_jobs = line.rstrip() == "jobs:"
            current = None
            continue
        if not in_jobs:
            continue
        match = re.match(r"^  ([^\s:#][^:]*):\s*$", line)
        if match:
            current = jobs.setdefault(match.group(1), {})
            continue
        match = re.match(r"^    ([A-Za-z_][\w-]*):(.*)$", line)
        if match and current is not None:
            current[match.group(1)] = scalar(match.group(2))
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
        if (node is not None or "profile" in job) and job.get("profile") not in PROFILES:
            found.append(f"{name}: unknown profile {job.get('profile')!r}")
    return found


class AgentJobsContractTests(unittest.TestCase):
    def setUp(self):
        self.jobs = parse_jobs(JOBS_FILE.read_text())
        self.nodes = parse_nodes(NODES_FILE.read_text())

    def test_parsers_read_the_repository_files(self):
        self.assertEqual(self.nodes, {"iac-deploy", "iac-apps"})
        self.assertIn("IaC-Homelab-Pipeline", self.jobs)
        self.assertEqual(self.jobs["IaC-Homelab-Pipeline"]["profile"], "deploy")
        self.assertIsNone(self.jobs["Webhook-Router"]["node"])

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

    def test_node_bound_job_without_profile_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        del jobs["n8n-rental"]["profile"]
        self.assertTrue(problems(jobs, self.nodes))

    def test_unknown_profile_is_refused(self):
        jobs = copy.deepcopy(self.jobs)
        jobs["IaC-Homelab-Pipeline"]["profile"] = "plan"
        self.assertTrue(problems(jobs, self.nodes))


if __name__ == "__main__":
    unittest.main()
