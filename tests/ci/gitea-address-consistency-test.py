#!/usr/bin/env python3
"""Pin every Gitea LAN address literal to terraform/proxmox/gitea.tf; reads files offline.

The address stays a literal in each consumer on purpose: Jenkinsfiles fetch
source from a fixed, reviewable URL (docs/guides/jenkins-private-app-ci-contract.md)
and CT110 egress allowlists must not follow inventory changes. This test makes
gitea.tf the single declaration and fails, naming every file, when a consumer
drifts from it or a new one appears without being registered here.
"""

from pathlib import Path
import re
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]
GITEA_TF = "terraform/proxmox/gitea.tf"

# Consumer file -> number of occurrences of the Gitea address.
CONSUMERS = {
    "Jenkinsfile-peer": 1,
    "ci/jenkins/Jenkinsfile-mirror-check": 1,
    "ci/jenkins/Jenkinsfile-oink-doc-proposal": 1,
    "ci/jenkins/Jenkinsfile-oink-doc-publisher": 2,
    "ci/jenkins/Jenkinsfile-pr-review": 1,
    "ansible/playbooks/deploy-jenkins-agent.yml": 5,
    "ansible/roles/homepage/templates/services.yaml.j2": 2,
    "ansible/roles/jenkins-agent/defaults/main.yml": 3,
    "ansible/roles/jenkins/templates/jenkins.yaml.j2": 1,
}
# Historical build evidence; it must keep the address the builds actually used.
EXCLUDED = {"ci/agent-jobs.yml"}
SCOPES = ("ansible/", "ci/", "scripts/", "terraform/", "homeassistant/")


def gitea_address():
    text = (ROOT / GITEA_TF).read_text(encoding="utf-8")
    cidr = re.findall(r'^\s*ip_address\s*=\s*"([\d.]+)/\d+"', text, re.M)
    host = re.findall(r'^\s*ansible_host\s*=\s*"([\d.]+)"', text, re.M)
    if len(cidr) != 1 or len(host) != 1 or cidr != host:
        raise AssertionError("%s must declare one ip_address and one equal ansible_host, got %s and %s"
                             % (GITEA_TF, cidr, host))
    return cidr[0]


def scanned_files():
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True,
                            capture_output=True, text=True).stdout.split("\0")
    for name in listed:
        if name and name not in EXCLUDED and name != GITEA_TF and (
                name.startswith(SCOPES) or (("/" not in name) and name.startswith("Jenkinsfile"))):
            yield name


def read(name):
    try:
        return (ROOT / name).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return ""


class GiteaAddress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.address = gitea_address()
        cls.literal = re.compile(r"(?<![\d.])%s(?!\.?\d)" % re.escape(cls.address))

    def occurrences(self, name):
        return len(self.literal.findall(read(name)))

    def test_registered_consumers_use_the_terraform_address(self):
        stale = ["%s: expected %d, found %d" % (name, count, self.occurrences(name))
                 for name, count in sorted(CONSUMERS.items())
                 if self.occurrences(name) != count]
        self.assertEqual(stale, [], "Gitea address in %s is %s; update these consumers (or their "
                         "counts in this test):\n  %s" % (GITEA_TF, self.address, "\n  ".join(stale)))

    def test_every_file_with_the_address_is_registered(self):
        unregistered = sorted(name for name in scanned_files()
                              if name not in CONSUMERS and self.occurrences(name))
        self.assertEqual(unregistered, [], "register these Gitea address consumers in CONSUMERS:\n  %s"
                         % "\n  ".join(unregistered))


if __name__ == "__main__":
    unittest.main()
