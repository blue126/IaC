"""Offline-testable helpers for guarded PVE host upgrades."""

import ipaddress
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _package_name(value):
    return str(value or "").split(":", 1)[0]


def _major_version(value):
    """Return the leading numeric major from a Debian/PVE package version."""
    version = str(value or "").strip()
    if ":" in version:
        version = version.split(":", 1)[1]
    match = re.match(r"^(\d+)(?:\.|$)", version)
    return int(match.group(1)) if match else None


def _bridge_config_errors(nics, bridges, bridge_addresses):
    errors = []
    nic_names = {
        str(nic.get("name"))
        for nic in nics or []
        if isinstance(nic, dict) and nic.get("name")
    }
    if not nic_names or len(nic_names) != len(nics or []):
        errors.append("pve_host_nics must contain unique, confirmed interface names")

    bridge_names = []
    for bridge in bridges or []:
        if not isinstance(bridge, dict) or not bridge.get("name"):
            errors.append("pve_host_bridges contains a bridge without a confirmed name")
            continue
        name = str(bridge["name"])
        bridge_names.append(name)
        if bridge.get("type") not in ("linux", "ovs"):
            errors.append(f"bridge {name} has no confirmed Linux/OVS type")
        ports = bridge.get("ports")
        if not isinstance(ports, list):
            errors.append(f"bridge {name} has no confirmed physical member list")
        else:
            unknown_ports = [str(port) for port in ports if str(port) not in nic_names]
            if unknown_ports:
                errors.append(f"bridge {name} references unknown NICs: {', '.join(unknown_ports)}")

    if not bridge_names or len(set(bridge_names)) != len(bridge_names):
        errors.append("pve_host_bridges must contain unique, confirmed bridge names")
    if not isinstance(bridge_addresses, dict):
        errors.append("Expected bridge IP addresses are not configured for every bridge")
        return errors

    missing = [name for name in bridge_names if name not in bridge_addresses]
    extra = [name for name in bridge_addresses if name not in bridge_names]
    if missing:
        errors.append("pve_host_upgrade_bridge_addresses is missing: " + ", ".join(missing))
    if extra:
        errors.append("pve_host_upgrade_bridge_addresses contains unknown bridges: " + ", ".join(map(str, extra)))
    for name in bridge_names:
        if name not in bridge_addresses:
            continue
        addresses = bridge_addresses[name]
        if not isinstance(addresses, list):
            errors.append(f"bridge IP expectations for {name} must be a list (use [] for no global IP)")
            continue
        for address in addresses:
            try:
                ipaddress.ip_interface(str(address))
            except ValueError:
                errors.append(f"bridge {name} has an invalid IP interface expectation")
                break
    return errors


def pve_host_upgrade_bridge_config_errors(nics, bridges, bridge_addresses):
    """Expose preflight network inventory validation for upgrade and verify runs."""
    return _bridge_config_errors(nics, bridges, bridge_addresses)


def pve_host_upgrade_backup_window_status(backup_window, now_epoch):
    """Validate a recurring backup window and report whether it is active."""
    if not isinstance(backup_window, dict):
        return {"configured": False, "in_window": False, "error": "pve2 backup window is not configured"}

    timezone_name = backup_window.get("timezone")
    weekdays = backup_window.get("weekdays")
    start_text = backup_window.get("start")
    end_text = backup_window.get("end")
    if not timezone_name or not isinstance(weekdays, list) or not weekdays:
        return {"configured": False, "in_window": False, "error": "pve2 backup window requires timezone, weekdays, start and end"}
    if any(isinstance(day, bool) or not isinstance(day, int) or day < 0 or day > 6 for day in weekdays):
        return {"configured": False, "in_window": False, "error": "backup window weekdays must be integers from 0 (Monday) to 6 (Sunday)"}
    try:
        timezone = ZoneInfo(str(timezone_name))
        start = datetime.strptime(str(start_text), "%H:%M").time()
        end = datetime.strptime(str(end_text), "%H:%M").time()
        now = datetime.fromtimestamp(float(now_epoch), tz=ZoneInfo("UTC")).astimezone(timezone)
    except (TypeError, ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
        return {"configured": False, "in_window": False, "error": "backup window timezone, time, or current epoch is invalid"}
    if start == end:
        return {"configured": False, "in_window": False, "error": "backup window start and end must differ"}

    current_time = now.time().replace(tzinfo=None)
    weekdays = set(weekdays)
    if end > start:
        in_window = now.weekday() in weekdays and start <= current_time < end
    else:
        previous_weekday = (now.weekday() - 1) % 7
        in_window = (
            (now.weekday() in weekdays and current_time >= start)
            or (previous_weekday in weekdays and current_time < end)
        )
    return {"configured": True, "in_window": in_window, "error": None}


def pve_host_upgrade_gate(
    hostname,
    boot,
    nics,
    bridges,
    bridge_addresses,
    backup_window,
    console_confirmed,
    maintenance_confirmed,
    backup_window_clear_confirmed,
    now_epoch,
):
    """Return all pre-mutation blockers for a single host upgrade."""
    reasons = _bridge_config_errors(nics, bridges, bridge_addresses)
    boot = boot if isinstance(boot, dict) else {}
    rollback = boot.get("one_shot_rollback")
    if rollback not in ("supported", "unsupported", "unknown"):
        reasons.append("pve_host_boot.one_shot_rollback is missing or invalid")
    if rollback == "unsupported":
        rollback_reason = "pve_host_boot reports one-shot rollback is unsupported"
    elif boot.get("loader") == "GRUB" and boot.get("boot_on_lvm") is True:
        rollback_reason = "GRUB uses LVM and its one-shot rollback is not trusted"
    elif rollback == "unknown" or not boot.get("rollback_method"):
        rollback_reason = "No verified one-shot rollback method is recorded for this boot configuration"
    else:
        rollback_reason = "This playbook does not execute an automatic rollback action"
    if console_confirmed is not True:
        reasons.append(
            rollback_reason
            + "; operator must confirm that console access is available or a person is on-site before reboot"
        )

    if hostname == "pve0" and maintenance_confirmed is not True:
        reasons.append("pve0 requires explicit confirmation that notification and a maintenance window are arranged")

    if hostname == "pve2":
        window = pve_host_upgrade_backup_window_status(backup_window, now_epoch)
        if not window["configured"]:
            reasons.append(window["error"] + "; provide it in pve2 host_vars")
        elif window["in_window"]:
            reasons.append("pve2 is inside the configured backup window")
        if backup_window_clear_confirmed is not True:
            reasons.append("Operator must confirm the pve2 maintenance will finish outside the backup window")

    return {"approved": not reasons, "reasons": reasons}


def pve_host_upgrade_bridge_address_drift(expected_bridge_addresses, address_results):
    """Compare each bridge's observed global IP interfaces to host_vars."""
    results_by_name = {}
    for result in address_results or []:
        item = result.get("item")
        name = (item.get("name") or item.get("key")) if isinstance(item, dict) else item
        if name is not None:
            results_by_name[str(name)] = result

    drift = []
    for bridge, expected_addresses in (expected_bridge_addresses or {}).items():
        result = results_by_name.get(str(bridge))
        if not result or result.get("rc") != 0:
            code = result.get("rc", "missing") if result else "missing"
            drift.append(f"bridge {bridge}: address query failed with rc={code}")
            continue
        try:
            rows = json.loads(result.get("stdout", ""))
        except (TypeError, ValueError):
            drift.append(f"bridge {bridge}: address query returned invalid JSON")
            continue
        if not isinstance(rows, list) or not any(
            isinstance(row, dict) and row.get("ifname") == bridge for row in rows
        ):
            drift.append(f"bridge {bridge}: address query did not return the expected interface")
            continue

        actual = set()
        invalid_actual = False
        for row in rows:
            if not isinstance(row, dict) or row.get("ifname") != bridge:
                continue
            for address in row.get("addr_info", []) or []:
                if address.get("scope") != "global":
                    continue
                try:
                    actual.add(
                        ipaddress.ip_interface(
                            f"{address['local']}/{address['prefixlen']}"
                        ).with_prefixlen
                    )
                except (KeyError, TypeError, ValueError):
                    invalid_actual = True
        if invalid_actual:
            drift.append(f"bridge {bridge}: observed global address is malformed")
            continue

        try:
            expected = {
                ipaddress.ip_interface(str(address)).with_prefixlen
                for address in expected_addresses
            }
        except (TypeError, ValueError):
            drift.append(f"bridge {bridge}: expected IP address list is invalid")
            continue
        if actual != expected:
            drift.append(
                f"bridge {bridge}: expected global IPs {sorted(expected)}, actual {sorted(actual)}"
            )
    return drift


def pve_host_upgrade_corosync_drift(output, return_code):
    """Require a successful corosync quorum status for cluster members."""
    if return_code != 0:
        return [f"corosync quorum query failed with rc={return_code}"]
    if not re.search(r"^\s*Quorate:\s*Yes\s*$", str(output or ""), re.IGNORECASE | re.MULTILINE):
        return ["corosync quorum is not healthy: pvecm status does not report Quorate: Yes"]
    return []


def pve_host_upgrade_pbs_drift(qm_status, pool_status):
    """Require the PBS VM to be running and the pve2 tank pool to be ONLINE."""
    drift = []
    if not qm_status or qm_status.get("rc") != 0:
        code = qm_status.get("rc", "missing") if qm_status else "missing"
        drift.append(f"PBS VM 249 status query failed with rc={code}")
    elif not re.search(r"^\s*status:\s*running\s*$", str(qm_status.get("stdout", "")), re.IGNORECASE | re.MULTILINE):
        drift.append("PBS VM 249 is not running")

    if not pool_status or pool_status.get("rc") != 0:
        code = pool_status.get("rc", "missing") if pool_status else "missing"
        drift.append(f"tank pool health query failed with rc={code}")
    elif str(pool_status.get("stdout", "")).strip() != "ONLINE":
        drift.append("tank pool is not ONLINE")
    return drift


def pve_host_upgrade_systemd_result(output):
    """Interpret systemd-run's retained unit result without exposing its journal."""
    properties = {}
    for line in str(output or "").splitlines():
        key, separator, value = line.partition("=")
        if separator:
            properties[key.strip()] = value.strip()
    result = properties.get("Result")
    try:
        exit_status = int(properties.get("ExecMainStatus", ""))
    except ValueError:
        exit_status = None
    ok = result == "success" and exit_status == 0 and properties.get("SubState") == "exited"
    if ok:
        reason = None
    elif not result or exit_status is None:
        reason = "systemd unit completion result is unavailable"
    else:
        reason = f"systemd unit failed: Result={result}, ExecMainStatus={exit_status}"
    return {"ok": ok, "result": result, "exit_status": exit_status, "reason": reason}


def pve_host_upgrade_parse_apt_plan(output, protected_packages, current_pve_manager_version):
    """Parse apt-get simulation output without exposing its raw contents."""
    protected = {_package_name(package) for package in protected_packages or []}
    installations = []
    removals = []
    reasons = []
    candidates = {}

    for line in str(output or "").splitlines():
        if line.startswith("Inst "):
            match = re.match(
                r"^Inst\s+(\S+)(?:\s+\[[^\]]*\])?\s+\(([^\s)]+)", line
            )
            if not match:
                reasons.append("Unable to parse an installation action in the apt simulation")
                continue
            package = _package_name(match.group(1))
            version = match.group(2)
            installations.append(package)
            if package in ("pve-manager", "proxmox-ve"):
                candidates[package] = version
        elif line.startswith("Remv "):
            match = re.match(r"^Remv\s+(\S+)(?:\s|$)", line)
            if not match:
                reasons.append("Unable to parse a removal action in the apt simulation")
                continue
            removals.append(_package_name(match.group(1)))

    if not installations and not removals and not any(
        re.match(
            r"^\s*\d+\s+upgraded,\s+\d+\s+newly installed,\s+\d+\s+to remove and\s+\d+\s+not upgraded\.\s*$",
            line,
            re.IGNORECASE,
        )
        for line in str(output or "").splitlines()
    ):
        reasons.append("Apt simulation output is empty or unrecognized")

    protected_removals = []
    for package in removals:
        if package in protected and package not in protected_removals:
            protected_removals.append(package)
    if protected_removals:
        reasons.append(
            "Apt simulation removes protected core packages: " + ", ".join(protected_removals)
        )

    current_major = _major_version(current_pve_manager_version)
    for package, candidate in candidates.items():
        candidate_major = _major_version(candidate)
        if current_major is None or candidate_major is None:
            reasons.append(f"Unable to compare PVE major versions for {package}")
        elif candidate_major != current_major:
            reasons.append(
                f"Cross-major PVE upgrade rejected for {package}: "
                f"current major {current_major}, simulated major {candidate_major}"
            )

    return {
        "safe": not reasons,
        "has_changes": bool(installations or removals),
        "installations": installations,
        "removals": removals,
        "protected_removals": protected_removals,
        "pve_manager_candidate": candidates.get("pve-manager"),
        "reasons": reasons,
    }


class FilterModule:
    """Expose upgrade helpers as Ansible filters."""

    def filters(self):
        return {
            "pve_host_upgrade_parse_apt_plan": pve_host_upgrade_parse_apt_plan,
            "pve_host_upgrade_bridge_config_errors": pve_host_upgrade_bridge_config_errors,
            "pve_host_upgrade_backup_window_status": pve_host_upgrade_backup_window_status,
            "pve_host_upgrade_gate": pve_host_upgrade_gate,
            "pve_host_upgrade_bridge_address_drift": pve_host_upgrade_bridge_address_drift,
            "pve_host_upgrade_corosync_drift": pve_host_upgrade_corosync_drift,
            "pve_host_upgrade_pbs_drift": pve_host_upgrade_pbs_drift,
            "pve_host_upgrade_systemd_result": pve_host_upgrade_systemd_result,
        }
