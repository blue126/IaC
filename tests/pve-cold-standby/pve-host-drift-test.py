#!/usr/bin/env python3
"""Offline tests for PVE host pinning and drift evaluation."""

import base64
import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PLUGIN_PATH = ROOT / "ansible/roles/pve-host-config/filter_plugins/pve_host_drift.py"
TEMPLATE_PATH = ROOT / "ansible/roles/pve-host-config/templates/manual-link.link.j2"


def load_plugin():
    spec = importlib.util.spec_from_file_location("pve_host_drift", PLUGIN_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load filter plugin from {PLUGIN_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PLUGIN = load_plugin()


class PveHostConfigurationTests(unittest.TestCase):
    def test_manual_link_targets_pair_configured_files_with_nics(self):
        targets = PLUGIN.pve_host_link_targets(
            [
                {"name": "eno1", "mac": "8c:16:45:f1:45:6c"},
                {"name": "enp1s0", "mac": "f4:52:14:55:66:10"},
            ],
            [
                "/etc/systemd/network/10-pve1-eno1.link",
                "/etc/systemd/network/10-pve1-cx3.link",
            ],
            "manual-link",
        )
        self.assertEqual(
            targets,
            [
                {
                    "name": "eno1",
                    "mac": "8c:16:45:f1:45:6c",
                    "path": "/etc/systemd/network/10-pve1-eno1.link",
                },
                {
                    "name": "enp1s0",
                    "mac": "f4:52:14:55:66:10",
                    "path": "/etc/systemd/network/10-pve1-cx3.link",
                },
            ],
        )

    def test_native_and_none_pinning_produce_no_manual_link_targets(self):
        nics = [{"name": "nic0", "mac": "d8:9e:f3:10:db:a1"}]
        files = ["/usr/local/lib/systemd/network/50-pmx-nic*.link"]
        self.assertEqual(PLUGIN.pve_host_link_targets(nics, files, "native"), [])
        self.assertEqual(PLUGIN.pve_host_link_targets(nics, [], "none"), [])

    def test_manual_link_mapping_rejects_a_file_count_mismatch(self):
        with self.assertRaises(ValueError):
            PLUGIN.pve_host_link_targets(
                [{"name": "eno1", "mac": "8c:16:45:f1:45:6c"}],
                [],
                "manual-link",
            )

    def test_mac_assertion_requires_the_expected_interface_and_mac(self):
        facts = {
            "interfaces": ["eno1", "enp1s0"],
            "eno1": {"macaddress": "8C:16:45:F1:45:6C"},
            "enp1s0": {"macaddress": "F4:52:14:55:66:10"},
        }
        self.assertTrue(PLUGIN.pve_host_has_nic_mac("f4:52:14:55:66:10", "enp1s0", facts))
        self.assertFalse(PLUGIN.pve_host_has_nic_mac("00:00:00:00:00:01", "enp1s0", facts))

    def test_mac_assertion_rejects_same_card_with_a_drifted_name(self):
        facts = {
            "interfaces": ["enp1s0f0np0"],
            "enp1s0f0np0": {"macaddress": "F4:52:14:55:66:10"},
        }
        self.assertFalse(PLUGIN.pve_host_has_nic_mac("f4:52:14:55:66:10", "enp1s0", facts))

    def test_mac_assertion_ignores_bridge_with_shared_mac_in_either_fact_order(self):
        for interface_order in (
            ["enp1s0", "vmbr1"],
            ["vmbr1", "enp1s0"],
        ):
            facts = {
                "interfaces": interface_order,
                "enp1s0": {"macaddress": "F4:52:14:55:66:10"},
                "vmbr1": {"macaddress": "F4:52:14:55:66:10"},
            }
            with self.subTest(interface_order=interface_order):
                self.assertTrue(
                    PLUGIN.pve_host_has_nic_mac("f4:52:14:55:66:10", "enp1s0", facts)
                )

    def test_mac_assertion_normalizes_ansible_fact_keys(self):
        for name, fact_name in (("enp1s0-port", "enp1s0_port"), ("eth0:1", "eth0_1")):
            facts = {
                "interfaces": [name],
                fact_name: {"macaddress": "F4:52:14:55:66:10"},
            }
            with self.subTest(name=name):
                self.assertTrue(
                    PLUGIN.pve_host_has_nic_mac("f4:52:14:55:66:10", name, facts)
                )

    def test_link_template_renders_the_existing_name_without_renaming(self):
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        rendered = template.replace("{{ item.mac }}", "f4:52:14:55:66:10").replace(
            "{{ item.name }}", "enp1s0"
        )
        self.assertEqual(
            rendered,
            "[Match]\nMACAddress=f4:52:14:55:66:10\n\n[Link]\nName=enp1s0\n",
        )


class PveHostDriftTests(unittest.TestCase):
    def expected(self):
        return {
            "nics": [
                {"name": "eno1", "mac": "8c:16:45:f1:45:6c"},
                {"name": "enp1s0", "mac": "f4:52:14:55:66:10"},
            ],
            "bridges": [
                {"name": "vmbr0", "type": "linux", "ports": ["eno1"]},
                {"name": "vmbr1", "type": "ovs", "ports": ["enp1s0"]},
            ],
            "boot": {"loader": "GRUB", "root_fs": "ext4", "boot_on_lvm": True},
            "pinning": {
                "method": "manual-link",
                "files": [
                    "/etc/systemd/network/10-pve1-eno1.link",
                    "/etc/systemd/network/10-pve1-cx3.link",
                ],
            },
        }

    def observed(self):
        expected_link_files = {
            "/etc/systemd/network/10-pve1-eno1.link": (
                "[Match]\nMACAddress=8c:16:45:f1:45:6c\n\n[Link]\nName=eno1\n"
            ),
            "/etc/systemd/network/10-pve1-cx3.link": (
                "[Match]\nMACAddress=f4:52:14:55:66:10\n\n[Link]\nName=enp1s0\n"
            ),
        }
        return {
            "interfaces": [
                {
                    "ifname": "eno1",
                    "address": "8c:16:45:f1:45:6c",
                    "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
                    "operstate": "UP",
                },
                {
                    "ifname": "enp1s0",
                    "address": "f4:52:14:55:66:10",
                    "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
                    "operstate": "UP",
                },
                {
                    "ifname": "vmbr0",
                    "address": "00:00:00:00:00:01",
                    "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
                    "operstate": "UP",
                    "linkinfo": {"info_kind": "bridge"},
                },
                {
                    "ifname": "vmbr1",
                    "address": "00:00:00:00:00:02",
                    "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
                    "operstate": "UP",
                    "linkinfo": {"info_kind": "openvswitch"},
                },
            ],
            "bridge_details": [
                {
                    "item": {"name": "vmbr0"},
                    "rc": 0,
                    "stdout": '[{"ifname":"vmbr0","linkinfo":{"info_kind":"bridge"}}]',
                },
                {
                    "item": {"name": "vmbr1"},
                    "rc": 0,
                    "stdout": '[{"ifname":"vmbr1","linkinfo":{"info_kind":"openvswitch"}}]',
                },
            ],
            "ovs_bridge_checks": [
                {"item": {"name": "vmbr0"}, "rc": 2, "stdout": ""},
                {"item": {"name": "vmbr1"}, "rc": 0, "stdout": ""},
            ],
            "linux_bridge_members": [
                {
                    "item": {"name": "vmbr0"},
                    "rc": 0,
                    "stdout": '[{"ifname":"eno1","master":"vmbr0"}]',
                }
            ],
            "ovs_bridge_members": [
                {
                    "item": {"name": "vmbr1"},
                    "rc": 0,
                    "stdout": "enp1s0\n",
                }
            ],
            "manual_link_files": [
                {
                    "item": {"path": path},
                    "rc": 0,
                    "content": base64.b64encode(content.encode()).decode(),
                }
                for path, content in expected_link_files.items()
            ],
            "native_link_files": [],
            "reboot_required_marker": False,
            "running_kernel": "7.0.14-34-pve",
            "installed_kernels": ["vmlinuz-7.0.14-34-pve"],
            "failed_units": [],
            "boot_facts": {"loader": "GRUB", "root_fs": "ext4", "boot_on_lvm": True},
        }

    def drift(self, expected=None, observed=None):
        values = self.expected() if expected is None else expected
        actual = self.observed() if observed is None else observed
        return PLUGIN.pve_host_state_drift(
            actual,
            values["nics"],
            values["bridges"],
            values["boot"],
            values["pinning"],
        )

    def test_matching_host_facts_have_no_drift(self):
        report = self.drift()
        self.assertEqual(report["drift"], [])

    def test_bridge_sharing_member_mac_is_not_reported_as_duplicate_physical_nic(self):
        observed = self.observed()
        observed["interfaces"][2]["address"] = "8c:16:45:f1:45:6c"
        observed["interfaces"][3]["address"] = "f4:52:14:55:66:10"

        report = self.drift(observed=observed)

        self.assertEqual(report["drift"], [])

    def test_detects_enp1s0_renamed_to_enp1s0f0np0(self):
        observed = self.observed()
        observed["interfaces"][1]["ifname"] = "enp1s0f0np0"
        report = self.drift(observed=observed)
        self.assertTrue(
            any("expected enp1s0" in item and "enp1s0f0np0" in item for item in report["drift"]),
            report,
        )

    def test_detects_nic_name_drift_when_bridge_shares_the_nic_mac(self):
        observed = self.observed()
        observed["interfaces"][1]["ifname"] = "enp1s0f0np0"
        observed["interfaces"][3]["address"] = "f4:52:14:55:66:10"

        report = self.drift(observed=observed)

        self.assertTrue(
            any("expected enp1s0" in item and "enp1s0f0np0" in item for item in report["drift"]),
            report,
        )

    def test_linux_bridge_missing_member_and_member_not_up_are_reported(self):
        observed = self.observed()
        observed["linux_bridge_members"][0]["stdout"] = "[]"
        observed["interfaces"][0]["flags"] = ["BROADCAST", "MULTICAST"]
        observed["interfaces"][0]["operstate"] = "DOWN"
        report = self.drift(observed=observed)
        self.assertTrue(any("vmbr0" in item and "eno1" in item and "member" in item for item in report["drift"]))
        self.assertTrue(any("eno1" in item and "UP" in item for item in report["drift"]))

    def test_ovs_bridge_type_and_member_drift_are_reported_separately(self):
        observed = self.observed()
        observed["ovs_bridge_checks"][1]["rc"] = 2
        observed["bridge_details"][1]["stdout"] = (
            '[{"ifname":"vmbr1","linkinfo":{"info_kind":"bridge"}}]'
        )
        observed["ovs_bridge_members"][0]["stdout"] = ""
        observed["linux_bridge_members"].append(
            {"item": {"name": "vmbr1"}, "rc": 0, "stdout": "[]"}
        )
        report = self.drift(observed=observed)
        self.assertTrue(any("vmbr1" in item and "type" in item for item in report["drift"]))
        self.assertTrue(any("vmbr1" in item and "enp1s0" in item and "member" in item for item in report["drift"]))

    def test_link_file_content_mismatch_is_reported(self):
        observed = self.observed()
        observed["manual_link_files"][1]["content"] = base64.b64encode(
            b"[Match]\nMACAddress=f4:52:14:55:66:10\n\n[Link]\nName=enp1s0f0np0\n"
        ).decode()
        report = self.drift(observed=observed)
        self.assertTrue(any("10-pve1-cx3.link" in item for item in report["drift"]))

    def test_pending_reboot_failed_units_and_boot_mismatch_are_reported(self):
        observed = self.observed()
        observed["reboot_required_marker"] = True
        observed["failed_units"] = ["networking.service loaded failed failed Network setup"]
        observed["boot_facts"]["loader"] = "proxmox-boot-tool/UEFI"
        report = self.drift(observed=observed)
        self.assertTrue(any("reboot" in item.lower() for item in report["drift"]))
        self.assertTrue(any("systemctl --failed" in item for item in report["drift"]))
        self.assertTrue(any("loader" in item for item in report["drift"]))

    def test_serialized_ip_facts_and_systemctl_failure_are_handled(self):
        observed = self.observed()
        observed["interfaces"] = json.dumps(observed["interfaces"])
        observed["systemctl_rc"] = 127

        report = self.drift(observed=observed)

        self.assertTrue(any("systemctl --failed command failed with rc=127" in item for item in report["drift"]))
        self.assertFalse(any("NIC facts unavailable" in item for item in report["drift"]))

    def test_unknown_expected_bridge_fields_are_reported_but_not_misclassified_as_drift(self):
        expected = self.expected()
        expected["bridges"] = [{"name": "vmbr0", "type": None, "ports": None}]
        report = self.drift(expected=expected)
        self.assertEqual(report["drift"], [])
        self.assertTrue(any("vmbr0" in item for item in report["unverified"]))

    def test_unknown_bridge_type_still_checks_known_member_port(self):
        expected = self.expected()
        expected["bridges"][0]["type"] = None
        observed = self.observed()
        observed["linux_bridge_members"][0]["stdout"] = "[]"

        report = self.drift(expected=expected, observed=observed)

        self.assertTrue(any("vmbr0" in item and "eno1" in item and "member" in item for item in report["drift"]))
        self.assertTrue(any("vmbr0" in item and "type is unknown" in item for item in report["unverified"]))

    def test_version_and_kernel_spread_is_informational(self):
        report = PLUGIN.pve_host_version_spread(
            {
                "pve0": {"pve_version": "pve-manager/9.3.1/a", "kernel": "7.0.14-32-pve"},
                "pve1": {"pve_version": "pve-manager/9.3.1/b", "kernel": "7.0.14-34-pve"},
                "pve2": {"pve_version": "pve-manager/9.3.1/c", "kernel": "7.0.14-32-pve"},
            },
            ["pve0", "pve1", "pve2"],
        )
        self.assertTrue(any("PVE version" in item for item in report))
        self.assertTrue(any("kernel" in item.lower() for item in report))

    def test_reboot_pending_when_a_newer_kernel_is_installed(self):
        observed = self.observed()
        observed["running_kernel"] = "7.0.14-32-pve"
        observed["installed_kernels"] = ["vmlinuz-7.0.14-32-pve", "vmlinuz-7.0.14-34-pve"]
        report = self.drift(observed=observed)
        self.assertTrue(any("7.0.14-34-pve" in item and "reboot" in item.lower() for item in report["drift"]))

    def test_native_link_glob_and_each_expected_mac_name_pair_are_verified(self):
        expected = self.expected()
        expected["bridges"] = []
        expected["nics"] = [
            {"name": "nic0", "mac": "d8:9e:f3:10:db:a1"},
            {"name": "nic1", "mac": "d8:9e:f3:10:db:a3"},
        ]
        expected["pinning"] = {
            "method": "native",
            "files": ["/usr/local/lib/systemd/network/50-pmx-nic*.link"],
        }
        observed = self.observed()
        observed["interfaces"] = [
            {
                "ifname": "nic0",
                "address": "d8:9e:f3:10:db:a1",
                "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
                "operstate": "UP",
            },
            {
                "ifname": "nic1",
                "address": "d8:9e:f3:10:db:a3",
                "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"],
                "operstate": "UP",
            },
        ]
        observed["native_link_files"] = [
            {
                "item": "/usr/local/lib/systemd/network/50-pmx-nic*.link",
                "files": [
                    {"path": "/usr/local/lib/systemd/network/50-pmx-nic0.link"},
                    {"path": "/usr/local/lib/systemd/network/50-pmx-nic1.link"},
                ],
            }
        ]
        native_contents = {
            "/usr/local/lib/systemd/network/50-pmx-nic0.link": (
                "[Match]\nMACAddress=d8:9e:f3:10:db:a1\n\n[Link]\nName=nic0\n"
            ),
            "/usr/local/lib/systemd/network/50-pmx-nic1.link": (
                "[Match]\nMACAddress=d8:9e:f3:10:db:a3\n\n[Link]\nName=nic1\n"
            ),
        }
        observed["native_link_contents"] = [
            {
                "item": {"path": path},
                "rc": 0,
                "content": base64.b64encode(content.encode()).decode(),
            }
            for path, content in native_contents.items()
        ]
        self.assertEqual(self.drift(expected=expected, observed=observed)["drift"], [])

        matched_files = observed["native_link_files"][0]["files"]
        observed["native_link_files"][0]["files"] = []
        report = self.drift(expected=expected, observed=observed)
        self.assertTrue(any("no matching file found" in item for item in report["drift"]))
        observed["native_link_files"][0]["files"] = matched_files

        observed["native_link_contents"][1]["content"] = base64.b64encode(
            b"[Match]\nMACAddress=d8:9e:f3:10:db:a3\n\n[Link]\nName=nic2\n"
        ).decode()
        report = self.drift(expected=expected, observed=observed)
        self.assertTrue(any("native .link" in item and "nic1" in item for item in report["drift"]))

    def test_boot_facts_report_loader_root_filesystem_and_lvm_boot(self):
        facts = PLUGIN.pve_host_boot_facts(
            "WARN: no active ESP found; booted with grub",
            False,
            [{"mount": "/", "fstype": "ext4", "device": "/dev/mapper/pve-root"}],
            "/dev/mapper/pve-root",
            True,
        )
        self.assertEqual(facts, {"loader": "GRUB", "root_fs": "ext4", "boot_on_lvm": True})

    def test_boot_facts_report_proxmox_boot_tool_uefi(self):
        facts = PLUGIN.pve_host_boot_facts(
            {
                "rc": 0,
                "stdout": "System currently booted with uefi\n"
                "1234-ABCD is configured with: uefi (versions: 7.0.14-32-pve)",
            },
            True,
            [{"mount": "/", "fstype": "zfs", "device": "rpool/ROOT/pve-1"}],
            "/dev/disk/by-uuid/1234",
            False,
        )
        self.assertEqual(facts["loader"], "proxmox-boot-tool/UEFI")
        self.assertEqual(facts["root_fs"], "zfs")

    def test_boot_facts_report_grub_when_boot_tool_status_fails(self):
        facts = PLUGIN.pve_host_boot_facts(
            {
                "rc": 1,
                "stdout": "E: /dev/disk/by-uuid/1234 does not exist\n",
            },
            False,
            [{"mount": "/", "fstype": "ext4", "device": "/dev/mapper/pve-root"}],
            "/dev/mapper/pve-root",
            True,
        )

        self.assertEqual(facts["loader"], "GRUB")
        self.assertEqual(facts["root_fs"], "ext4")


if __name__ == "__main__":
    unittest.main(verbosity=2)
