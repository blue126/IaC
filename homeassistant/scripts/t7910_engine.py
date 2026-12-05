#!/usr/bin/env python3
"""T7910 backup / power state machine engine (WILL-62).

Durable state lives in Home Assistant input_* helpers. The tick automation
passes the current state as command-line arguments (templated from the helper
states) and applies this script's JSON output back to the helpers, so no HA
API credentials are needed anywhere.

Input  (argv): phase run_id upid pbs_upid gw_run_id pbs_stage request keep_on
               switch marker deadline failure
               upid holds a JSON array of vzdump UPIDs, one per backup node;
               a bare legacy UPID string is accepted. failure is optional so a
               caller without it can never crash the failed phase.
Output (stdout): one JSON line
               {"set": {...helper key: value...}, "deadline": "...", "notify": {...}}
               where helper keys are phase/run_id/upid/pbs_upid/gw_run_id/
               failure/status/request/pbs_stage/marker.

The script holds no state between invocations; each run performs at most one
idempotent step. External effects (socket, PVE/PBS APIs, gateway backup) are
gated by the current phase. Any failure, timeout, or unclear state keeps power
on and notifies; power is never cut on guesses.
"""

import json
import os
import socket
import ssl
import subprocess
import sys
import traceback
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

CONFIG_DIR = "/config"
LOG_PATH = os.path.join(CONFIG_DIR, "t7910-power", "engine.log")
GW_HELPER = os.path.join(CONFIG_DIR, "scripts", "ha-gateway-backup.sh")
SECRETS_PATH = os.path.join(CONFIG_DIR, "secrets.yaml")

PVE0_API = "https://192.168.1.50:8006/api2/json"
PVE1_API = "https://192.168.1.51:8006/api2/json"
PVE2_API = "https://192.168.1.52:8006/api2/json"
PBS_API = "https://192.168.1.249:8007/api2/json"
T7910_HOST = "192.168.1.52"
# Must equal vm_id in terraform/proxmox/pbs.tf (pinned by
# tests/ci/t7910-engine-contract-test.py); a renumber needs a redeploy.
PBS_VMID = 249

# One backup job per node, triggered by the engine (WILL-84). The jobs are
# cluster-level definitions kept enabled=0 so only the engine fires them.
# pve1 was emptied and powered off on 2026-10-27 (docs/guides/
# proxmox-pve1-shutdown.md), so its job 6f7979da-4bfc-4bb3-8265-77c7d1d6a177 is
# not listed: requiring an offline node would fail every cycle during starting.
# Add it back here if pve1 returns to service with guests.
PVE_JOBS = (
    {"id": "69f0f583-9878-40b2-bd3a-ee6253ef0842", "api": PVE0_API, "node": "pve0"},
)
PVE_API_BY_NODE = {"pve0": PVE0_API, "pve1": PVE1_API}
PBS_DATASTORE = "backup"
PBS_PRUNE_JOB = "default-backup-ebe2edd4-0877-4e1"
PBS_VERIFY_JOB = "verify-all"

# Waiting parameters from WILL-61 measurements (boot ready ~230s, host network
# gone ~17s after shutdown command, observed 130s with no reconnect).
DEADLINE_STARTING = 600           # boot + PBS ready cap: 10 min
DEADLINE_BACKUP = 6 * 3600        # PVE vzdump (pve0 + pve1) + gateway batch cap
DEADLINE_DRAIN = 3600             # prune + GC cap
DEADLINE_DRAIN_VERIFY = 3 * 3600  # monthly verify cap; measured 3837-5983 s in 2026-10
DEADLINE_GUESTS = 600             # graceful guest shutdown cap
DEADLINE_HOST = 900               # host shutdown cap before refusing to cut power
POWER_OFF_DELAY = 300             # 2 min all-down confirm + 3 min fixed wait
SOCKET_UNREADABLE_CAP = 1800      # socket unavailable/unknown at power off: wait, then fail
PBS_VM_START_GRACE = 120          # let onboot start the PBS VM before the engine does
OFF_PHASES = ("off", "starting", "ready", "backup_running", "pbs_draining")
SET_KEYS = ("phase", "run_id", "upid", "pbs_upid", "gw_run_id", "failure",
            "status", "request", "pbs_stage", "marker")

TOKENS = {}
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


class Out:
    """Collects helper writes for the automation to apply."""

    def __init__(self):
        self.set = {}

    def text(self, key, value):
        self.set[key] = str(value)[:250]

    def status(self, text):
        self.set["status"] = str(text)[:250]
        log("status: %s" % text)

    def phase(self, phase):
        self.set["phase"] = phase

    def marker(self, marker):
        self.set["marker"] = json.dumps(marker, separators=(",", ":"))

    def deadline(self, dt):
        self.set["deadline"] = dt.strftime("%Y-%m-%d %H:%M:%S")

    def notify(self, title, message):
        self.set["notify_title"] = title
        self.set["notify_message"] = message[:800]


OUT = Out()


def log(msg):
    line = "%s %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    for path in (LOG_PATH, "/tmp/t7910_engine.log"):
        try:
            if os.path.exists(path) and os.path.getsize(path) > 1000000:
                os.truncate(path, 0)
            with open(path, "a") as f:
                f.write(line)
            return
        except OSError:
            continue
    sys.stderr.write(line)


# ------------------------------------------------------------ external ---

def probe(port):
    try:
        with socket.create_connection((T7910_HOST, port), timeout=2):
            return True
    except OSError:
        return False


def ext_api(base, method, path, data=None, timeout=30):
    req = urllib.request.Request(base + path, method=method)
    req.add_header("Authorization", TOKENS[base])
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req, body, timeout=timeout, context=_SSL_CTX) as resp:
        raw = resp.read().decode()
        return json.loads(raw) if raw.strip() else {}


def gw_helper(action, run_id, timeout=90):
    try:
        p = subprocess.run([GW_HELPER, action, run_id], capture_output=True,
                           text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as e:
        return 125, str(e)


# ------------------------------------------------------------- helpers ---

def fail(st, reason):
    prev_phase = st.get("phase", "unknown")
    OUT.text("failure", reason)
    OUT.text("request", "none")
    OUT.phase("failed")
    st["phase"] = "failed"
    marker = st["marker"]
    if not marker.get("notified"):
        marker["notified"] = True
        OUT.marker(marker)
        OUT.notify("T7910 备份流程失败",
                   "阶段 %s：%s。供电保持，下次定时会重新启动。" % (prev_phase, reason))
    OUT.status("failed: %s" % reason)


def advance_deadline(st, seconds):
    dt = datetime.now() + timedelta(seconds=seconds)
    OUT.deadline(dt)
    st["deadline"] = dt


def deadline_passed(st, label):
    dl = st["deadline"]
    if dl and datetime.now() > dl:
        fail(st, "%s timeout" % label)
        return True
    return False


def begin_cycle(st, phase):
    """Initialize run state and enter the given phase (starting or guest_shutdown)."""
    prev_verify = st["marker"].get("last_verify_month", "")
    run_id = datetime.now().strftime("run-%Y%m%d-%H%M%S")
    OUT.text("run_id", run_id)
    OUT.text("upid", "")
    OUT.text("pbs_upid", "")
    OUT.text("gw_run_id", run_id + "-gw")
    OUT.text("failure", "")
    OUT.text("pbs_stage", "")
    OUT.text("request", "none")
    st["marker"] = {"last_verify_month": prev_verify}
    OUT.marker(st["marker"])
    OUT.phase(phase)
    st["phase"] = phase
    st["run_id"] = run_id
    st["upid"] = ""
    st["pbs_upid"] = ""
    st["gw_run_id"] = run_id + "-gw"
    st["pbs_stage"] = ""
    if phase == "starting":
        advance_deadline(st, DEADLINE_STARTING)
        OUT.status("starting: socket power on requested; waiting for T7910 + PBS (10 min cap)")
    else:
        st["marker"]["guest_requested"] = []
        OUT.marker(st["marker"])
        advance_deadline(st, DEADLINE_GUESTS)
        OUT.status("shutdown: closing pve2 guests (10 min cap)")


def finish_cycle(st, message):
    keep_verify = st["marker"].get("last_verify_month", "")
    OUT.text("upid", "")
    OUT.text("pbs_upid", "")
    OUT.text("pbs_stage", "")
    OUT.text("request", "none")
    st["marker"] = {"last_verify_month": keep_verify}
    OUT.marker(st["marker"])
    OUT.phase("off")
    st["phase"] = "off"
    OUT.status(message)


# ------------------------------------------------------------- phases ---

def load_upids(raw):
    """Parse the upid helper value: JSON array of UPIDs, or a legacy bare UPID."""
    if not raw or raw in ("none", "unknown", "unavailable"):
        return []
    raw = raw.strip()
    if raw.startswith("UPID:"):
        return [raw]
    try:
        val = json.loads(raw)
    except ValueError:
        return []
    if isinstance(val, list):
        return [u for u in val if isinstance(u, str) and u.startswith("UPID:")]
    return []


def upid_node(upid):
    """UPID format: UPID:<node>:<pid>:<pstart>:<starttime>:<type>:<id>:<user>:"""
    return upid.split(":")[1]


def do_starting(st):
    if deadline_passed(st, "starting"):
        return
    sw = st["switch"]
    if sw not in ("on", "off"):
        fail(st, "socket state unavailable (%s); not touching power" % sw)
        return
    marker = st["marker"]
    if sw == "off":
        marker["socket_attempts"] = marker.get("socket_attempts", 0) + 1
        OUT.marker(marker)
        OUT.set["switch_turn_on"] = "1"
        OUT.status("starting: socket turn_on requested (attempt %d)" % marker["socket_attempts"])
        return
    if not (probe(22) and probe(8006)):
        OUT.status("starting: socket on, T7910 offline; waiting (no auto power-cycle)")
        return
    vm = ext_api(PVE2_API, "GET", "/nodes/pve2/qemu/%d/status/current" % PBS_VMID)
    vm_status = (vm.get("data") or {}).get("status")
    if vm_status != "running":
        # Host already on but the PBS VM stopped (e.g. shut down by hand): onboot
        # will not run again, so request one start after a grace period that
        # leaves a fresh boot to onboot. Any failure is left to the deadline.
        now = int(datetime.now().timestamp())
        if not marker.get("host_up"):
            marker["host_up"] = now
            OUT.marker(marker)
        if (vm_status == "stopped" and not marker.get("vm_start")
                and now - marker["host_up"] >= PBS_VM_START_GRACE):
            marker["vm_start"] = now
            OUT.marker(marker)
            try:
                result = ext_api(PVE2_API, "POST", "/nodes/pve2/qemu/%d/status/start" % PBS_VMID)
                log("PBS VM %d stopped on online host; start requested: %s"
                    % (PBS_VMID, json.dumps(result)[:150]))
                OUT.status("starting: PBS VM %d was stopped; start requested" % PBS_VMID)
            except Exception as e:
                log("PBS VM %d start request failed: %s" % (PBS_VMID, e))
                OUT.status("starting: PBS VM %d start request failed: %s"
                           % (PBS_VMID, str(e)[:100]))
            return
        OUT.status("starting: T7910 online, PBS VM %d not running yet (%s)"
                   % (PBS_VMID, vm_status))
        return
    for job in PVE_JOBS:
        node = job["node"]
        store = ext_api(job["api"], "GET", "/nodes/%s/storage/pbs/status" % node)
        if (store.get("data") or {}).get("active") != 1:
            OUT.status("starting: PBS VM running, pbs storage not active yet on %s" % node)
            return
    if "host_up" in marker or "vm_start" in marker:
        marker.pop("host_up", None)
        marker.pop("vm_start", None)
        OUT.marker(marker)
    OUT.phase("ready")
    st["phase"] = "ready"
    OUT.status("ready: T7910 + PBS ready; backup will be triggered")


def vzdump_params(job):
    params = {}
    for key in ("storage", "vmid", "mode", "compress", "bwlimit", "ionice",
                "max-workers", "mailnotification", "mailto", "notes-template",
                "notification-mode", "protected"):
        if key in job and job[key] not in ("", None):
            params[key] = str(job[key])
    if job.get("all") in (1, "1", True):
        params["all"] = "1"
        # an explicit vmid list would override all in get_included_guests
        params.pop("vmid", None)
        if job.get("exclude") not in ("", None):
            params["exclude"] = str(job["exclude"])
    fleecing = job.get("fleecing")
    if isinstance(fleecing, dict):
        params["fleecing"] = str(int(fleecing.get("enabled", "0") in (1, "1", True)))
    elif fleecing not in (None, ""):
        params["fleecing"] = str(fleecing)
    pb = job.get("prune-backups")
    if isinstance(pb, dict) and pb:
        params["prune-backups"] = ",".join("%s=%s" % (k, v) for k, v in pb.items())
    elif isinstance(pb, str) and pb:
        params["prune-backups"] = pb
    return params


def do_ready(st):
    upids = load_upids(st["upid"])
    for job in PVE_JOBS:
        if any(upid_node(u) == job["node"] for u in upids):
            continue  # already triggered for this node; idempotent resume
        job_def = (ext_api(job["api"], "GET", "/cluster/backup/" + job["id"]).get("data")) or {}
        result = ext_api(job["api"], "POST", "/nodes/%s/vzdump" % job["node"],
                         vzdump_params(job_def))
        upid = extract_upid(result)
        if not upid:
            fail(st, "vzdump trigger failed on %s: %s"
                      % (job["node"], json.dumps(result)[:180]))
            return
        upids.append(upid)
        log("vzdump UPID (%s): %s" % (job["node"], upid))
    upids_json = json.dumps(upids, separators=(",", ":"))
    OUT.text("upid", upids_json)
    st["upid"] = upids_json
    rc, out = gw_helper("start", st["gw_run_id"])
    if rc != 0:
        fail(st, "gateway backup start failed rc=%s: %s" % (rc, out[:150]))
        return
    log("gateway batch started: %s" % out[:150])
    OUT.phase("backup_running")
    st["phase"] = "backup_running"
    advance_deadline(st, DEADLINE_BACKUP)
    OUT.status("backup running: PVE tasks (%s) + gateway batch started (6 h cap)"
               % ", ".join(upid_node(u) for u in upids))


def do_backup(st):
    if deadline_passed(st, "backup"):
        return
    upids = load_upids(st["upid"])
    running_nodes = []
    done_nodes = []
    for upid in upids:
        node = upid_node(upid)
        api = PVE_API_BY_NODE.get(node)
        if not api:
            fail(st, "vzdump UPID from unknown node: %s" % upid[:60])
            return
        ts = ext_api(api, "GET", "/nodes/%s/tasks/%s/status"
                     % (node, urllib.parse.quote(upid, safe="")))
        data = ts.get("data") or {}
        if data.get("status") != "stopped":
            running_nodes.append(node)
            continue
        exitstatus = data.get("exitstatus", "")
        if not exitstatus.upper().startswith("OK"):
            fail(st, "PVE vzdump failed on %s: %s" % (node, exitstatus))
            return
        done_nodes.append(node)
    rc, out = gw_helper("status", st["gw_run_id"])
    first = out.splitlines()[0].strip() if out else ""
    if first == "running":
        gw_state = "running"
    elif first.startswith("exit=0"):
        gw_state = "ok"
    elif first.startswith("exit="):
        gw_state = "failed"
    else:  # unknown or unparseable: treat as failed per design
        gw_state = "unknown"
    if gw_state in ("failed", "unknown"):
        fail(st, "gateway backup %s: %s" % (gw_state, out[:150]))
        return
    if done_nodes and not running_nodes and gw_state == "ok":
        marker = st["marker"]
        marker["pbs_stage"] = ""
        OUT.marker(marker)
        st["pbs_stage"] = ""
        OUT.phase("pbs_draining")
        st["phase"] = "pbs_draining"
        advance_deadline(st, DEADLINE_DRAIN)
        OUT.status("both backups OK; PBS maintenance starting")
    else:
        pve_txt = ",".join("%s running" % n for n in running_nodes) \
            or ",".join("%s OK" % n for n in done_nodes) or "waiting"
        OUT.status("backup running: PVE %s / gateway %s" % (pve_txt, gw_state))


def extract_upid(result):
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        if result.get("upid"):
            return result["upid"]
        data = result.get("data")
        if isinstance(data, dict) and data.get("upid"):
            return data["upid"]
        if isinstance(data, str):
            return data
    return None


def do_drain(st):
    # Name a powered-off host in the failure so it does not read as a slow GC.
    label = "PBS maintenance"
    if st["deadline"] and datetime.now() > st["deadline"] and not (probe(22) or probe(8006)):
        label = "PBS maintenance (T7910 offline)"
    if deadline_passed(st, label):
        return
    marker = st["marker"]
    stage = marker.get("pbs_stage", "") or st["pbs_stage"]
    if stage in ("", "none", "unknown"):
        stage = ""
    if stage == "idle":
        running = (ext_api(PBS_API, "GET", "/nodes/localhost/tasks?running=1").get("data")) or []
        if running:
            OUT.status("PBS: %d task(s) still running; waiting" % len(running))
            return
        if st["keep_on"] == "on":
            finish_cycle(st, "cycle complete; keep-on active, host stays powered on")
        else:
            marker["guest_requested"] = []
            OUT.marker(marker)
            OUT.phase("guest_shutdown")
            st["phase"] = "guest_shutdown"
            advance_deadline(st, DEADLINE_GUESTS)
            OUT.status("PBS idle; shutting down guests")
        return
    upid = st["pbs_upid"]
    if upid not in ("", "none", "unknown"):
        ts = ext_api(PBS_API, "GET",
                     "/nodes/localhost/tasks/%s/status" % urllib.parse.quote(upid, safe=""))
        data = ts.get("data") or {}
        if data.get("status") != "stopped":
            OUT.status("PBS: %s task still running" % (stage or "maintenance"))
            return
        if not data.get("exitstatus", "").upper().startswith("OK"):
            fail(st, "PBS %s task failed: %s" % (stage or "maintenance",
                                                 data.get("exitstatus", "")))
            return
        log("PBS %s task OK" % stage)
    if stage == "":
        result = ext_api(PBS_API, "POST", "/admin/prune/%s/run" % PBS_PRUNE_JOB)
        upid = extract_upid(result)
        if not upid:
            fail(st, "PBS prune trigger failed: %s" % json.dumps(result)[:180])
            return
        OUT.text("pbs_upid", upid)
        st["pbs_upid"] = upid
        marker["pbs_stage"] = "prune"
        OUT.marker(marker)
        OUT.status("PBS: prune job started")
    elif stage == "prune":
        result = ext_api(PBS_API, "POST", "/admin/datastore/%s/gc" % PBS_DATASTORE)
        upid = extract_upid(result)
        if not upid:
            fail(st, "PBS GC trigger failed: %s" % json.dumps(result)[:180])
            return
        OUT.text("pbs_upid", upid)
        st["pbs_upid"] = upid
        marker["pbs_stage"] = "gc"
        OUT.marker(marker)
        OUT.status("PBS: garbage collection started")
    elif stage == "gc":
        month = (st["run_id"] or "")[4:10]
        if marker.get("last_verify_month") != month:
            result = ext_api(PBS_API, "POST", "/admin/verify/%s/run" % PBS_VERIFY_JOB)
            upid = extract_upid(result)
            if not upid:
                fail(st, "PBS verify trigger failed: %s" % json.dumps(result)[:180])
                return
            OUT.text("pbs_upid", upid)
            st["pbs_upid"] = upid
            marker["pbs_stage"] = "verify"
            marker["last_verify_month"] = month
            OUT.marker(marker)
            advance_deadline(st, DEADLINE_DRAIN_VERIFY)
            OUT.status("PBS: monthly verify started (3 h cap)")
        else:
            marker["pbs_stage"] = "idle"
            OUT.marker(marker)
            OUT.status("PBS: maintenance done; waiting for idle")
    elif stage == "verify":
        marker["pbs_stage"] = "idle"
        OUT.marker(marker)
        OUT.status("PBS: verify done; waiting for idle")


def do_guests(st):
    if deadline_passed(st, "guest shutdown"):
        return
    marker = st["marker"]
    requested = marker.get("guest_requested", [])
    vms = (ext_api(PVE2_API, "GET", "/nodes/pve2/qemu").get("data")) or []
    cts = (ext_api(PVE2_API, "GET", "/nodes/pve2/lxc").get("data")) or []
    running = [("qemu", g["vmid"]) for g in vms if g.get("status") == "running"]
    running += [("lxc", g["vmid"]) for g in cts if g.get("status") == "running"]
    if not running:
        marker["host_shutdown_sent"] = False
        marker["all_down_since"] = None
        OUT.marker(marker)
        OUT.phase("host_shutdown")
        st["phase"] = "host_shutdown"
        advance_deadline(st, DEADLINE_HOST)
        OUT.status("guests all stopped; shutting down pve2 host")
        return
    changed = False
    for kind, vmid in running:
        key = "%s/%s" % (kind, vmid)
        if key not in requested:
            ext_api(PVE2_API, "POST", "/nodes/pve2/%s/%s/status/shutdown" % (kind, vmid),
                    {"timeout": 180})
            requested.append(key)
            changed = True
            log("shutdown requested for %s" % key)
    if changed:
        marker["guest_requested"] = requested
        OUT.marker(marker)
    names = ",".join("%s%s" % (kind, vmid) for kind, vmid in running)
    OUT.status("guest shutdown: waiting for %d guest(s): %s" % (len(running), names))


def do_host(st):
    now = datetime.now()
    marker = st["marker"]
    online = probe(22) or probe(8006)
    if not marker.get("host_shutdown_sent"):
        if online:
            ext_api(PVE2_API, "POST", "/nodes/pve2/status", {"command": "shutdown"})
        marker["host_shutdown_sent"] = True
        marker["shutdown_at"] = int(now.timestamp())
        OUT.marker(marker)
        OUT.status("host shutdown command sent" if online
                   else "host already offline at shutdown step")
        return
    if online:
        if deadline_passed(st, "host shutdown (still reachable)"):
            return
        OUT.status("host_shutdown: waiting for pve2 to go offline")
        return
    if not marker.get("all_down_since"):
        marker["all_down_since"] = int(now.timestamp())
        OUT.marker(marker)
        OUT.status("host offline; starting 5 min window before power off")
        return
    down_for = now.timestamp() - marker["all_down_since"]
    if down_for >= POWER_OFF_DELAY:
        OUT.phase("power_off_wait")
        st["phase"] = "power_off_wait"
        OUT.status("host offline for %ds; cutting socket power" % int(down_for))
    else:
        OUT.status("host offline for %ds; power off at %ds" % (int(down_for), POWER_OFF_DELAY))


def do_power_off(st):
    sw = st.get("switch", "unknown")
    if sw == "off":
        finish_cycle(st, "cycle complete; socket off")
        return
    marker = st["marker"]
    if sw != "on":
        # An unreadable socket (HA or Matter restart, Wi-Fi drop) is not proof
        # of power off: keep waiting for a real state, and fail loudly if it
        # never returns.
        now = int(datetime.now().timestamp())
        if not marker.get("socket_unreadable_since"):
            marker["socket_unreadable_since"] = now
            OUT.marker(marker)
        waited = now - marker["socket_unreadable_since"]
        if waited >= SOCKET_UNREADABLE_CAP:
            fail(st, "socket state %s for %ds at power off; power state unknown" % (sw, waited))
            return
        OUT.status("power_off_wait: socket state %s for %ds; waiting to confirm off"
                   % (sw, waited))
        return
    if marker.pop("socket_unreadable_since", None) is not None:
        OUT.marker(marker)
    OUT.set["switch_turn_off"] = "1"
    OUT.status("power_off_wait: socket turn_off requested (state=%s)" % sw)


# ------------------------------------------------------------ requests ---

def leftover_task(st):
    """Name a task of the failed cycle that is still running, or return None.

    A read error counts as not running: PBS is unreachable whenever T7910 is
    off, and a surviving vzdump is serialized by its node lock anyway. A
    scheduled run must not be lost to a failed status read.
    """
    checks = [(PVE_API_BY_NODE.get(upid_node(u)), upid_node(u), u)
              for u in load_upids(st["upid"])]
    if st["pbs_upid"].startswith("UPID:"):
        checks.append((PBS_API, "localhost", st["pbs_upid"]))
    for api, node, upid in checks:
        try:
            data = ext_api(api, "GET", "/nodes/%s/tasks/%s/status"
                           % (node, urllib.parse.quote(upid, safe="")),
                           timeout=5).get("data") or {}
        except Exception as e:
            log("leftover task check skipped for %s: %s" % (upid[:60], e))
            continue
        if data.get("status") == "running":
            return upid.split(":")[6] + " on " + node
    return None


def handle_scheduled(st):
    """Scheduled start: a failed cycle never blocks it, a running one does."""
    phase = st["phase"]
    busy = None
    if phase == "failed":
        busy = leftover_task(st)
    elif phase != "off":
        busy = "phase " + phase
    if busy:
        OUT.text("request", "none")
        OUT.status("scheduled start skipped: %s still running" % busy)
        OUT.notify("T7910 定时备份已跳过", "%s 仍在运行，本次定时备份未启动。" % busy)
        return
    if phase == "failed":
        log("scheduled start replaces failed cycle %s: %s"
            % (st["run_id"], st.get("failure") or "reason not recorded"))
    begin_cycle(st, "starting")


def handle_request(st, request):
    phase = st["phase"]
    if request == "scheduled":
        handle_scheduled(st)
        return True
    if request == "start":
        if phase == "off":
            begin_cycle(st, "starting")
        elif phase in OFF_PHASES[1:]:
            OUT.status("start request ignored: cycle already in progress (%s)" % phase)
            OUT.text("request", "none")
        elif phase in ("guest_shutdown", "host_shutdown", "power_off_wait"):
            OUT.status("start request ignored: shutdown already in progress")
            OUT.text("request", "none")
        else:
            OUT.status("start refused: previous cycle failed; run script.t7910_reset first")
            OUT.text("request", "none")
        return True
    if request == "shutdown":
        if phase == "off":
            if probe(22) or probe(8006):
                begin_cycle(st, "guest_shutdown")
            else:
                OUT.text("request", "none")
                OUT.status("shutdown request: host already offline; nothing to do")
                return True
        elif phase == "ready":
            marker = st["marker"]
            marker["guest_requested"] = []
            OUT.marker(marker)
            OUT.phase("guest_shutdown")
            st["phase"] = "guest_shutdown"
            advance_deadline(st, DEADLINE_GUESTS)
            OUT.status("shutdown requested; closing guests")
        elif phase == "starting":
            OUT.status("shutdown refused: startup in progress")
        elif phase in ("backup_running", "pbs_draining"):
            OUT.status("shutdown refused: backup/maintenance in progress")
        elif phase in ("guest_shutdown", "host_shutdown", "power_off_wait"):
            OUT.status("shutdown already in progress")
        else:
            OUT.status("shutdown refused: cycle failed; run script.t7910_reset first")
        OUT.text("request", "none")
        return True
    OUT.text("request", "none")
    return True


# ---------------------------------------------------------------- main ---

def advance(st):
    request = st["request"]
    log("tick phase=%s request=%s" % (st["phase"], request))
    if request not in ("", "none", "unknown", "unavailable"):
        handle_request(st, request)
    if st["phase"] == "starting":
        do_starting(st)
    elif st["phase"] == "ready":
        do_ready(st)
    elif st["phase"] == "backup_running":
        do_backup(st)
    elif st["phase"] == "pbs_draining":
        do_drain(st)
    elif st["phase"] == "guest_shutdown":
        do_guests(st)
    elif st["phase"] == "host_shutdown":
        do_host(st)
    elif st["phase"] == "power_off_wait":
        do_power_off(st)
    elif st["phase"] == "failed":
        marker = st["marker"]
        # A skip alert from this tick wins; the failure alert follows next tick.
        if not marker.get("notified") and "notify_title" not in OUT.set:
            marker["notified"] = True
            OUT.marker(marker)
            reason = st.get("failure") or "原因未记录"
            OUT.notify("T7910 备份流程失败",
                       "阶段 failed：%s。供电保持，下次定时会重新启动。" % reason)
            OUT.status("failed: %s" % reason)
    # phase off: idle, nothing to do


ARG_NAMES = ["phase", "run_id", "upid", "pbs_upid", "gw_run_id", "pbs_stage",
             "request", "keep_on", "switch", "marker", "deadline", "failure"]


def main():
    args = sys.argv[1:]
    if len(args) == len(ARG_NAMES) - 1:
        args.append("")  # failure is optional
    if len(args) != len(ARG_NAMES):
        print(json.dumps({"error": "expected %d args, got %d"
                                    % (len(ARG_NAMES), len(args))}))
        return 2
    st = dict(zip(ARG_NAMES, args))
    try:
        st["marker"] = json.loads(st["marker"]) if st["marker"] not in (
            "unknown", "unavailable", "none", "") else {}
        if not isinstance(st["marker"], dict):
            st["marker"] = {}
        st["deadline"] = (datetime.strptime(st["deadline"], "%Y-%m-%d %H:%M:%S")
                          if st["deadline"] not in ("unknown", "unavailable", "") else None)
    except Exception as e:
        print(json.dumps({"error": "bad input state: %s" % e}))
        return 2
    try:
        with open(SECRETS_PATH) as f:
            import yaml
            secrets = yaml.safe_load(f) or {}
        TOKENS[PVE0_API] = secrets["pve0_api_token"]
        # pve0 and pve1 are one cluster: the same ha@pve token authenticates
        # on both; pve2 is standalone and keeps its own secret.
        TOKENS[PVE1_API] = TOKENS[PVE0_API]
        TOKENS[PVE2_API] = secrets["pve2_api_token"]
        TOKENS[PBS_API] = secrets["pbs_api_token"]
        advance(st)
    except Exception as e:
        tb = traceback.format_exc()
        log("engine error: %s\n%s" % (e, tb))
        OUT.set.clear()
        OUT.status("engine error (will retry next tick): %s" % str(e)[:120])
        print(json.dumps({"set": OUT.set}))
        return 1
    print(json.dumps({"set": OUT.set}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
