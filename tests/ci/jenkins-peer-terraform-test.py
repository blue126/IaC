#!/usr/bin/env python3
"""Unit tests for scripts/jenkins/peer-terraform.py.

Each case runs the helper as a process in a throwaway checkout, with a fake
`terraform` on PATH that records its calls. No network, state or credential.
The real Terraform and Postgres run in tests/tfstate-pg/run-peer-check.sh.
"""

import hashlib
from importlib.machinery import SourceFileLoader
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
HELPER = "scripts/jenkins/peer-terraform.py"
helper = SourceFileLoader("peer_terraform", str(REPO / HELPER)).load_module()
LINEAGE = "11111111-2222-3333-4444-555555555555"
PASSWORD = "fixture-only-value"
VM, LXC = "proxmox_virtual_environment_vm", "proxmox_virtual_environment_container"
ACL, HOST = "proxmox_virtual_environment_acl", "ansible_host"
REGISTRY = f"""schema: 1
roots:
  terraform/oci:
    phase: pg
    writer: mac
  terraform/proxmox:
    phase: pg
    database: tfstate_proxmox
    writer: jenkins-agent
    writer_role: tf_proxmox_writer
    lineage: {LINEAGE}
"""

FAKE_TERRAFORM = """#!{python} -IS
import json, os, pathlib, sys
fake = pathlib.Path({fake!r})
with open(fake / "calls", "a") as log:
    log.write(json.dumps({{"args": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd()}}) + "\\n")
codes = json.loads((fake / "codes").read_text())
command = sys.argv[1]
if command == "state":
    sys.stdout.write((fake / "state").read_text())
elif command == "show":
    sys.stdout.write((fake / "plan").read_text())
else:
    print("fake terraform", command, "output")
if command == "plan" and codes.get("plan") in (0, 2):
    pathlib.Path("tfplan").write_text("saved plan")
if command == "apply" and codes.get("errored"):
    pathlib.Path("errored.tfstate").write_text("partial state")
sys.exit(codes.get(command, 0))
"""

# Redirect the two absolute paths, then run the helper as Jenkins does.
DRIVER = """
import pathlib, sys
from importlib.machinery import SourceFileLoader
sys.dont_write_bytecode = True
module = SourceFileLoader("helper", sys.argv[1]).load_module()
module.PROC, module.ERRORED_DIR = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
sys.exit(module.main(sys.argv[4:]))
"""


def host_resource(*names):
    return {"mode": "managed", "type": HOST, "name": "h",
            "instances": [{"attributes": {"name": name, "variables": {}}} for name in names]}


def state(**changes):
    return {"version": 4, "serial": 7, "lineage": LINEAGE, "resources": [host_resource("n8n", "caddy")], **changes}


def change(kind, actions, before=None, after=None, *, unknown=None, importing=None, previous=None, mode="managed"):
    entry = {"address": f"{kind}.probe", "mode": mode, "type": kind,
             "change": {"actions": actions, "before": before, "after": after, "after_unknown": unknown or {}}}
    if importing is not None:
        entry["change"]["importing"] = importing
    if previous:
        entry["previous_address"] = previous
    return entry


def plan(*changes, **extra):
    return {"format_version": "1.2", "applyable": True, "complete": True, "errored": False,
            "resource_changes": list(changes), **extra}


def host(name, address=None):
    return {"name": name, "variables": {"ansible_host": address} if address else {}}


class HelperCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "workspace"
        self.tf = self.root / "terraform/proxmox"
        self.fake, self.proc = self.base / "fake", self.base / "proc"
        self.errored, self.run_root = self.base / "errored-state", self.base / "run"
        for directory in [self.tf, self.root / "ci", self.root / "scripts/jenkins", self.fake, self.run_root]:
            directory.mkdir(parents=True)
        shutil.copy(REPO / HELPER, self.root / HELPER)
        self.registry(REGISTRY)
        self.backend('terraform {\n  backend "pg" {}\n}\n')
        binary = self.fake / "terraform"
        binary.write_text(FAKE_TERRAFORM.format(python=sys.executable, fake=str(self.fake)))
        binary.chmod(0o755)
        self.codes()
        self.state(state())
        self.plan(plan())
        self.process(1, "java")

    def registry(self, text):
        (self.root / "ci/tfstate-writers.yml").write_text(text)

    def backend(self, text):
        (self.tf / "versions.tf").write_text(text)

    def codes(self, **codes):
        (self.fake / "codes").write_text(json.dumps(codes))

    def state(self, value):
        (self.fake / "state").write_text(value if isinstance(value, str) else json.dumps(value))

    def plan(self, value):
        (self.fake / "plan").write_text(value if isinstance(value, str) else json.dumps(value))

    def process(self, pid, name, status="S"):
        directory = self.proc / str(pid)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "stat").write_text(f"{pid} ({name}) {status} 1 1 1 0\n")

    def run_helper(self, *arguments, drop=(), **env):
        environment = {"PATH": f"{self.fake}:/usr/bin:/bin", "HOME": str(self.base), "PGPASSWORD": PASSWORD,
                       "TF_VARS": "/secret/proxmox.tfvars", "RUN_ROOT": str(self.run_root), "BUILD_NUMBER": "42", **env}
        for name in drop:
            environment.pop(name, None)
        result = subprocess.run(
            [sys.executable, "-S", "-c", DRIVER, str(self.root / HELPER), str(self.proc), str(self.errored), *arguments],
            env=environment, text=True, capture_output=True, timeout=60)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)
        return result

    def calls(self):
        log = self.fake / "calls"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def commands(self):
        return [call["args"][0] for call in self.calls()]

    def refused(self, *arguments, says=(), **env):
        result = self.run_helper(*arguments, **env)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("REFUSED", result.stderr)
        for text in [says] if isinstance(says, str) else says:
            self.assertIn(text, result.stderr)
        return result

    def passed(self, *arguments, **env):
        result = self.run_helper(*arguments, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in result.stdout.splitlines())


class RegistryTests(HelperCase):
    def test_matching_registry_passes_without_terraform_or_credentials(self):
        self.assertEqual(self.passed("registry", drop=["PGPASSWORD", "TF_VARS"]), {})
        self.assertEqual(self.calls(), [])

    def test_repository_today_is_refused(self):
        self.registry((REPO / "ci/tfstate-writers.yml").read_text())
        self.backend((REPO / "terraform/proxmox/versions.tf").read_text())
        self.refused("registry", says=["phase: 'local'", "writer: 'jenkins-controller'", "declared 'local'"])

    def test_each_wrong_or_missing_field_is_named(self):
        for name in ["phase", "database", "writer", "writer_role", "lineage"]:
            line = re.search(rf"    {name}: .*\n", REGISTRY.split("terraform/proxmox:")[1]).group(0)
            head, tail = REGISTRY.split("terraform/proxmox:")
            for label, replacement in [("wrong", f"    {name}: other\n"), ("missing", ""), ("repeated", line * 2)]:
                with self.subTest(field=name, case=label):
                    self.registry(head + "terraform/proxmox:" + tail.replace(line, replacement))
                    self.refused("registry", says="repeats" if label == "repeated" else f"{name}:")

    def test_unreadable_or_absent_entry_is_refused(self):
        self.registry(REGISTRY.replace("terraform/proxmox", "terraform/other"))
        self.refused("registry", says="found 0")
        self.registry(REGISTRY + REGISTRY.split("roots:\n")[1])
        self.refused("registry", says="found 2")
        (self.root / "ci/tfstate-writers.yml").unlink()
        self.refused("registry", says="unreadable")

    def test_backend_declaration_must_be_one_empty_pg_block(self):
        for text, reason in [
            ('terraform {\n  backend "local" {}\n}\n', "declared 'local'"),
            ("terraform {}\n", "found 0"),
            ('# backend "pg" {}\nterraform {}\n', "found 0"),
            ('/* backend "pg" {} */\n// backend "pg" {}\nterraform {}\n', "found 0"),
            ('terraform {\n  backend "pg" {}\n  backend "local" {}\n}\n', "found 2"),
            ('terraform {\n  backend "pg" {\n    conn_str = "postgres://other"\n  }\n}\n', "must be empty"),
            ('terraform {\n  backend "pg" {}\n  cloud {}\n}\n', "cloud block"),
        ]:
            with self.subTest(text=text):
                self.backend(text)
                self.refused("registry", says=reason)

    def test_override_files_are_checked_too(self):
        (self.tf / "backend_override.tf").write_text('terraform {\n  backend "local" {}\n}\n')
        self.refused("registry", says="found 2")
        (self.tf / "backend_override.tf").rename(self.tf / "x.tf.json")
        self.refused("registry", says="x.tf.json")

    def test_local_state_files_are_named(self):
        for name in ["terraform.tfstate", "terraform.tfstate.backup", "errored.tfstate"]:
            with self.subTest(name=name):
                (self.tf / name).write_text("{}")
                self.refused("registry", says=name)
                (self.tf / name).unlink()

    def test_every_credentialed_step_repeats_the_check(self):
        self.registry(REGISTRY.replace("writer: jenkins-agent", "writer: jenkins-controller"))
        for arguments in [("state-check",), ("plan",), ("apply", "0" * 64), ("inventory",)]:
            with self.subTest(command=arguments[0]):
                self.refused(*arguments, says="writer:")
        self.assertEqual(self.calls(), [])


class StateCheckTests(HelperCase):
    def test_passes_and_connects_as_the_writer(self):
        self.assertEqual(self.passed("state-check", PGHOST="evil", PG_CONN_STR="postgres://evil", TF_LOG="trace",
                                     TF_CLI_ARGS_plan="-lock=false", TF_WORKSPACE="other", TF_DATA_DIR="/x"), {})
        self.assertEqual([call["args"] for call in self.calls()],
                         [["init", "-input=false", "-lockfile=readonly"], ["state", "pull"]])
        for call in self.calls():
            env = call["env"]
            self.assertEqual(call["cwd"], str(self.tf))
            self.assertEqual((env["PGUSER"], env["PGPASSWORD"]), ("tf_proxmox_writer", PASSWORD))
            self.assertEqual(env["PG_CONN_STR"], "postgres://tfstate.willfan.me/tfstate_proxmox?sslmode=verify-full&sslrootcert="
                             f"{self.root}/ansible/roles/tfstate-pg/files/server.crt")
            for name in ["PG_SKIP_SCHEMA_CREATION", "PG_SKIP_TABLE_CREATION", "PG_SKIP_INDEX_CREATION"]:
                self.assertEqual(env[name], "true")
            for name in ["PGHOST", "TF_LOG", "TF_CLI_ARGS_plan", "TF_WORKSPACE", "TF_DATA_DIR"]:
                self.assertNotIn(name, env)
            self.assertNotIn(PASSWORD, " ".join(call["args"]))
        self.assertTrue((REPO / "ansible/roles/tfstate-pg/files/server.crt").is_file())

    def test_unusable_state_is_refused(self):
        for value, reason in [
            (state(serial=0, lineage="", resources=[]), "is empty"),
            ("", "is empty"),
            (state(resources=[]), "no resources"),
            ("{not json " + "secret-in-state", "not a valid JSON"),
            ("[]", "not a valid JSON"),
            (state(serial=None), "no valid serial"),
        ]:
            with self.subTest(value=value):
                self.state(value)
                result = self.refused("state-check", says=reason)
                self.assertNotIn("secret-in-state", result.stderr)

    def test_wrong_lineage_prints_both_values(self):
        self.state(state(lineage="99999999-2222-3333-4444-555555555555"))
        self.refused("state-check", says=["99999999-2222", LINEAGE])

    def test_failed_init_or_pull_and_missing_password_are_refused(self):
        self.codes(init=1)
        self.refused("state-check", says="init failed")
        self.codes(state=1)
        self.refused("state-check", says="state pull failed")
        self.refused("state-check", drop=["PGPASSWORD"], says="PGPASSWORD")


class PlanTests(HelperCase):
    def test_no_change(self):
        self.codes(plan=0)
        self.assertEqual(self.passed("plan"), {
            "changes": "no", "plan_sha256": hashlib.sha256(b"saved plan").hexdigest(), "serial": "7",
            "add": "0", "change": "0", "destroy": "0"})
        self.assertEqual(self.commands(), ["state", "plan"])
        self.assertEqual(self.calls()[1]["args"], ["plan", "-input=false", "-lock-timeout=5m", "-detailed-exitcode",
                                                   "-var-file=/secret/proxmox.tfvars", "-out=tfplan"])

    def test_changes_are_counted_and_digested(self):
        self.codes(plan=2)
        guest = {"vm_id": 105}
        self.plan(plan(change(VM, ["create"], None, guest), change(LXC, ["update"], guest, guest),
                       change(VM, ["delete", "create"], guest, guest), change(LXC, ["delete"], guest)))
        self.assertEqual(self.passed("plan"), {
            "changes": "yes", "plan_sha256": hashlib.sha256(b"saved plan").hexdigest(), "serial": "7",
            "add": "2", "change": "1", "destroy": "2"})

    def test_plan_error_is_never_no_change(self):
        for code in [1, 3, 130]:
            with self.subTest(code=code):
                self.codes(plan=code)
                self.refused("plan", says=f"exit code {code}")

    def test_an_old_plan_file_is_never_reused(self):
        (self.tf / "tfplan").write_text("old plan")
        self.codes(plan=1)
        self.refused("plan")
        self.assertFalse((self.tf / "tfplan").exists())

    def test_state_is_checked_again_and_inputs_are_required(self):
        self.state(state(lineage="99999999-2222-3333-4444-555555555555"))
        self.refused("plan", says="lineage")
        self.refused("plan", drop=["TF_VARS"], says="TF_VARS")
        self.assertNotIn("plan", self.commands())

    def test_plan_content_never_reaches_the_log(self):
        self.codes(plan=2)
        self.plan('{"resource_changes": "secret-in-plan"')
        self.assertNotIn("secret-in-plan", self.refused("plan", says="not a valid JSON").stderr)
        self.plan(plan(change(VM, ["create"], None, {"vm_id": 107, "password": "secret-in-plan"})))
        self.assertNotIn("secret-in-plan", self.refused("plan").stderr)


class HostCheckTests(HelperCase):
    def setUp(self):
        super().setUp()
        self.codes(plan=2)

    def assertPlanRefused(self, entry, says):
        # In process, for speed; test_refusal_stops_the_plan_step covers the command.
        with self.assertRaises(helper.Refused) as caught:
            helper.check_plan(plan(change("terraform_data", ["create"], None, {}), entry))
        for text in [entry["address"], says, "AD-1"]:
            self.assertIn(text, str(caught.exception))

    def test_refusal_stops_the_plan_step(self):
        self.plan(plan(change(LXC, ["update"], {"vm_id": 107}, {"vm_id": 107}),
                       change(HOST, ["create"], None, host("jenkins-agent"))))
        self.refused("plan", says=[f"{LXC}.probe", f"{HOST}.probe", "AD-1"])

    def test_every_action_on_a_ci_guest_is_refused(self):
        for vmid in [107, 110]:
            own, other = {"vm_id": vmid}, {"vm_id": 105}
            for label, entry in {
                "create": change(LXC, ["create"], None, own),
                "update": change(LXC, ["update"], own, own),
                "replace": change(LXC, ["delete", "create"], own, own),
                "replace, create first": change(LXC, ["create", "delete"], own, own),
                "delete": change(LXC, ["delete"], own),
                "forget": change(LXC, ["forget"], own),
                "rename or module move": change(LXC, ["no-op"], own, own, previous="module.jenkins.x.lxc"),
                "import": change(LXC, ["no-op"], own, own, importing={"id": f"pve0/{vmid}"}),
                "import by ID alone": change(VM, ["no-op"], other, other, importing={"id": f"pve0/{vmid}"}),
                "VMID changed away": change(LXC, ["delete", "create"], own, other),
                "VMID changed to it": change(VM, ["delete", "create"], other, own),
                "VMID as text": change(VM, ["create"], None, {"vm_id": str(vmid)}),
            }.items():
                with self.subTest(vmid=vmid, case=label):
                    self.assertPlanRefused(entry, "touches VMID 107/110")

    def test_inventory_hosts_match_by_name_or_address(self):
        for own in [host("jenkins"), host("jenkins-agent"), host("jenkins", "192.168.1.5"), host("other", "192.168.1.107"),
                    host("other", "192.168.1.110"), host("192.168.1.107"), host("Jenkins")]:
            for entry in [change(HOST, ["create"], None, own), change(HOST, ["update"], own, host("other", "192.168.1.5")),
                          change(HOST, ["delete"], own), change(HOST, ["no-op"], own, own, previous="ansible_host.old")]:
                with self.subTest(own=own, actions=entry["change"]["actions"]):
                    self.assertPlanRefused(entry, "touches VMID 107/110")
        imported = change(HOST, ["no-op"], host("n8n"), host("n8n"), importing={"id": "jenkins"})
        self.assertPlanRefused(imported, "touches VMID 107/110")

    def test_acl_on_a_ci_guest_is_refused(self):
        for path in ["/vms/107", "/vms/110", "/vms/107/", "vms/0107"]:
            with self.subTest(path=path):
                self.assertPlanRefused(change(ACL, ["create"], None, {"path": path}), "touches VMID 107/110")
        node = {"path": "/nodes/pve2"}
        imported = change(ACL, ["no-op"], node, node, importing={"id": "/vms/107?ha@pve?Role"})
        self.assertPlanRefused(imported, "touches VMID 107/110")

    def test_what_cannot_be_judged_is_refused(self):
        guest, role = {"vm_id": 105}, {"path": "/nodes/pve2"}
        for label, entry in {
            "unknown VMID": change(VM, ["create"], None, {}, unknown={"vm_id": True}),
            "null VMID": change(VM, ["create"], None, {"vm_id": None}),
            "null VMID before": change(VM, ["update"], {"vm_id": None}, guest),
            "boolean VMID": change(VM, ["create"], None, {"vm_id": True}),
            "no values": change(VM, ["update"]),
            "missing before": change(VM, ["update"], None, guest),
            "unknown import ID": change(VM, ["no-op"], guest, guest, importing={"unknown": True}),
            "import by identity": change(VM, ["no-op"], guest, guest, importing={"identity": {"x": 1}}),
            "odd import ID": change(VM, ["no-op"], guest, guest, importing={"id": "pve0"}),
            "unknown ACL path": change(ACL, ["create"], None, {}, unknown={"path": True}),
            "odd ACL path": change(ACL, ["update"], role, {"path": "/vms/x"}),
            "unknown host name": change(HOST, ["create"], None, {"variables": {}}, unknown={"name": True}),
            "unknown address": change(HOST, ["create"], None, host("x"), unknown={"variables": {"ansible_host": True}}),
            "unknown variables": change(HOST, ["create"], None, {"name": "x"}, unknown={"variables": True}),
            "unknown action": change(VM, ["replace"], guest, guest),
            "unknown mode": change(VM, ["create"], None, guest, mode="ephemeral"),
        }.items():
            with self.subTest(case=label):
                self.assertPlanRefused(entry, "cannot be judged")
        self.assertPlanRefused(change("vsphere_virtual_machine", ["create"], None, guest), "type is not known")

    def test_plans_with_unjudgeable_parts_are_refused(self):
        for extra in [{"deferred_changes": [{"reason": "x"}]}, {"complete": False}, {"applyable": False}, {"errored": True},
                      {"action_invocations": [{"address": "action.x"}]}, {"format_version": "2.0"}, {"resource_changes": {}},
                      {"resource_changes": ["x"]}]:
            with self.subTest(extra=extra):
                self.plan({**plan(), **extra})
                self.refused("plan")
        without = plan()
        del without["complete"]
        self.plan(without)
        self.refused("plan")

    def test_other_changes_pass(self):
        guest = {"vm_id": 105}
        own = {"vm_id": 107}
        self.plan(plan(
            change(VM, ["create"], None, guest, unknown={"id": True, "ipv4_addresses": True}),
            change(VM, ["no-op"], guest, guest, importing={"id": "pve2/249"}, previous="x.y"),
            change(HOST, ["create"], None, host("n8n", "192.168.1.106"), unknown={"id": True}),
            change(ACL, ["create"], None, {"path": "/vms/249"}), change(ACL, ["create"], None, {"path": "/nodes/pve2"}),
            change("proxmox_virtual_environment_role", ["create"], None, {}, importing={"id": "Role"}),
            change("proxmox_virtual_environment_vms", ["read"], None, {}, mode="data"),
            # An untouched CI host is in every plan.
            change(LXC, ["no-op"], own, own), change(HOST, ["no-op"], host("jenkins"), host("jenkins"))))
        self.assertEqual(self.passed("plan")["add"], "5")

    def test_every_resource_type_of_the_root_is_known(self):
        used, seen, pending = set(), set(), [REPO / "terraform/proxmox"]
        while pending:
            directory = pending.pop()
            if directory in seen:
                continue
            seen.add(directory)
            files = list(directory.glob("*.tf"))
            self.assertTrue(files, directory)
            for path in files:
                text = path.read_text()
                used |= set(re.findall(r'^\s*resource\s+"([^"]+)"', text, re.MULTILINE))
                pending += [(directory / source).resolve() for source in re.findall(r'^\s*source\s*=\s*"(\.[^"]*)"', text, re.MULTILINE)]
        self.assertGreater(len(seen), 1)
        self.assertIn(LXC, used)
        self.assertEqual(used - helper.KNOWN_TYPES, set())


class ApplyTests(HelperCase):
    def setUp(self):
        super().setUp()
        (self.tf / "tfplan").write_text("saved plan")
        self.digest = hashlib.sha256(b"saved plan").hexdigest()

    def test_applies_the_saved_plan(self):
        self.assertEqual(self.passed("apply", self.digest), {})
        self.assertEqual([call["args"] for call in self.calls()], [["apply", "-input=false", "-lock-timeout=5m", "tfplan"]])

    def test_changed_or_missing_plan_is_not_applied(self):
        (self.tf / "tfplan").write_text("other plan")
        self.refused("apply", self.digest, says="was approved")
        (self.tf / "tfplan").unlink()
        self.refused("apply", self.digest, says="unreadable")
        self.refused("apply", "", says="digest")
        self.assertEqual(self.run_helper("apply").returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_failed_or_stale_apply_fails(self):
        self.codes(apply=1)
        self.refused("apply", self.digest, says="exit code 1")


class InventoryTests(HelperCase):
    def test_writes_a_private_snapshot_outside_the_workspace(self):
        self.assertEqual(self.passed("inventory"), {"serial": "7", "hosts": "2"})
        (call,) = self.calls()
        self.assertEqual(call["args"], ["state", "pull"])
        self.assertEqual(call["env"]["PGUSER"], "tf_reader")
        directory = self.run_root / "inventory"
        snapshot, source = directory / "terraform.tfstate", directory / "terraform.yml"
        self.assertEqual(json.loads(snapshot.read_text()), state())
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        for path in [snapshot, source]:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(source.read_text().splitlines(), [
            "plugin: cloud.terraform.terraform_provider", f'project_path: "{self.tf}"', f'state_file: "{snapshot}"'])
        self.assertEqual(list(self.tf.glob("*.tfstate")), [])

    def test_bad_snapshot_is_refused(self):
        guest = {"mode": "managed", "type": VM, "name": "x", "instances": []}
        for value, reason in [
            ("", "is empty"), (state(serial=0, lineage="", resources=[]), "is empty"), ("{", "not a valid JSON"),
            (state(resources=[guest]), "no inventory host"), (state(resources=[host_resource()]), "no inventory host"),
            (state(resources=[{"type": HOST}]), "unexpected structure"), (state(lineage=LINEAGE.replace("1", "9")), "lineage"),
        ]:
            with self.subTest(value=value):
                self.state(value)
                self.refused("inventory", says=reason)
                self.assertFalse((self.run_root / "inventory").exists())

    def test_run_root_must_exist_outside_the_workspace(self):
        self.refused("inventory", drop=["RUN_ROOT"], says="RUN_ROOT")
        self.refused("inventory", RUN_ROOT=str(self.tf), says="outside the workspace")


class RescueTests(HelperCase):
    def setUp(self):
        super().setUp()
        self.source = self.tf / "errored.tfstate"

    def test_nothing_to_rescue(self):
        self.assertEqual(self.passed("rescue"), {"errored": "none"})
        self.assertFalse(self.errored.exists())

    def test_errored_state_is_moved_privately_with_instructions(self):
        (self.tf / "tfplan").write_text("saved plan")
        self.codes(apply=1, errored=True)
        self.refused("apply", hashlib.sha256(b"saved plan").hexdigest())
        result = self.run_helper("rescue")
        self.assertEqual((result.returncode, result.stdout), (0, "errored=saved\n"))
        saved = self.errored / "errored-42.tfstate"
        self.assertEqual(saved.read_text(), "partial state")
        self.assertFalse(self.source.exists())
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.errored.stat().st_mode), 0o700)
        for text in [str(saved), "state push", "marker"]:
            self.assertIn(text, result.stderr)
        self.assertNotIn("partial state", result.stderr)

    def test_running_terraform_blocks_the_rescue(self):
        self.source.write_text("partial state")
        for name in ["terraform", "terraform-provi"]:
            with self.subTest(name=name):
                self.process(77, name)
                self.refused("rescue", says="PID 77")
                self.assertEqual(self.source.read_text(), "partial state")
        self.process(77, "terraform", status="Z")
        self.assertEqual(self.passed("rescue"), {"errored": "saved"})

    def test_unreadable_process_list_blocks_the_rescue(self):
        shutil.rmtree(self.proc)
        self.refused("rescue", says="process list")

    def test_an_earlier_file_is_never_replaced(self):
        self.source.write_text("partial state")
        self.errored.mkdir()
        (self.errored / "errored-42.tfstate").write_text("earlier")
        self.refused("rescue")
        self.assertEqual((self.errored / "errored-42.tfstate").read_text(), "earlier")
        self.assertEqual(self.source.read_text(), "partial state")

    def test_missing_build_number_or_symlink_leaves_the_file(self):
        self.source.write_text("partial state")
        self.refused("rescue", drop=["BUILD_NUMBER"], says="BUILD_NUMBER")
        self.assertTrue(self.source.exists())
        self.source.unlink()
        self.source.symlink_to(self.base / "elsewhere")
        self.refused("rescue", says="not a regular file")


class UsageTests(HelperCase):
    def test_unknown_or_missing_subcommand_fails(self):
        for arguments in [(), ("destroy",), ("plan", "extra")]:
            self.assertEqual(self.run_helper(*arguments).returncode, 2)

    def test_missing_terraform_fails(self):
        (self.fake / "terraform").unlink()
        self.refused("state-check", says="FileNotFoundError")


if __name__ == "__main__":
    unittest.main()
