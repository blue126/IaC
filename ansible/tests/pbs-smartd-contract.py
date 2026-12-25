#!/usr/bin/env python3
"""Verify the PBS smartd role contract without contacting any host."""
from pathlib import Path
import unittest

from ansible.plugins.filter.core import FilterModule
from jinja2 import Environment, StrictUndefined
import yaml

ROOT = Path(__file__).resolve().parents[2]
JINJA = Environment(undefined=StrictUndefined)
JINJA.filters["bool"] = FilterModule().filters()["bool"]


def evaluate(expression, variables):
    return JINJA.compile_expression(expression, undefined_to_none=False)(**variables)


ROLE = ROOT / "ansible/roles/pbs"


class PbsSmartdContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playbook = yaml.safe_load((ROOT / "ansible/playbooks/deploy-pbs.yml").read_text())
        cls.verify_play = next(play for play in playbook if play["name"] == "Verify PBS Deployment")
        cls.verify_tasks = cls.verify_play["tasks"]

    def smartd_assertion(self):
        task = next(
            (task for task in self.verify_tasks if task.get("name") == "Assert smartmontools service is running"),
            None,
        )
        self.assertIsNotNone(task, "Missing read-only smartmontools service assertion in PBS Verify")
        return task

    def test_smartd_defaults_to_enabled(self):
        defaults = (ROLE / "defaults/main.yml").read_text(encoding="utf-8")
        self.assertRegex(defaults, r"(?m)^pbs_smartd_enabled:\s*true\s*$")

    def test_smartd_verify_assertion_reuses_service_facts_and_is_read_only(self):
        task = self.smartd_assertion()
        tasks = self.verify_tasks
        service_facts = next(
            index for index, item in enumerate(tasks) if "ansible.builtin.service_facts" in item
        )
        pbs_assertion = next(
            index for index, item in enumerate(tasks) if item.get("name") == "Assert PBS service is running"
        )
        smartd_assertion = tasks.index(task)

        self.assertEqual(self.verify_play["tags"], ["verify"])
        self.assertLess(service_facts, pbs_assertion)
        self.assertLess(pbs_assertion, smartd_assertion)
        self.assertEqual(
            task["ansible.builtin.assert"]["that"],
            [
                "'smartmontools.service' in ansible_facts.services",
                "ansible_facts.services['smartmontools.service'].state == 'running'",
            ],
        )
        self.assertEqual(task["ansible.builtin.assert"]["fail_msg"], "smartmontools service is not running")
        self.assertEqual(
            task["when"],
            "pbs_smartd_enabled | default(pbs_verify_defaults.pbs_smartd_enabled) | bool",
        )
        self.assertEqual(
            sum("ansible.builtin.service_facts" in item for item in tasks),
            1,
            "The smartmontools check should reuse the existing service facts task",
        )
        self.assertFalse(
            any(module in task for module in (
                "ansible.builtin.command",
                "ansible.builtin.shell",
                "ansible.builtin.service",
                "ansible.builtin.systemd_service",
            ))
        )

    def test_smartd_verify_gate_defaults_to_enabled_and_respects_explicit_disable(self):
        gate = self.smartd_assertion()["when"]
        defaults = {"pbs_verify_defaults": {"pbs_smartd_enabled": True}}

        self.assertIs(evaluate(gate, defaults), True)
        self.assertIs(evaluate(gate, dict(defaults, pbs_smartd_enabled=False)), False)
        self.assertIs(evaluate(gate, dict(defaults, pbs_smartd_enabled="false")), False)

    def test_smartd_verify_passes_when_service_is_running(self):
        conditions = self.smartd_assertion()["ansible.builtin.assert"]["that"]
        facts = {"ansible_facts": {"services": {"smartmontools.service": {"state": "running"}}}}

        self.assertTrue(all(evaluate(condition, facts) for condition in conditions))

    def test_smartd_verify_fails_when_service_is_missing(self):
        conditions = self.smartd_assertion()["ansible.builtin.assert"]["that"]
        facts = {"ansible_facts": {"services": {}}}

        self.assertFalse(all(evaluate(condition, facts) for condition in conditions))

    def test_smartd_verify_fails_when_service_is_not_running(self):
        conditions = self.smartd_assertion()["ansible.builtin.assert"]["that"]
        facts = {"ansible_facts": {"services": {"smartmontools.service": {"state": "stopped"}}}}

        self.assertFalse(all(evaluate(condition, facts) for condition in conditions))

    def test_smartd_include_is_gated_and_independently_tagged(self):
        role_tasks = (ROLE / "tasks/main.yml").read_text(encoding="utf-8")
        include = (
            "- ansible.builtin.include_tasks: smartd.yml\n"
            "  tags: [smartd]\n"
            "  args:\n"
            "    apply:\n"
            "      tags: [smartd]\n"
            "  when: pbs_smartd_enabled | bool"
        )
        self.assertIn(include, role_tasks)
        other_role_tasks = role_tasks.replace(include, "", 1)
        self.assertNotIn("smartd", other_role_tasks)

    def test_smartd_tasks_install_drop_in_reload_then_start_service(self):
        tasks = (ROLE / "tasks/smartd.yml").read_text(encoding="utf-8")
        self.assertIn(
            "- name: Install smartmontools package\n"
            "  ansible.builtin.apt:\n"
            "    name: smartmontools\n"
            "    state: present",
            tasks,
        )
        self.assertIn(
            "- name: Ensure smartmontools systemd drop-in directory exists\n"
            "  ansible.builtin.file:\n"
            "    path: /etc/systemd/system/smartmontools.service.d\n"
            "    state: directory\n"
            "    owner: root\n"
            "    group: root\n"
            "    mode: \"0755\"",
            tasks,
        )
        self.assertIn(
            "- name: Allow smartd to run inside the PBS VM\n"
            "  ansible.builtin.copy:\n"
            "    dest: /etc/systemd/system/smartmontools.service.d/10-allow-vm.conf\n"
            "    content: |\n"
            "      # Disks are PCI/HBA passthrough into this VM; the host cannot see them.\n"
            "      [Unit]\n"
            "      ConditionVirtualization=\n"
            "    owner: root\n"
            "    group: root\n"
            "    mode: \"0644\"\n"
            "  notify: Reload systemd manager configuration",
            tasks,
        )
        self.assertIn(
            "- name: Reload systemd handlers before starting smartmontools\n"
            "  ansible.builtin.meta: flush_handlers",
            tasks,
        )
        self.assertIn(
            "- name: Ensure smartmontools is enabled and started\n"
            "  ansible.builtin.systemd_service:\n"
            "    name: smartmontools.service\n"
            "    enabled: true\n"
            "    state: started",
            tasks,
        )
        ordered_tasks = (
            "Install smartmontools package",
            "Ensure smartmontools systemd drop-in directory exists",
            "Allow smartd to run inside the PBS VM",
            "Reload systemd handlers before starting smartmontools",
            "Ensure smartmontools is enabled and started",
        )
        positions = [tasks.index(name) for name in ordered_tasks]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn("smartd.conf", tasks)

    def test_systemd_reload_handler_is_tagged_for_smartd_runs(self):
        handlers = (ROLE / "handlers/main.yml").read_text(encoding="utf-8")
        self.assertIn(
            "- name: Reload systemd manager configuration\n"
            "  ansible.builtin.systemd_service:\n"
            "    daemon_reload: true\n"
            "  tags: [smartd]",
            handlers,
        )

    def test_role_docs_explain_passthrough_disk_monitoring(self):
        documentation = (ROLE / "README.md").read_text(encoding="utf-8")
        self.assertIn("直通盘只能在 VM 内部进行 SMART 监控", documentation)


if __name__ == "__main__":
    unittest.main(verbosity=2)
