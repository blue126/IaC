#!/usr/bin/env python3
"""Terraform checks and steps of Jenkinsfile-peer for terraform/proxmox on pg.

Subcommands (run from anywhere; paths derive from this file):
  registry            refuse unless ci/tfstate-writers.yml and the backend
                      declaration name CT110 as the pg writer; needs no credential
  state-check         init, then refuse an empty, unreadable or foreign state
  plan                save terraform/proxmox/tfplan and refuse one that touches
                      the CI hosts; prints changes, plan_sha256, serial, add,
                      change, destroy
  apply <sha256>      apply the saved plan only if its digest still matches
  inventory           write a state snapshot and an inventory source under
                      $RUN_ROOT/inventory; prints serial, hosts
  rescue              move errored.tfstate out of the workspace; prints
                      errored=none|saved

Exit 0 means the step passed, anything else stops the build. Results are
key=value lines on stdout; Terraform output and reasons go to stderr. State and
plan JSON stay in memory (except the inventory snapshot) and are never printed.

Environment: PGPASSWORD (state-check, plan, apply: writer; inventory: reader),
TF_VARS (plan), RUN_ROOT (inventory), BUILD_NUMBER (rescue).
"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
PROC = Path("/proc")
ERRORED_DIR = Path("/var/lib/jenkins-agent/iac-deploy/errored-state")

ROOT_NAME = "terraform/proxmox"
PG_HOST = "tfstate.willfan.me"
READER_ROLE = "tf_reader"
EXPECTED_REGISTRY = {
    "phase": "pg",
    "writer": "jenkins-agent",
    "database": "tfstate_proxmox",
    "writer_role": "tf_proxmox_writer",
}
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")

# AD-1 control-plane hosts: the CI system never changes its own guests.
PROTECTED_VMIDS = {107, 110}
PROTECTED_HOSTS = {"jenkins", "jenkins-agent", "192.168.1.107", "192.168.1.110"}
GUEST_TYPES = {"proxmox_virtual_environment_vm", "proxmox_virtual_environment_container"}
ACL_TYPE = "proxmox_virtual_environment_acl"
HOST_TYPE = "ansible_host"
# Types that cannot name a guest. Any type not listed here or above is refused.
NEUTRAL_TYPES = {
    "terraform_data",
    "proxmox_virtual_environment_file",
    "proxmox_virtual_environment_download_file",
    "proxmox_virtual_environment_role",
}
KNOWN_TYPES = GUEST_TYPES | {ACL_TYPE, HOST_TYPE} | NEUTRAL_TYPES
KNOWN_ACTIONS = {
    ("no-op",), ("create",), ("update",), ("delete",), ("forget",),
    ("delete", "create"), ("create", "delete"), ("create", "forget"),
}


class Refused(Exception):
    """A check failed; the message is safe to log."""


def log(message):
    print(message, file=sys.stderr, flush=True)


def terraform_dir():
    return ROOT / ROOT_NAME


# --- registry -------------------------------------------------------------

def registry_fields():
    """Fields of terraform/proxmox in the flat writer table (stdlib only)."""
    try:
        text = (ROOT / "ci/tfstate-writers.yml").read_text()
    except (OSError, UnicodeDecodeError) as error:
        raise Refused(f"ci/tfstate-writers.yml is unreadable ({type(error).__name__}).")
    blocks = re.findall(rf"^  {re.escape(ROOT_NAME)}:\n((?:    .*(?:\n|\Z))+)", text, re.MULTILINE)
    if len(blocks) != 1:
        raise Refused(f"ci/tfstate-writers.yml must have exactly one {ROOT_NAME} entry, found {len(blocks)}.")
    pairs = re.findall(r"^    (\w+): (.*)$", blocks[0], re.MULTILINE)
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise Refused(f"ci/tfstate-writers.yml repeats a field of {ROOT_NAME}.")
    return fields


def backend_problems():
    """The root must declare exactly one backend, an empty "pg" block."""
    found = []
    directory = terraform_dir()
    try:
        names = sorted(entry.name for entry in directory.iterdir())
        sources = [(directory / name).read_text() for name in names if name.endswith(".tf")]
    except (OSError, UnicodeDecodeError) as error:
        return [f"{ROOT_NAME} is unreadable ({type(error).__name__})"]
    for name in names:
        if name.endswith(".tf.json"):
            found.append(f"backend: {ROOT_NAME}/{name} cannot be checked for a backend declaration")
        # *.tfstate, *.tfstate.backup, terraform.tfstate.d, errored.tfstate
        if ".tfstate" in name:
            found.append(f"local state: {ROOT_NAME}/{name} exists, but the state is in pg")
    # Drop comments, keep strings (a string may contain // or #).
    token = re.compile(r'"(?:\\.|[^"\\\n])*"|#[^\n]*|//[^\n]*|/\*.*?\*/', re.DOTALL)
    code = "\n".join(token.sub(lambda m: m.group(0) if m.group(0)[0] == '"' else " ", source) for source in sources)
    backends = re.findall(r'\bbackend\s+"?([\w-]+)"?\s*\{([^}]*)\}', code)
    if re.search(r"\bcloud\s*\{", code):
        found.append("backend: a cloud block is declared, expected backend \"pg\"")
    if len(backends) != 1:
        found.append(f"backend: expected exactly one declaration, found {len(backends)}")
    elif backends[0][0] != "pg":
        found.append(f"backend: declared {backends[0][0]!r}, expected 'pg'")
    elif backends[0][1].strip():
        found.append("backend: the pg block must be empty; the connection comes from this helper")
    return found


def check_registry():
    """Return the registry fields, or refuse and name every failing item."""
    fields = registry_fields()
    found = [f"{name}: {fields.get(name)!r}, expected {expected!r}"
             for name, expected in EXPECTED_REGISTRY.items() if fields.get(name) != expected]
    if not UUID.fullmatch(fields.get("lineage", "")):
        found.append(f"lineage: {fields.get('lineage')!r} is not a UUID")
    found += backend_problems()
    if found:
        raise Refused("Writer registry or backend refuses this pipeline (ci/tfstate-writers.yml, AD-4):\n  "
                      + "\n  ".join(found))
    return fields


# --- Terraform calls ------------------------------------------------------

def terraform_env(role=None, database=None):
    """Environment for Terraform. Only PGPASSWORD carries the pg password."""
    dropped = ("PG", "TF_CLI_ARGS", "TF_LOG")
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(dropped) and key not in {"TF_WORKSPACE", "TF_DATA_DIR"}}
    if role:
        password = os.environ.get("PGPASSWORD", "")
        if not password:
            raise Refused("PGPASSWORD is not bound.")
        cert = ROOT / "ansible/roles/tfstate-pg/files/server.crt"
        env.update(
            PG_CONN_STR=f"postgres://{PG_HOST}/{database}?sslmode=verify-full&sslrootcert={cert}",
            PG_SKIP_SCHEMA_CREATION="true",
            PG_SKIP_TABLE_CREATION="true",
            PG_SKIP_INDEX_CREATION="true",
            PGUSER=role,
            PGPASSWORD=password,
        )
    return env


def run_terraform(arguments, env):
    """Run Terraform with its output on stderr; return the exit code."""
    sys.stderr.flush()
    return subprocess.run(["terraform", *arguments], cwd=terraform_dir(), env=env,
                          stdin=subprocess.DEVNULL, stdout=sys.stderr.fileno()).returncode


def capture_terraform(arguments, env):
    """Run Terraform and return its stdout, which must never be logged."""
    result = subprocess.run(["terraform", *arguments], cwd=terraform_dir(), env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    if result.returncode != 0:
        raise Refused(f"terraform {' '.join(arguments[:2])} failed with exit code {result.returncode}.")
    return result.stdout


def parse_json(raw, what):
    # The exception text could quote content, so it is not chained or printed.
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise Refused(f"{what} is not a valid JSON object.")
    return value


def pull_state(env, lineage, what="State in pg"):
    """Return (raw, parsed) of the current state after the identity checks."""
    raw = capture_terraform(["state", "pull"], env)
    # An empty database makes `state pull` succeed with serial 0 and no lineage.
    if not raw.strip():
        raise Refused(f"{what} is empty.")
    state = parse_json(raw, what)
    found, serial, resources = state.get("lineage"), state.get("serial"), state.get("resources")
    if not found and not serial:
        raise Refused(f"{what} is empty (serial 0, no lineage).")
    if found != lineage:
        raise Refused(f"{what} has lineage {found!r}, but ci/tfstate-writers.yml records {lineage!r}.")
    if type(serial) is not int or serial < 0:
        raise Refused(f"{what} has no valid serial.")
    if not isinstance(resources, list) or not resources:
        raise Refused(f"{what} is empty (no resources).")
    return raw, state


def writer_env(fields):
    return terraform_env(fields["writer_role"], fields["database"])


# --- plan check -----------------------------------------------------------

def as_vmid(value):
    """VMID as int, or None if the value does not identify a guest."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    return None


def acl_verdict(path):
    """'protected', 'unknown' or None for an ACL path."""
    if not isinstance(path, str) or not path:
        return "unknown"
    parts = [part for part in path.split("/") if part]
    if len(parts) < 2 or parts[0] != "vms":
        return None
    vmid = as_vmid(parts[1])
    if vmid is None:
        return "unknown"
    return "protected" if vmid in PROTECTED_VMIDS else None


def host_verdict(*identifiers):
    for identifier in identifiers:
        if not isinstance(identifier, str) or not identifier.strip():
            return "unknown"
    return "protected" if any(i.strip().lower() in PROTECTED_HOSTS for i in identifiers) else None


def is_unknown(unknown, *path):
    """True if after_unknown marks the attribute at path, or a parent of it."""
    for key in path:
        if unknown is True:
            return True
        if not isinstance(unknown, dict):
            return False
        unknown = unknown.get(key)
    return unknown is True


def values_verdict(kind, values, unknown):
    """Judge one side (before or after) of a change by its identifying fields."""
    if not isinstance(values, dict):
        return "unknown"
    if kind in GUEST_TYPES:
        vmid = None if is_unknown(unknown, "vm_id") else as_vmid(values.get("vm_id"))
        if vmid is None:
            return "unknown"
        return "protected" if vmid in PROTECTED_VMIDS else None
    if kind == ACL_TYPE:
        return "unknown" if is_unknown(unknown, "path") else acl_verdict(values.get("path"))
    # ansible_host: without an ansible_host variable Ansible connects to the name.
    if is_unknown(unknown, "name") or is_unknown(unknown, "variables", "ansible_host"):
        return "unknown"
    variables = values.get("variables")
    if variables is None:
        variables = {}
    if not isinstance(variables, dict):
        return "unknown"
    identifiers = [values.get("name")]
    if variables.get("ansible_host") is not None:
        identifiers.append(variables["ansible_host"])
    return host_verdict(*identifiers)


def import_verdict(kind, importing):
    """Judge an import by its ID; an ID known only after apply is unknown."""
    identifier = importing.get("id") if isinstance(importing, dict) else None
    if not isinstance(identifier, str) or not identifier or importing.get("unknown"):
        return "unknown"
    if kind in GUEST_TYPES:  # <node>/<vmid>
        vmid = as_vmid(identifier.rsplit("/", 1)[-1])
        if vmid is None:
            return "unknown"
        return "protected" if vmid in PROTECTED_VMIDS else None
    if kind == ACL_TYPE:  # <path>?<user, token or group>?<role>
        return acl_verdict(identifier.split("?", 1)[0])
    return host_verdict(identifier)


def change_verdicts(entry):
    """Verdicts for one resource_changes entry; empty if it changes nothing."""
    change = entry.get("change")
    if not isinstance(change, dict) or not isinstance(change.get("actions"), list):
        return {"unknown"}
    actions = tuple(change["actions"])
    if entry.get("mode") == "data":
        return set() if actions in {("read",), ("no-op",)} else {"unknown"}
    if entry.get("mode") != "managed" or actions not in KNOWN_ACTIONS:
        return {"unknown"}
    importing = change.get("importing")
    if actions == ("no-op",) and importing is None and entry.get("previous_address") is None:
        return set()
    kind = entry.get("type")
    if kind in NEUTRAL_TYPES:
        return set()
    if kind not in KNOWN_TYPES:
        return {"type"}
    before, after = change.get("before"), change.get("after")
    verdicts = set()
    # Only a creation has no "before", only a removal has no "after".
    if before is not None or not actions == ("create",):
        verdicts.add(values_verdict(kind, before, None))
    if after is not None or not actions in {("delete",), ("forget",)}:
        verdicts.add(values_verdict(kind, after, change.get("after_unknown")))
    if importing is not None:
        verdicts.add(import_verdict(kind, importing))
    return verdicts - {None}


def check_plan(plan):
    """Refuse a plan that touches the CI hosts or cannot be judged; return counts."""
    if not str(plan.get("format_version", "")).startswith("1."):
        raise Refused("The plan JSON has an unknown format version.")
    if plan.get("errored") or plan.get("complete") is not True or plan.get("applyable") is not True:
        raise Refused("The plan is errored, incomplete or not applyable.")
    for key in ("deferred_changes", "action_invocations", "deferred_action_invocations"):
        if plan.get(key):
            raise Refused(f"The plan contains {key}, which this check cannot judge.")
    entries = plan.get("resource_changes", [])
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise Refused("The plan JSON has no valid resource_changes list.")
    reasons = {
        "protected": "touches VMID 107/110 or their inventory hosts",
        "unknown": "cannot be judged: its VMID, path, host or import ID is missing or unknown "
                   "(set an explicit value, for example vmid)",
        "type": "resource type is not known to scripts/jenkins/peer-terraform.py",
    }
    found = []
    counts = {"add": 0, "change": 0, "destroy": 0}
    for entry in entries:
        for verdict in sorted(change_verdicts(entry)):
            address, previous = entry.get("address"), entry.get("previous_address")
            moved = f" (moved from {previous})" if previous else ""
            found.append(f"{address}{moved}: {reasons[verdict]}")
        if entry.get("mode") == "managed":
            actions = (entry.get("change") or {}).get("actions") or []
            counts["add"] += "create" in actions
            counts["change"] += "update" in actions
            counts["destroy"] += "delete" in actions
    if found:
        raise Refused("The plan is refused before approval:\n  " + "\n  ".join(found)
                      + "\nChanges to CT107 or CT110 are AD-1 control-plane operations: run them from the Mac.")
    return counts


def digest(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as error:
        raise Refused(f"The saved plan is unreadable ({type(error).__name__}).")


# --- subcommands ----------------------------------------------------------

def command_registry():
    check_registry()
    log(f"{ROOT_NAME}: pg, writer jenkins-agent; registry and backend agree.")


def command_state_check():
    fields = check_registry()
    env = writer_env(fields)
    if run_terraform(["init", "-input=false", "-lockfile=readonly"], env) != 0:
        raise Refused("terraform init failed.")
    _, state = pull_state(env, fields["lineage"])
    log(f"State identity confirmed: lineage {fields['lineage']}, serial {state['serial']}.")


def command_plan():
    fields = check_registry()
    env = writer_env(fields)
    var_file = os.environ.get("TF_VARS", "")
    if not var_file:
        raise Refused("TF_VARS is not bound.")
    _, state = pull_state(env, fields["lineage"])
    saved = terraform_dir() / "tfplan"
    saved.unlink(missing_ok=True)
    code = run_terraform(["plan", "-input=false", "-lock-timeout=5m", "-detailed-exitcode",
                          f"-var-file={var_file}", "-out=tfplan"], env)
    if code not in (0, 2):
        raise Refused(f"terraform plan failed with exit code {code}.")
    plan_digest = digest(saved)
    counts = {"add": 0, "change": 0, "destroy": 0}
    if code == 2:
        counts = check_plan(parse_json(capture_terraform(["show", "-json", "tfplan"], env), "The plan"))
    results = {"changes": "yes" if code == 2 else "no", "plan_sha256": plan_digest,
               "serial": state["serial"], **counts}
    for key, value in results.items():
        print(f"{key}={value}")


def command_apply(expected):
    fields = check_registry()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise Refused("apply needs the SHA-256 digest of the approved plan.")
    actual = digest(terraform_dir() / "tfplan")
    if actual != expected:
        raise Refused(f"The saved plan has digest {actual}, but {expected} was approved.")
    code = run_terraform(["apply", "-input=false", "-lock-timeout=5m", "tfplan"], writer_env(fields))
    if code != 0:
        raise Refused(f"terraform apply failed with exit code {code}. Whatever it completed is in the state; "
                      "the next build plans again from pg.")


def command_inventory():
    fields = check_registry()
    run_root = os.environ.get("RUN_ROOT", "")
    if not run_root or not Path(run_root).is_dir():
        raise Refused("RUN_ROOT is not an existing directory.")
    target = Path(run_root).resolve() / "inventory"
    if target.is_relative_to(ROOT):
        raise Refused("RUN_ROOT must lie outside the workspace.")
    raw, state = pull_state(terraform_env(READER_ROLE, fields["database"]), fields["lineage"], "The snapshot")
    try:
        hosts = {instance["attributes"]["name"]
                 for resource in state["resources"]
                 if resource["mode"] == "managed" and resource["type"] == HOST_TYPE
                 for instance in resource["instances"]}
    except (KeyError, TypeError):
        raise Refused("The snapshot has an unexpected structure.") from None
    if not hosts:
        raise Refused("The snapshot contains no inventory host.")
    target.mkdir(mode=0o700)
    snapshot = target / "terraform.tfstate"
    snapshot.write_bytes(raw)
    # JSON strings are valid YAML scalars.
    (target / "terraform.yml").write_text(
        "plugin: cloud.terraform.terraform_provider\n"
        f"project_path: {json.dumps(str(terraform_dir()))}\n"
        f"state_file: {json.dumps(str(snapshot))}\n")
    print(f"serial={state['serial']}")
    print(f"hosts={len(hosts)}")


def running_terraform():
    """PIDs of this UID's live Terraform (or provider) processes."""
    try:
        entries = [entry for entry in PROC.iterdir() if entry.name.isdigit()]
    except OSError:
        entries = []
    if not entries:
        raise Refused("The process list is unreadable; cannot prove that Terraform stopped.")
    found = []
    for entry in entries:
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            # "<pid> (<comm>) <state> ..."; comm may itself contain parentheses.
            head, _, tail = (entry / "stat").read_text(errors="replace").rpartition(")")
        except (FileNotFoundError, ProcessLookupError):
            continue  # The process ended meanwhile.
        except OSError:
            raise Refused(f"Process {entry.name} is unreadable; cannot prove that Terraform stopped.") from None
        if head.partition("(")[2].startswith("terraform") and tail.split()[:1] not in (["Z"], ["X"]):
            found.append(entry.name)
    return found


def command_rescue():
    running = running_terraform()
    if running:
        raise Refused(f"Terraform is still running (PID {', '.join(running)}); nothing may be cleaned up. "
                      "Wait for it to end, then review the workspace, the state and the marker by hand.")
    source = terraform_dir() / "errored.tfstate"
    try:
        mode = source.lstat().st_mode
    except FileNotFoundError:
        print("errored=none")
        return
    if not stat.S_ISREG(mode):
        raise Refused(f"{source} is not a regular file.")
    build = os.environ.get("BUILD_NUMBER", "")
    if not re.fullmatch(r"[0-9]+", build):
        raise Refused(f"BUILD_NUMBER is not set; {source} stays in place.")
    ERRORED_DIR.mkdir(mode=0o700, exist_ok=True)
    ERRORED_DIR.chmod(0o700)
    saved = ERRORED_DIR / f"errored-{build}.tfstate"
    content = source.read_bytes()
    # O_EXCL: never replace the file of an earlier build.
    with os.fdopen(os.open(saved, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())
    if saved.read_bytes() != content:
        raise Refused(f"The copy {saved} differs; {source} stays in place.")
    source.unlink()
    log(f"Terraform could not write the state back to pg. The only complete state is now\n  {saved}\n"
        "The in-progress marker stays and later builds are refused. To recover:\n"
        "  1. Restore pg, and check that no Terraform still runs or holds the lock.\n"
        "  2. As iac-deploy, compare lineage and serial with the state in pg; the saved serial must be newer.\n"
        "  3. `terraform state push` the saved file (never -force), then run state-check again: its serial must\n"
        "     be the saved one plus one, because the push adds one.\n"
        "  4. Delete the saved file, clean the workspace, then delete the marker.\n"
        "  5. Look for unexpected creates or deletes in the next build's plan before approving it.\n"
        "See docs/architecture/cicd-architecture.md.")
    print("errored=saved")


COMMANDS = {
    "registry": (command_registry, 0),
    "state-check": (command_state_check, 0),
    "plan": (command_plan, 0),
    "apply": (command_apply, 1),
    "inventory": (command_inventory, 0),
    "rescue": (command_rescue, 0),
}


def main(arguments):
    command, count = COMMANDS.get(arguments[0] if arguments else "", (None, 0))
    if command is None or len(arguments) != count + 1:
        log("Usage: peer-terraform.py registry|state-check|plan|apply <sha256>|inventory|rescue")
        return 2
    os.umask(0o077)
    try:
        command(*arguments[1:])
    except Refused as reason:
        log(f"REFUSED: {reason}")
        return 1
    except OSError as error:
        # For example a missing terraform binary or an unwritable directory.
        log(f"REFUSED: {type(error).__name__}: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
