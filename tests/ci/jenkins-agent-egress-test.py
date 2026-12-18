#!/usr/bin/env python3
"""Contract for the CT110 per-identity egress rules and the agent update gate.

Renders the nftables template from the role defaults with dummy UIDs, then
evaluates the rendered agent chain against the egress matrix (AD-10). On Linux
the rendered file also goes through `nft -c`. Reads repository files only.

REPO_VALIDATION_REQUIRE_ALL=1 turns a missing prerequisite (jinja2, PyYAML,
or nft on Linux) into a failure instead of a skip.
"""

import ipaddress
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / "ansible/roles/jenkins-agent"
PLAYBOOK = ROOT / "ansible/playbooks/deploy-jenkins-agent.yml"
REQUIRE_ALL = os.environ.get("REPO_VALIDATION_REQUIRE_ALL") == "1"
UIDS = {"iac-deploy": 1001, "iac-apps": 1002}

try:
    import jinja2
    import yaml
except ImportError as error:  # pragma: no cover - depends on the runner
    if REQUIRE_ALL:
        sys.exit(f"jenkins-agent-egress-test needs jinja2 and PyYAML: {error}")
    print(f"NOT RUN: tests/ci/jenkins-agent-egress-test.py (needs jinja2 and PyYAML: {error})")
    sys.exit(0)


def defaults():
    return yaml.safe_load((ROLE / "defaults/main.yml").read_text())


def render(template=None, variables=None, uids=UIDS):
    source = template if template is not None else (ROLE / "templates/jenkins-agent-egress.nft.j2").read_text()
    # Same block handling as Ansible's template module (trim_blocks on).
    environment = jinja2.Environment(trim_blocks=True, keep_trailing_newline=True, undefined=jinja2.StrictUndefined)
    values = {**defaults(), **(variables or {})}
    values["jenkins_agent_provisioned_ids"] = {
        "results": [{"item": {"name": name}, "stdout": str(uid)} for name, uid in uids.items()]
    }
    return environment.from_string(source).render(**values)


def chain(text, name):
    match = re.search(r"\tchain " + name + r" \{\n(.*?)\n\t\}", text, re.DOTALL)
    return [line.strip() for line in match.group(1).splitlines() if line.strip()] if match else []


def set_elements(text, name):
    match = re.search(r"\tset " + name + r" \{.*?elements = \{([^}]*)\}", text, re.DOTALL)
    return [ipaddress.ip_network(item.strip()) for item in match.group(1).split(",")] if match else []


RULE = re.compile(
    r"^(?:meta skuid (?P<uid>\d+) )?"
    r"(?:(?P<family>ip6?) daddr (?P<daddr>@\w+|[0-9a-fA-F:.]+) )?"
    r"(?:(?P<proto>tcp|udp) dport (?P<port>\d+) )?"
    r"(?P<verdict>accept|reject)$"
)


def verdict(text, uid, address, proto, port):
    """First matching verdict of the rendered agent chain for a new connection."""
    address = ipaddress.ip_address(address)
    sets = {"@private_v4": set_elements(text, "private_v4"), "@private_v6": set_elements(text, "private_v6")}
    for line in chain(text, "agent_egress"):
        if line in ('oif "lo" accept', "ct state established,related accept"):
            continue  # loopback and replies; probes below use neither
        rule = RULE.match(line)
        if rule is None:
            raise AssertionError(f"unrecognized rule: {line}")
        if rule["uid"] and int(rule["uid"]) != uid:
            continue
        if rule["family"] and (rule["family"] == "ip6") != (address.version == 6):
            continue
        if rule["daddr"]:
            if rule["daddr"].startswith("@"):
                if not any(address in network for network in sets[rule["daddr"]]):
                    continue
            elif address != ipaddress.ip_address(rule["daddr"]):
                continue
        if rule["proto"] and (rule["proto"] != proto or int(rule["port"]) != port):
            continue
        return rule["verdict"]
    return "accept"  # falls off the chain: the output policy accepts


def matrix_problems(text):
    found = []
    deploy, apps = UIDS["iac-deploy"], UIDS["iac-apps"]
    cases = [
        # (uid, address, proto, port, expected)
        (deploy, "192.168.1.107", "tcp", 8080, "accept"),
        (deploy, "192.168.1.50", "tcp", 8006, "accept"),
        (deploy, "192.168.1.52", "tcp", 8006, "accept"),
        (deploy, "192.168.1.106", "tcp", 22, "accept"),
        (apps, "192.168.1.107", "tcp", 8080, "accept"),
        (apps, "192.168.1.107", "tcp", 3000, "accept"),
        (apps, "192.168.1.107", "tcp", 2222, "accept"),
        (apps, "192.168.1.106", "tcp", 22, "accept"),
        (apps, "192.168.1.105", "tcp", 443, "accept"),
        # Another identity's target.
        (deploy, "192.168.1.107", "tcp", 3000, "reject"),
        (deploy, "192.168.1.107", "tcp", 2222, "reject"),
        (apps, "192.168.1.50", "tcp", 8006, "reject"),
        (apps, "192.168.1.52", "tcp", 8006, "reject"),
        (deploy, "192.168.1.105", "tcp", 443, "reject"),
        (apps, "192.168.1.105", "tcp", 22, "reject"),
        # DNS only to the declared resolver.
        (deploy, "192.168.1.1", "udp", 53, "accept"),
        (apps, "192.168.1.1", "tcp", 53, "accept"),
        (deploy, "8.8.8.8", "udp", 53, "reject"),
        (deploy, "192.168.1.1", "tcp", 80, "reject"),
        # Public HTTPS only.
        (deploy, "140.82.112.3", "tcp", 443, "accept"),
        (apps, "2606:4700::1111", "tcp", 443, "accept"),
        (deploy, "140.82.112.3", "tcp", 22, "reject"),
        (apps, "140.82.112.3", "tcp", 80, "reject"),
        (deploy, "140.82.112.3", "udp", 443, "reject"),
    ]
    # Undeclared private destinations, including HTTPS on them.
    for address in ["192.168.1.200", "10.0.0.5", "172.16.0.1", "100.64.0.1", "169.254.169.254",
                    "fd00::1", "fc00::1", "fe80::1"]:
        for uid in UIDS.values():
            for port in [22, 443]:
                cases.append((uid, address, "tcp", port, "reject"))
    for uid, address, proto, port, expected in cases:
        actual = verdict(text, uid, address, proto, port)
        if actual != expected:
            found.append(f"uid {uid} -> {address} {proto}/{port}: {actual}, expected {expected}")
    output = chain(text, "output")
    hook = "type filter hook output priority filter; policy accept;"
    jump = "meta skuid { " + ", ".join(str(uid) for uid in sorted(UIDS.values())) + " } jump agent_egress"
    if output != [hook, jump]:
        found.append(f"output chain must only jump for both identities: {output}")
    agent = chain(text, "agent_egress")
    if agent[:2] != ['oif "lo" accept', "ct state established,related accept"]:
        found.append("agent chain must start with loopback and established/related")
    if not agent or agent[-1] != "reject":
        found.append("agent chain must end with reject")
    lines = text.splitlines()
    head = [line for line in lines if line and not line.startswith("#")][:2]
    if head != ["table inet jenkins_agent_egress", "delete table inet jenkins_agent_egress"]:
        found.append("rules must replace only their own table")
    if "flush ruleset" in text or re.search(r"^table (?!inet )", text, re.MULTILINE):
        found.append("rules must use table inet and never flush the ruleset")
    if "skuid iac-" in text:
        found.append("rules must use numeric UIDs")
    v4 = set(set_elements(text, "private_v4"))
    v6 = set(set_elements(text, "private_v6"))
    for network in ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "169.254.0.0/16"]:
        if ipaddress.ip_network(network) not in v4:
            found.append(f"private_v4 lacks {network}")
    for network in ["fc00::/7", "fe80::/10"]:
        if ipaddress.ip_network(network) not in v6:
            found.append(f"private_v6 lacks {network}")
    return found


class EgressRulesTests(unittest.TestCase):
    def setUp(self):
        self.text = render()

    def test_rendered_rules_meet_the_matrix(self):
        self.assertEqual(matrix_problems(self.text), [])

    def test_declared_targets_are_private_and_not_oci_ssh(self):
        for name, targets in defaults()["jenkins_agent_egress_targets"].items():
            for target in targets:
                with self.subTest(identity=name, target=target):
                    self.assertTrue(ipaddress.ip_address(target["ip"]).is_private)
                    self.assertIn(target["proto"], ["tcp", "udp"])
        self.assertEqual(sorted(defaults()["jenkins_agent_egress_targets"]), ["iac-apps", "iac-deploy"])

    def test_weakened_rules_fail(self):
        template = (ROLE / "templates/jenkins-agent-egress.nft.j2").read_text()
        for old, new in [
            ("\t\tip daddr @private_v4 reject\n", ""),
            ("\t\tip6 daddr @private_v6 reject\n", ""),
            ("\t\treject\n\t}", "\t}"),
            ("meta skuid {{ result.stdout | int }} ", ""),
            ("10.0.0.0/8, ", ""),
            ("tcp dport 443 accept", "tcp dport { 22, 443 } accept"),
        ]:
            with self.subTest(old=old):
                self.assertIn(old, template)
                try:
                    problems = matrix_problems(render(template.replace(old, new)))
                except AssertionError:
                    problems = ["unparsable"]
                self.assertTrue(problems)

    def test_undeclared_private_target_fails(self):
        targets = defaults()["jenkins_agent_egress_targets"]
        targets["iac-deploy"].append({"ip": "192.168.1.107", "proto": "tcp", "port": 3000})
        self.assertTrue(matrix_problems(render(variables={"jenkins_agent_egress_targets": targets})))
        self.assertTrue(matrix_problems(render(variables={"jenkins_agent_dns_resolvers": ["192.168.1.1", "8.8.8.8"]})))

    def test_nft_accepts_the_rendered_rules(self):
        if platform.system() != "Linux":
            self.skipTest("nft -c needs Linux")
        nft = shutil.which("nft") or next((path for path in ["/usr/sbin/nft", "/sbin/nft"] if os.path.exists(path)), None)
        if nft is None:
            if REQUIRE_ALL:
                self.fail("nft is required under REPO_VALIDATION_REQUIRE_ALL=1")
            self.skipTest("nft is not installed")
        with tempfile.NamedTemporaryFile("w", suffix=".nft") as rules:
            rules.write(self.text)
            rules.flush()
            command = [nft, "-c", "-f", rules.name]
            if os.geteuid() != 0:
                command = ["sudo", "-n"] + command
            result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0 and os.geteuid() != 0 and "password" in result.stderr and not REQUIRE_ALL:
            self.skipTest("nft -c needs passwordless sudo")
        self.assertEqual(result.returncode, 0, result.stderr)


class UnitAndGateTests(unittest.TestCase):
    def test_agent_unit_requires_the_loaded_table(self):
        unit = (ROLE / "templates/jenkins-agent.service.j2").read_text()
        # No Requires=: starting nftables.service would run the stock flush ruleset.
        self.assertNotRegex(unit, r"(?m)^(Requires|BindsTo|Wants)=.*nftables")
        self.assertRegex(unit, r"(?m)^After=.*\bnftables\.service\b")
        self.assertRegex(unit, r"(?m)^ExecStartPre=\+/usr/sbin/nft list table inet jenkins_agent_egress$")
        self.assertRegex(unit, r"(?m)^RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6$")

    def test_rules_load_before_agents_start(self):
        runtime = yaml.safe_load((ROLE / "tasks/runtime.yml").read_text())
        names = [task["name"] for task in runtime]
        rules = next(task for task in runtime if "jenkins-agent-egress.nft" in str(task.get("ansible.builtin.template", {})))
        self.assertEqual(rules["ansible.builtin.template"]["validate"], "nft -c -f %s")
        load = next(task for task in runtime if task.get("ansible.builtin.command") == "nft -f /etc/nftables.d/jenkins-agent-egress.nft")
        self.assertLess(names.index("Read provisioned peer Unix IDs"), names.index(rules["name"]))
        self.assertLess(names.index(rules["name"]), names.index(load["name"]))
        self.assertNotIn("notify", load)  # a task, not a handler
        self.assertNotIn("when", load)  # loads on every run
        self.assertLess(names.index("Create shared Jenkins agent marker group"), names.index("Create Jenkins agent accounts"))

    def test_update_gate_runs_in_pre_tasks_before_common(self):
        deploy = yaml.safe_load(PLAYBOOK.read_text())[0]
        self.assertEqual(deploy["roles"][0], "common")
        gate = deploy.get("pre_tasks", [])
        text = yaml.safe_dump(gate)
        self.assertIn("jenkins_agent_maintenance_confirmed | default(false) | bool", text)
        self.assertIn("/var/lib/jenkins-agent-markers/{{ item }}/in-progress", text)
        self.assertIn("pgrep", text)
        self.assertIn("status.MainPID", text)
        self.assertNotIn("tasks", deploy)


if __name__ == "__main__":
    unittest.main()
