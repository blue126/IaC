#!/usr/bin/env python3
"""Offline unit tests for PVE upgrade decision helpers."""

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PLUGIN_PATH = ROOT / "ansible/roles/pve-host-upgrade/filter_plugins/pve_host_upgrade.py"


def load_plugin():
    if not PLUGIN_PATH.is_file():
        raise AssertionError(f"upgrade filter plugin is missing: {PLUGIN_PATH}")
    spec = importlib.util.spec_from_file_location("pve_host_upgrade", PLUGIN_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AptPlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = load_plugin()

    def test_normal_upgrade_plan_is_safe_and_reports_changes(self):
        output = """\
Reading package lists... Done
Building dependency tree... Done
Calculating upgrade... Done
Inst pve-manager [9.3.1] (9.3.2 Debian:stable)
Inst proxmox-ve [9.3.1] (9.3.2 Debian:stable)
Conf pve-manager (9.3.2 Debian:stable)
1 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.
"""

        result = self.plugin.pve_host_upgrade_parse_apt_plan(
            output,
            ["proxmox-ve", "pve-manager"],
            "9.3.1",
        )

        self.assertTrue(result["safe"])
        self.assertTrue(result["has_changes"])
        self.assertEqual(result["protected_removals"], [])
        self.assertEqual(result["pve_manager_candidate"], "9.3.2")
        self.assertEqual(result["reasons"], [])

    def test_removing_a_protected_core_package_is_rejected(self):
        output = """\
The following packages will be REMOVED:
  proxmox-ve pve-manager
Remv proxmox-ve [9.3.1]
Remv pve-manager [9.3.1]
0 upgraded, 0 newly installed, 2 to remove and 0 not upgraded.
"""

        result = self.plugin.pve_host_upgrade_parse_apt_plan(
            output,
            ["proxmox-ve", "pve-manager"],
            "9.3.1",
        )

        self.assertFalse(result["safe"])
        self.assertEqual(result["protected_removals"], ["proxmox-ve", "pve-manager"])
        self.assertTrue(any("protected" in reason.lower() for reason in result["reasons"]))

    def test_empty_upgrade_plan_is_safe_noop(self):
        output = """\
Reading package lists... Done
Building dependency tree... Done
Calculating upgrade... Done
0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.
"""

        result = self.plugin.pve_host_upgrade_parse_apt_plan(
            output,
            ["proxmox-ve", "pve-manager"],
            "9.3.1",
        )

        self.assertTrue(result["safe"])
        self.assertFalse(result["has_changes"])
        self.assertEqual(result["reasons"], [])

    def test_empty_or_unrecognized_simulation_output_is_not_treated_as_noop(self):
        result = self.plugin.pve_host_upgrade_parse_apt_plan(
            "", ["proxmox-ve", "pve-manager"], "9.3.1"
        )

        self.assertFalse(result["safe"])
        self.assertTrue(any("simulation output" in reason.lower() for reason in result["reasons"]))

    def test_cross_major_pve_manager_upgrade_is_rejected(self):
        output = "Inst pve-manager [9.3.1] (10.0.0 Debian:testing)\n"

        result = self.plugin.pve_host_upgrade_parse_apt_plan(
            output,
            ["proxmox-ve", "pve-manager"],
            "9.3.1",
        )

        self.assertFalse(result["safe"])
        self.assertEqual(result["pve_manager_candidate"], "10.0.0")
        self.assertTrue(any("major" in reason.lower() for reason in result["reasons"]))


class UpgradeGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = load_plugin()

    def setUp(self):
        self.nics = [{"name": "eno1", "mac": "02:00:00:00:00:01"}]
        self.bridges = [{"name": "vmbr0", "type": "linux", "ports": ["eno1"]}]
        self.bridge_addresses = {"vmbr0": ["192.0.2.10/24"]}
        self.boot = {
            "loader": "GRUB",
            "root_fs": "ext4",
            "boot_on_lvm": True,
            "one_shot_rollback": "unsupported",
            "rollback_method": None,
        }
        self.valid_window = {
            "timezone": "Australia/Sydney",
            "weekdays": [0],
            "start": "02:00",
            "end": "04:00",
        }
        from datetime import datetime
        from zoneinfo import ZoneInfo

        self.outside_window_epoch = datetime(
            2026, 12, 21, 5, 0, tzinfo=ZoneInfo("Australia/Sydney")
        ).timestamp()
        self.inside_window_epoch = datetime(
            2026, 12, 21, 3, 0, tzinfo=ZoneInfo("Australia/Sydney")
        ).timestamp()

    def gate(self, hostname, **overrides):
        values = {
            "hostname": hostname,
            "boot": self.boot,
            "nics": self.nics,
            "bridges": self.bridges,
            "bridge_addresses": self.bridge_addresses,
            "backup_window": None,
            "console_confirmed": False,
            "maintenance_confirmed": False,
            "backup_window_clear_confirmed": False,
            "now_epoch": self.outside_window_epoch,
        }
        values.update(overrides)
        return self.plugin.pve_host_upgrade_gate(**values)

    def test_grub_lvm_host_requires_explicit_console_or_onsite_confirmation(self):
        result = self.gate("pve1")

        self.assertFalse(result["approved"])
        self.assertTrue(any("console access" in reason.lower() and "on-site" in reason.lower()
                            for reason in result["reasons"]))

    def test_console_confirmation_allows_unsupported_rollback_host(self):
        result = self.gate("pve1", console_confirmed=True)

        self.assertTrue(result["approved"], result["reasons"])

    def test_pve0_requires_console_and_maintenance_confirmations(self):
        boot = dict(self.boot, loader="proxmox-boot-tool/UEFI", boot_on_lvm=None,
                    one_shot_rollback="unknown")
        result = self.gate("pve0", boot=boot)

        self.assertFalse(result["approved"])
        self.assertTrue(any("console access" in reason.lower() and "on-site" in reason.lower()
                            for reason in result["reasons"]))
        self.assertTrue(any("maintenance" in reason.lower() for reason in result["reasons"]))

    def test_claimed_supported_rollback_does_not_bypass_manual_console_gate(self):
        boot = dict(
            self.boot,
            loader="proxmox-boot-tool/UEFI",
            root_fs="zfs",
            boot_on_lvm=None,
            one_shot_rollback="supported",
            rollback_method="proxmox-boot-tool kernel pin --next-boot",
        )
        result = self.gate(
            "pve0", boot=boot, maintenance_confirmed=True
        )

        self.assertFalse(result["approved"])
        self.assertTrue(any("console access" in reason.lower() for reason in result["reasons"]))

    def test_pve2_rejects_an_unconfigured_backup_window(self):
        result = self.gate(
            "pve2",
            console_confirmed=True,
            backup_window=None,
            backup_window_clear_confirmed=True,
        )

        self.assertFalse(result["approved"])
        self.assertTrue(any("backup window" in reason.lower() for reason in result["reasons"]))

    def test_pve2_rejects_a_window_that_is_active_now(self):
        result = self.gate(
            "pve2",
            console_confirmed=True,
            backup_window=self.valid_window,
            backup_window_clear_confirmed=True,
            now_epoch=self.inside_window_epoch,
        )

        self.assertFalse(result["approved"])
        self.assertTrue(any("inside the configured backup window" in reason.lower()
                            for reason in result["reasons"]))

    def test_pve2_requires_explicit_confirmation_that_maintenance_avoids_window(self):
        result = self.gate(
            "pve2",
            console_confirmed=True,
            backup_window=self.valid_window,
            backup_window_clear_confirmed=False,
            now_epoch=self.outside_window_epoch,
        )

        self.assertFalse(result["approved"])
        self.assertTrue(any("confirm" in reason.lower() and "backup window" in reason.lower()
                            for reason in result["reasons"]))

    def test_missing_bridge_addresses_fails_closed_before_mutation(self):
        result = self.gate("pve1", console_confirmed=True, bridge_addresses=None)

        self.assertFalse(result["approved"])
        self.assertTrue(any("bridge IP" in reason for reason in result["reasons"]))

    def test_bridge_inventory_validator_requires_every_bridge_to_have_an_explicit_ip_list(self):
        valid = self.plugin.pve_host_upgrade_bridge_config_errors(
            self.nics, self.bridges, self.bridge_addresses
        )
        missing = self.plugin.pve_host_upgrade_bridge_config_errors(
            self.nics, self.bridges, None
        )

        self.assertEqual(valid, [])
        self.assertTrue(any("bridge IP" in reason for reason in missing))


class PostUpgradeAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plugin = load_plugin()

    def test_bridge_ip_matches_all_expected_global_addresses(self):
        results = [{
            "item": {"key": "vmbr0", "value": ["192.0.2.10/24"]},
            "rc": 0,
            "stdout": '[{"ifname":"vmbr0","addr_info":[{"family":"inet","local":"192.0.2.10","prefixlen":24,"scope":"global"},{"family":"inet","local":"127.0.0.1","prefixlen":8,"scope":"host"}]}]',
        }]

        drift = self.plugin.pve_host_upgrade_bridge_address_drift(
            {"vmbr0": ["192.0.2.10/24"]}, results
        )

        self.assertEqual(drift, [])

    def test_bridge_ip_mismatch_is_reported(self):
        results = [{
            "item": {"name": "vmbr0"},
            "rc": 0,
            "stdout": '[{"ifname":"vmbr0","addr_info":[{"family":"inet","local":"192.0.2.11","prefixlen":24,"scope":"global"}]}]',
        }]

        drift = self.plugin.pve_host_upgrade_bridge_address_drift(
            {"vmbr0": ["192.0.2.10/24"]}, results
        )

        self.assertTrue(any("vmbr0" in reason and "expected" in reason.lower()
                            for reason in drift))

    def test_bridge_ip_query_failure_is_reported(self):
        drift = self.plugin.pve_host_upgrade_bridge_address_drift(
            {"vmbr0": []}, [{"item": {"name": "vmbr0"}, "rc": 1, "stdout": ""}]
        )

        self.assertTrue(any("vmbr0" in reason and "query failed" in reason.lower()
                            for reason in drift))

    def test_corosync_requires_quorate_yes(self):
        self.assertEqual(
            self.plugin.pve_host_upgrade_corosync_drift("Quorate: Yes\n", 0), []
        )
        self.assertTrue(
            self.plugin.pve_host_upgrade_corosync_drift("Quorate: No\n", 0)
        )
        self.assertTrue(
            self.plugin.pve_host_upgrade_corosync_drift("Quorate: Yes\n", 1)
        )

    def test_pbs_vm_249_and_tank_must_both_be_healthy(self):
        qm_status = {"rc": 0, "stdout": "status: running\n"}
        pool_status = {"rc": 0, "stdout": "ONLINE\n"}
        self.assertEqual(self.plugin.pve_host_upgrade_pbs_drift(qm_status, pool_status), [])
        self.assertTrue(self.plugin.pve_host_upgrade_pbs_drift(
            {"rc": 0, "stdout": "status: stopped\n"}, pool_status
        ))
        self.assertTrue(self.plugin.pve_host_upgrade_pbs_drift(
            qm_status, {"rc": 0, "stdout": "DEGRADED\n"}
        ))

    def test_systemd_upgrade_result_requires_success_and_zero_exit(self):
        successful = "ActiveState=active\nSubState=exited\nResult=success\nExecMainStatus=0\n"
        self.assertEqual(self.plugin.pve_host_upgrade_systemd_result(successful), {
            "ok": True,
            "result": "success",
            "exit_status": 0,
            "reason": None,
        })
        failed = successful.replace("Result=success", "Result=exit-code").replace(
            "ExecMainStatus=0", "ExecMainStatus=100"
        )
        self.assertFalse(self.plugin.pve_host_upgrade_systemd_result(failed)["ok"])


def load_backup_helper():
    path = ROOT / "ansible/roles/pve-host-upgrade/files/pve-upgrade-backup.py"
    if not path.is_file():
        raise AssertionError(f"upgrade backup helper is missing: {path}")
    spec = importlib.util.spec_from_file_location("pve_upgrade_backup", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BackupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helper = load_backup_helper()

    def test_backup_contains_nonsecret_configuration_and_excludes_secret_locations(self):
        import tarfile
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root) / "source"
            destination = Path(temporary_root) / "backup"
            contents = {
                "etc/pve/corosync.conf": "totem {\n  cluster_name: test\n}\n",
                "etc/pve/datacenter.cfg": "keyboard: en-us\n",
                "etc/pve/storage.cfg": "password: do-not-copy-storage-secret\n",
                "etc/pve/priv/authkey.key": "do-not-copy-pve-private-secret\n",
                "etc/network/interfaces": "auto lo\niface lo inet loopback\n",
                "etc/systemd/network/10-node.link": "[Link]\nName=eno1\n",
                "etc/systemd/network/99-test.netdev": "Kind=bridge\n",
                "etc/default/grub": "GRUB_TIMEOUT=5\n",
                "etc/kernel/cmdline": "root=ZFS=rpool/ROOT/pve-1\n",
                "boot/grub/grub.cfg": "set default=0\n",
                "etc/hostname": "pve1\n",
            }
            for relative_path, content in contents.items():
                target = root / relative_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

            archive_path = self.helper.create_backup(
                source_root=root,
                destination_dir=destination,
                node="pve1",
                timestamp="1234567890",
                installed_packages_text="pve-manager\t9.3.1\n",
            )

            archive = Path(archive_path)
            self.assertTrue(archive.is_file())
            self.assertGreater(archive.stat().st_size, 0)
            with tarfile.open(archive, mode="r:gz") as tar:
                names = set(tar.getnames())
                payload = b"".join(tar.extractfile(name).read()
                                  for name in names if tar.getmember(name).isfile())
            self.assertIn("etc/pve/corosync.conf", names)
            self.assertIn("etc/network/interfaces", names)
            self.assertIn("etc/systemd/network/10-node.link", names)
            self.assertIn("etc/default/grub", names)
            self.assertIn("var/lib/dpkg/status-packages.txt", names)
            self.assertNotIn("etc/pve/storage.cfg", names)
            self.assertNotIn("etc/pve/priv/authkey.key", names)
            self.assertIn("etc/systemd/network/99-test.netdev", names)
            for secret in (b"do-not-copy-storage-secret", b"do-not-copy-pve-private-secret",
                           b"do-not-copy-netdev-secret"):
                self.assertNotIn(secret, payload)

    def test_backup_includes_allowlisted_systemd_network_files(self):
        import tarfile
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root) / "source"
            files = {
                "etc/pve/datacenter.cfg": "keyboard: en-us",
                "etc/network/interfaces": "auto lo",
                "etc/default/grub": "GRUB_TIMEOUT=5",
                "etc/systemd/network/20-lan.network": "Name=vmbr0",
            }
            for relative_path, content in files.items():
                target = root / relative_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

            archive_path = self.helper.create_backup(
                source_root=root,
                destination_dir=Path(temporary_root) / "backup",
                node="pve1",
                timestamp="1234567891",
                installed_packages_text="pve-manager 9.3.1",
            )
            with tarfile.open(archive_path, mode="r:gz") as archive:
                self.assertIn("etc/systemd/network/20-lan.network", archive.getnames())

    def test_backup_accepts_numeric_corosync_totem_token(self):
        import tarfile
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root) / "source"
            files = {
                "etc/pve/corosync.conf": "totem {\n  token: 10000\n}\n",
                "etc/pve/datacenter.cfg": "keyboard: en-us\n",
                "etc/network/interfaces": "auto lo\niface lo inet loopback\n",
                "etc/default/grub": "GRUB_TIMEOUT=5\n",
            }
            for relative_path, content in files.items():
                target = root / relative_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

            archive_path = self.helper.create_backup(
                source_root=root,
                destination_dir=Path(temporary_root) / "backup",
                node="pve1",
                timestamp="1234567893",
                installed_packages_text="pve-manager 9.3.1",
            )

            with tarfile.open(archive_path, mode="r:gz") as archive:
                self.assertIn("etc/pve/corosync.conf", archive.getnames())

    def test_backup_still_refuses_non_numeric_corosync_token(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root) / "source"
            files = {
                "etc/pve/corosync.conf": "totem {\n  token: secret-value-must-not-leak\n}\n",
                "etc/pve/datacenter.cfg": "keyboard: en-us\n",
                "etc/network/interfaces": "auto lo\niface lo inet loopback\n",
                "etc/default/grub": "GRUB_TIMEOUT=5\n",
            }
            for relative_path, content in files.items():
                target = root / relative_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

            with self.assertRaises(self.helper.BackupError) as error:
                self.helper.create_backup(
                    source_root=root,
                    destination_dir=Path(temporary_root) / "backup",
                    node="pve1",
                    timestamp="1234567894",
                    installed_packages_text="pve-manager 9.3.1",
                )

            self.assertNotIn("secret-value-must-not-leak", str(error.exception))
            self.assertIn("etc/pve/corosync.conf", str(error.exception))

    def test_backup_refuses_secret_systemd_network_file_without_echoing_value(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root) / "source"
            files = {
                "etc/pve/datacenter.cfg": "keyboard: en-us",
                "etc/network/interfaces": "auto lo",
                "etc/default/grub": "GRUB_TIMEOUT=5",
                "etc/systemd/network/50-wireguard.netdev": "PrivateKey key-value-must-not-leak",
            }
            for relative_path, content in files.items():
                target = root / relative_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

            with self.assertRaises(self.helper.BackupError) as error:
                self.helper.create_backup(
                    source_root=root,
                    destination_dir=Path(temporary_root) / "backup",
                    node="pve1",
                    timestamp="1234567892",
                    installed_packages_text="pve-manager 9.3.1",
                )

            self.assertNotIn("key-value-must-not-leak", str(error.exception))
            self.assertIn("etc/systemd/network/50-wireguard.netdev", str(error.exception))

    def test_backup_refuses_secret_marker_in_allowlisted_file_without_echoing_value(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary_root:
            root = Path(temporary_root) / "source"
            interfaces = root / "etc/network/interfaces"
            interfaces.parent.mkdir(parents=True)
            interfaces.write_text("iface vmbr0 inet static\n  token secret-value-must-not-leak\n",
                                  encoding="utf-8")
            pve_config = root / "etc/pve/datacenter.cfg"
            pve_config.parent.mkdir(parents=True)
            pve_config.write_text("keyboard: en-us\n", encoding="utf-8")
            grub_config = root / "etc/default/grub"
            grub_config.parent.mkdir(parents=True)
            grub_config.write_text("GRUB_TIMEOUT=5\n", encoding="utf-8")

            with self.assertRaises(self.helper.BackupError) as error:
                self.helper.create_backup(
                    source_root=root,
                    destination_dir=Path(temporary_root) / "backup",
                    node="pve1",
                    timestamp="1234567890",
                    installed_packages_text="pve-manager\t9.3.1\n",
                )

            self.assertNotIn("secret-value-must-not-leak", str(error.exception))
            self.assertIn("etc/network/interfaces", str(error.exception))


if __name__ == "__main__":
    unittest.main()
