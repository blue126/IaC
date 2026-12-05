#!/usr/bin/env python3
"""Contract between the HA T7910 engine and the pve2 PBS VM; reads files offline.

PR #320 renumbered PBS without touching the engine, which kept addressing the
old VMID. The engine runs inside Home Assistant with no repository access, so
its VMID stays a literal pinned here to terraform/proxmox/pbs.tf, and the HA
guest grant must follow the PBS VM resource rather than a hard-coded path.
"""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "homeassistant/scripts/t7910_engine.py"
PBS_TF = ROOT / "terraform/proxmox/pbs.tf"
ACCESS_TF = ROOT / "terraform/proxmox/pve2-ha-access.tf"
PBS_PATH_REFERENCE = "/vms/${proxmox_virtual_environment_vm.pbs.vm_id}"


def strip_hcl_comments(text):
    return "\n".join(re.sub(r"\s*(#|//).*$", "", line) for line in text.splitlines())


def resource_blocks(text, resource_type):
    """Yield (name, body) for each top-level resource of the given type."""
    pattern = re.compile(r'^resource\s+"%s"\s+"([^"]+)"\s*\{' % re.escape(resource_type), re.M)
    for match in pattern.finditer(text):
        depth, index = 1, match.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(text[index], 0)
            index += 1
        yield match.group(1), text[match.end():index - 1]


def attribute(body, name):
    match = re.search(r"^\s*%s\s*=\s*(.+?)\s*$" % re.escape(name), body, re.M)
    return match.group(1) if match else None


class EngineVmid(unittest.TestCase):
    def test_engine_pbs_vmid_matches_terraform(self):
        engine = re.findall(r"^PBS_VMID\s*=\s*(\d+)\s*$", ENGINE.read_text(encoding="utf-8"), re.M)
        self.assertEqual(len(engine), 1, "engine must define PBS_VMID exactly once")
        blocks = dict(resource_blocks(strip_hcl_comments(PBS_TF.read_text(encoding="utf-8")),
                                      "proxmox_virtual_environment_vm"))
        terraform = attribute(blocks["pbs"], "vm_id")
        self.assertEqual(
            engine[0], terraform,
            "homeassistant/scripts/t7910_engine.py PBS_VMID=%s but terraform/proxmox/pbs.tf "
            "vm_id=%s; update the engine and redeploy it with scripts/ha-t7910-sync.sh"
            % (engine[0], terraform))

    def test_engine_has_no_other_pve2_vmid_literal(self):
        source = ENGINE.read_text(encoding="utf-8")
        self.assertNotRegex(source, r"/qemu/\d+", "engine API paths must use PBS_VMID")


class GuestGrant(unittest.TestCase):
    def setUp(self):
        self.text = strip_hcl_comments(ACCESS_TF.read_text(encoding="utf-8"))
        locals_match = re.search(r"^locals\s*\{(.*?)^\}", self.text, re.M | re.S)
        self.locals = {}
        if locals_match:
            for name, value in re.findall(r'^\s*(\w+)\s*=\s*"(.*)"\s*$', locals_match.group(1), re.M):
                self.locals[name] = value

    def resolve(self, expression):
        match = re.fullmatch(r"local\.(\w+)", expression)
        if match:
            return self.locals.get(match.group(1))
        return expression.strip('"')

    def test_no_literal_or_all_guest_vms_path(self):
        self.assertNotRegex(self.text, r"/vms/\d", "no literal /vms/<id> path")
        self.assertNotRegex(self.text, r'"/vms/?"', "no all-guest /vms grant")

    def test_guest_role_is_granted_only_on_the_pbs_vm(self):
        guest_acls = []
        for name, body in resource_blocks(self.text, "proxmox_virtual_environment_acl"):
            role = attribute(body, "role_id") or ""
            path = self.resolve(attribute(body, "path") or "")
            if "ha_guest_power_audit" in role or "HA_GuestPowerAudit" in role:
                guest_acls.append(name)
                self.assertEqual(path, PBS_PATH_REFERENCE, "%s must grant only the PBS VM" % name)
            else:
                self.assertFalse((path or "").startswith("/vms"), "%s grants a guest path" % name)
        self.assertEqual(len(guest_acls), 2, "expected the user and token guest grants")


if __name__ == "__main__":
    unittest.main()
