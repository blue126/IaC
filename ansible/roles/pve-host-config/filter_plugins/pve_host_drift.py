"""Testable helpers for PVE host configuration and drift checks."""

import base64
import configparser
import json
import re


def pve_host_link_targets(nics, files, method):
    """Pair frozen host_vars NICs with their manual-link file paths."""
    if method != "manual-link":
        return []

    if len(nics) != len(files):
        raise ValueError(
            "manual-link requires one pve_host_pinning.files entry per pve_host_nics entry"
        )

    return [
        {"name": nic["name"], "mac": nic["mac"], "path": path}
        for nic, path in zip(nics, files)
    ]


def pve_host_has_nic_mac(mac, name, facts):
    """Return true only when the configured MAC currently has the expected name."""
    expected_mac = str(mac).strip().lower()
    fact_name = str(name).replace("-", "_").replace(":", "_")
    interface_facts = facts.get(fact_name, {})
    actual_mac = str(interface_facts.get("macaddress", "")).strip().lower()
    return actual_mac == expected_mac


def _result_index(results, item_field):
    indexed = {}
    for result in results or []:
        item = result.get("item")
        if isinstance(item, dict):
            key = item.get(item_field)
        else:
            key = item
        if key is not None:
            indexed[str(key)] = result
    return indexed


def _json_output(result):
    if not result or result.get("rc", 0) != 0:
        return None
    try:
        return json.loads(result.get("stdout", ""))
    except (TypeError, ValueError):
        return None


def _normalize_mac(value):
    return str(value or "").lower()


def _interfaces_by_name(interfaces):
    if isinstance(interfaces, str):
        try:
            interfaces = json.loads(interfaces)
        except (TypeError, ValueError):
            return None
    if not isinstance(interfaces, list):
        return None
    return {
        item.get("ifname"): item
        for item in interfaces
        if isinstance(item, dict) and item.get("ifname")
    }


def _actual_bridge_type(name, ovs_check, bridge_detail):
    if ovs_check and ovs_check.get("rc") == 0:
        return "ovs"

    details = _json_output(bridge_detail)
    if not isinstance(details, list) or not details:
        return None

    for item in details:
        kind = (item.get("linkinfo") or {}).get("info_kind")
        if kind == "bridge":
            return "linux"
        if kind in ("openvswitch", "ovs"):
            return "ovs"
    return None


def _bridge_members(result, bridge_type):
    if not result or result.get("rc", 0) != 0:
        return None

    stdout = result.get("stdout", "")
    if bridge_type == "linux":
        try:
            rows = json.loads(stdout)
        except (TypeError, ValueError):
            return None
        if not isinstance(rows, list):
            return None
        return {row.get("ifname") for row in rows if isinstance(row, dict) and row.get("ifname")}

    if bridge_type == "ovs":
        return {line.strip() for line in str(stdout).splitlines() if line.strip()}
    return None


def _kernel_name(value):
    name = str(value or "").strip()
    return name[len("vmlinuz-") :] if name.startswith("vmlinuz-") else name


def _version_key(value):
    return [
        (0, int(part)) if part.isdigit() else (1, part.lower())
        for part in re.split(r"([0-9]+)", _kernel_name(value))
        if part
    ]


def _mount_source_is_lvm(source):
    source = str(source or "").strip()
    if source.startswith("/dev/mapper/"):
        return True
    if re.match(r"^/dev/[^/]+-[^/]+(?:\[.*\])?$", source):
        return True
    if re.match(r"^/dev/(sd|nvme|vd|xvd|mmcblk|zd)[a-zA-Z0-9/]+$", source):
        return False
    return None


def pve_host_boot_facts(proxmox_boot_status, efi_present, mounts, boot_source, grub_cfg_present):
    """Derive comparable boot facts from read-only Ansible observations."""
    if isinstance(proxmox_boot_status, dict):
        status = str(proxmox_boot_status.get("stdout", "")) if proxmox_boot_status.get("rc", 0) == 0 else ""
    else:
        status = str(proxmox_boot_status or "")
    status = status.lower()
    configured_loader = re.search(r"\bis configured with:\s*(uefi|grub)\b", status)
    configured_with = configured_loader.group(1) if configured_loader else None
    if configured_with == "uefi":
        loader = "proxmox-boot-tool/UEFI" if efi_present else "proxmox-boot-tool"
    elif configured_with == "grub" or grub_cfg_present:
        loader = "GRUB"
    else:
        loader = None

    root_fs = None
    root_mount = None
    for mount in mounts or []:
        if mount.get("mount") == "/":
            root_mount = mount
            root_fs = mount.get("fstype")
            break

    source = boot_source or (root_mount or {}).get("device")
    return {
        "loader": loader,
        "root_fs": root_fs,
        "boot_on_lvm": _mount_source_is_lvm(source),
    }


def _render_link_file(mac, name):
    return f"[Match]\nMACAddress={mac}\n\n[Link]\nName={name}\n"


def _native_link_drift(expected_nics, expected_files, file_results, content_results):
    drift = []
    matched_paths = set()
    files_by_pattern = _result_index(file_results, None)
    for pattern in expected_files or []:
        result = files_by_pattern.get(str(pattern))
        if not result or result.get("failed") or result.get("rc", 0) != 0:
            drift.append(f"native .link pattern {pattern}: unable to search directory")
            continue
        matches = result.get("files", [])
        if not matches:
            drift.append(f"native .link pattern {pattern}: no matching file found")
        matched_paths.update(file.get("path") for file in matches if file.get("path"))

    contents_by_path = _result_index(content_results, "path")
    actual_pairs = []
    for path in sorted(matched_paths):
        result = contents_by_path.get(path)
        if not result or result.get("rc", 0) != 0 or not result.get("content"):
            drift.append(f"native .link {path}: file content is missing or unreadable")
            continue
        try:
            content = base64.b64decode(result["content"]).decode("utf-8")
            parsed = configparser.ConfigParser(interpolation=None)
            parsed.read_string(content)
            mac = parsed.get("Match", "MACAddress", fallback="").strip().lower()
            name = parsed.get("Link", "Name", fallback="").strip()
        except (TypeError, ValueError, UnicodeDecodeError, configparser.Error):
            drift.append(f"native .link {path}: content is not a valid systemd link file")
            continue
        if not mac or not name:
            drift.append(f"native .link {path}: expected [Match] MACAddress and [Link] Name are missing")
            continue
        actual_pairs.append((path, mac, name))

    expected_pairs = {
        (
            str(nic.get("mac", "")).strip().lower(),
            str(nic.get("name", "")).strip(),
        )
        for nic in expected_nics or []
    }
    for mac, name in sorted(expected_pairs):
        matching = [
            path
            for path, actual_mac, actual_name in actual_pairs
            if (actual_mac, actual_name) == (mac, name)
        ]
        if not matching:
            drift.append(f"native .link: no file maps expected MAC {mac} to name {name}")
        elif len(matching) > 1:
            drift.append(
                f"native .link: MAC {mac} to name {name} is configured in multiple files: "
                f"{', '.join(matching)}"
            )

    for path, mac, name in actual_pairs:
        if (mac, name) not in expected_pairs:
            drift.append(f"native .link {path}: unexpected mapping MAC {mac} to name {name}")
    return drift


def pve_host_state_drift(observed, expected_nics, expected_bridges, expected_boot, expected_pinning):
    """Compare observed read-only host data with frozen pve_host_* values."""
    drift = []
    unverified = []
    actual_interfaces = observed.get("interfaces")
    interfaces = _interfaces_by_name(actual_interfaces)
    if interfaces is None:
        drift.append("NIC facts unavailable: ip -j link output is not a JSON interface list")
        actual_interfaces = []
        interfaces = {}
    elif isinstance(actual_interfaces, str):
        actual_interfaces = json.loads(actual_interfaces)

    bridge_names = {
        bridge.get("name")
        for bridge in expected_bridges or []
        if isinstance(bridge, dict) and bridge.get("name")
    }
    for nic in expected_nics or []:
        expected_name = nic.get("name")
        expected_mac = _normalize_mac(nic.get("mac"))
        matching_mac = [
            item
            for item in actual_interfaces
            if item.get("ifname") not in bridge_names
            and not ((item.get("linkinfo") or {}).get("info_kind"))
            and _normalize_mac(item.get("address")) == expected_mac
        ]
        if not matching_mac:
            actual = ", ".join(
                f"{item.get('ifname')}={item.get('address', 'no MAC')}"
                for item in actual_interfaces
                if item.get("ifname")
            )
            drift.append(
                f"NIC {expected_name}: expected MAC {expected_mac}, not found; actual interfaces: {actual or 'none'}"
            )
        else:
            actual_names = sorted({item.get("ifname") for item in matching_mac if item.get("ifname")})
            if expected_name not in actual_names:
                drift.append(
                    f"NIC expected {expected_name} (MAC {expected_mac}), found as {'/'.join(actual_names)}"
                )
            if len(actual_names) > 1:
                drift.append(f"NIC MAC {expected_mac} is present under multiple names: {', '.join(actual_names)}")

        named_interface = interfaces.get(expected_name)
        if named_interface and _normalize_mac(named_interface.get("address")) != expected_mac:
            drift.append(
                f"NIC {expected_name}: expected MAC {expected_mac}, actual MAC {named_interface.get('address', 'unknown')}"
            )

    bridge_details = _result_index(observed.get("bridge_details"), "name")
    ovs_checks = _result_index(observed.get("ovs_bridge_checks"), "name")
    linux_members = _result_index(observed.get("linux_bridge_members"), "name")
    ovs_members = _result_index(observed.get("ovs_bridge_members"), "name")

    for bridge in expected_bridges or []:
        name = bridge.get("name")
        if not name:
            unverified.append("bridge with no confirmed name cannot be checked")
            continue
        if name not in interfaces:
            drift.append(f"bridge {name}: expected bridge interface does not exist")

        expected_type = bridge.get("type")
        if expected_type not in ("linux", "ovs"):
            unverified.append(f"bridge {name}: type is unknown in host_vars; type comparison skipped")

        actual_type = _actual_bridge_type(name, ovs_checks.get(name), bridge_details.get(name))
        ports = bridge.get("ports")
        if actual_type is None:
            if expected_type in ("linux", "ovs") or ports is not None:
                drift.append(f"bridge {name}: unable to determine actual Linux bridge/OVS type")
            else:
                unverified.append(f"bridge {name}: actual type cannot be determined; member check skipped")
            continue
        if expected_type in ("linux", "ovs") and actual_type != expected_type:
            drift.append(f"bridge {name}: expected type {expected_type}, actual type {actual_type}")

        if ports is None:
            unverified.append(f"bridge {name}: physical member mapping is unknown in host_vars")
            continue

        member_result = (linux_members if actual_type == "linux" else ovs_members).get(name)
        members = _bridge_members(member_result, actual_type)
        if members is None:
            drift.append(f"bridge {name}: unable to read {actual_type} physical member ports")
            continue

        for port in ports:
            if port not in members:
                drift.append(f"bridge {name}: expected member {port} is absent from actual {expected_type} members")
            interface = interfaces.get(port)
            if interface is None:
                drift.append(f"bridge {name}: expected member interface {port} does not exist")
                continue
            flags = {str(flag).upper() for flag in interface.get("flags", [])}
            operstate = str(interface.get("operstate", "")).upper()
            if "UP" not in flags or operstate != "UP":
                drift.append(
                    f"bridge {name}: member {port} is not UP (flags={','.join(sorted(flags)) or 'none'}, operstate={operstate or 'unknown'})"
                )

    pinning_method = (expected_pinning or {}).get("method")
    expected_files = (expected_pinning or {}).get("files") or []
    manual_link_files = _result_index(observed.get("manual_link_files"), "path")

    if pinning_method == "manual-link":
        try:
            targets = pve_host_link_targets(expected_nics or [], expected_files, pinning_method)
        except (KeyError, TypeError, ValueError) as error:
            drift.append(f"manual .link expectation is invalid: {error}")
            targets = []
        for target in targets:
            result = manual_link_files.get(target["path"])
            if not result or result.get("rc", 0) != 0 or not result.get("content"):
                drift.append(f".link {target['path']}: expected file is missing or unreadable")
                continue
            try:
                content = base64.b64decode(result["content"]).decode("utf-8")
            except (TypeError, ValueError, UnicodeDecodeError):
                drift.append(f".link {target['path']}: file content is not valid UTF-8/base64")
                continue
            expected_content = _render_link_file(target["mac"], target["name"])
            if content != expected_content:
                drift.append(
                    f".link {target['path']}: content differs from expected MACAddress={target['mac']} Name={target['name']}"
                )
    elif pinning_method == "native":
        drift.extend(
            _native_link_drift(
                expected_nics or [],
                expected_files,
                observed.get("native_link_files"),
                observed.get("native_link_contents"),
            )
        )
    elif pinning_method == "none":
        if expected_files:
            drift.append("pinning method none has unexpected configured files in host_vars")
    else:
        drift.append(f"unsupported pve_host_pinning.method: {pinning_method!r}")

    if observed.get("reboot_required_marker"):
        drift.append("reboot pending: /var/run/reboot-required exists")

    running_kernel = _kernel_name(observed.get("running_kernel"))
    installed_kernels = [
        _kernel_name(kernel)
        for kernel in observed.get("installed_kernels", [])
        if _kernel_name(kernel)
    ]
    if not running_kernel:
        drift.append("reboot status unavailable: running kernel fact is missing")
    elif not installed_kernels:
        drift.append("reboot status unavailable: no installed kernel images were found under /boot")
    else:
        newest_kernel = max(installed_kernels, key=_version_key)
        if running_kernel != newest_kernel:
            drift.append(
                f"reboot pending: running kernel {running_kernel}, newest installed kernel {newest_kernel}"
            )

    failed_units = observed.get("failed_units", [])
    if observed.get("systemctl_rc", 0) not in (None, 0):
        drift.append(f"systemctl --failed command failed with rc={observed.get('systemctl_rc')}")
    if isinstance(failed_units, str):
        failed_units = failed_units.splitlines()
    failed_units = [
        str(unit).strip()
        for unit in failed_units or []
        if str(unit).strip() and "loaded units listed" not in str(unit).lower()
    ]
    if failed_units:
        drift.append("systemctl --failed reports: " + "; ".join(failed_units))

    actual_boot = observed.get("boot_facts") or {}
    for key in ("loader", "root_fs", "boot_on_lvm"):
        expected = (expected_boot or {}).get(key)
        if expected is None:
            unverified.append(f"boot {key}: expected value is unknown in host_vars")
            continue
        actual = actual_boot.get(key)
        if actual is None:
            drift.append(f"boot {key}: expected {expected}, actual fact unavailable")
        elif actual != expected:
            drift.append(f"boot {key}: expected {expected}, actual {actual}")

    return {"drift": drift, "unverified": unverified}


def pve_host_version_spread(host_states, hosts):
    """Summarize version differences without classifying them as drift."""
    reports = []
    for field, label in (("pve_version", "PVE version"), ("kernel", "kernel")):
        values = []
        for host in hosts:
            host_state = host_states.get(host) or {}
            state = host_state.get("pve_host_runtime", host_state)
            value = state.get(field)
            values.append((host, str(value).strip() if value else "unknown"))
        unique = {value for _, value in values}
        rendered = ", ".join(f"{host}={value}" for host, value in values)
        if "unknown" in unique:
            reports.append(f"{label} comparison (informational; unknown values present): {rendered}")
        elif len(unique) > 1:
            reports.append(f"{label} differs (informational only): {rendered}")
        else:
            reports.append(f"{label} (informational only): {rendered}")
    return reports


class FilterModule:
    """Expose helpers as Ansible filters."""

    def filters(self):
        return {
            "pve_host_link_targets": pve_host_link_targets,
            "pve_host_has_nic_mac": pve_host_has_nic_mac,
            "pve_host_state_drift": pve_host_state_drift,
            "pve_host_boot_facts": pve_host_boot_facts,
            "pve_host_version_spread": pve_host_version_spread,
        }
