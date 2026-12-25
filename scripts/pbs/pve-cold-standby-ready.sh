#!/bin/bash
# Read-only preflight for the pve1 cold-standby recovery node.
# Exit codes: 0=all checks PASS; 1=at least one check FAIL; 2=UNKNOWN exists and no check FAILs.
# Exit 64 indicates invalid arguments (usage error), not a check result.
# UNKNOWN is never treated as PASS. This script must not change files or host state.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "${script_dir}/../.." && pwd)"
host_vars="${PVE_READY_HOST_VARS:-${repo_root}/ansible/inventory/host_vars/pve1.yml}"
storage_config="${PVE_READY_STORAGE_CONFIG:-/etc/pve/storage.cfg}"
corosync_config="${PVE_READY_COROSYNC_CONFIG:-/etc/pve/corosync.conf}"
sys_class_net="${PVE_READY_SYS_CLASS_NET:-/sys/class/net}"
boot_dir="${PVE_READY_BOOT_DIR:-/boot}"
reboot_required="${PVE_READY_REBOOT_REQUIRED:-/var/run/reboot-required}"
pve0_target="${PVE_READY_PVE0_TARGET:-pve0}"

usage() {
  printf '%s\n' \
    'Usage: pve-cold-standby-ready.sh [--host-vars FILE] [--storage-config FILE]' \
    '       [--corosync-config FILE]' \
    '       [--sys-class-net DIR] [--boot-dir DIR] [--reboot-required FILE]' \
    '       [--pve0-target SSH_HOST]'
  printf '%s\n' 'All checks are read-only. Configuration paths default to this checkout and the PVE host paths.'
}

while [[ "$#" -gt 0 ]]; do
  case "$1" in
    --host-vars)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 64; }
      host_vars="$2"
      shift 2
      ;;
    --storage-config)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 64; }
      storage_config="$2"
      shift 2
      ;;
    --corosync-config)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 64; }
      corosync_config="$2"
      shift 2
      ;;
    --sys-class-net)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 64; }
      sys_class_net="$2"
      shift 2
      ;;
    --boot-dir)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 64; }
      boot_dir="$2"
      shift 2
      ;;
    --reboot-required)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 64; }
      reboot_required="$2"
      shift 2
      ;;
    --pve0-target)
      [[ "$#" -ge 2 ]] || { usage >&2; exit 64; }
      pve0_target="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'Unknown argument: %s\n' "$1" >&2
      usage >&2
      exit 64
      ;;
  esac
done

fail_count=0
unknown_count=0

report() {
  local status="$1"
  shift
  printf '%s | %s\n' "${status}" "$*"
  case "${status}" in
    FAIL) fail_count=$((fail_count + 1)) ;;
    UNKNOWN) unknown_count=$((unknown_count + 1)) ;;
  esac
}

trim_awk_value() {
  awk -F: -v wanted="$2" '
    {
      key = $1
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", key)
      if (key == wanted) {
        value = $2
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", value)
        print value
        exit
      }
    }
  ' <<<"$1"
}

parse_bridge_expectations() {
  awk '
    function trim(value) {
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      return value
    }
    function field_value(line) {
      sub(/^[^:]*:[[:space:]]*/, "", line)
      sub(/[[:space:]]+#.*/, "", line)
      return trim(line)
    }
    function list_item(line) {
      sub(/^[[:space:]]*-[[:space:]]*/, "", line)
      sub(/[[:space:]]+#.*/, "", line)
      return trim(line)
    }
    function emit_bridge() {
      if (!active) return
      if (bridge_name == "" || bridge_type == "" || ports_mode == "") {
        invalid = 1
        active = 0
        return
      }
      if (bridge_name !~ /^[[:alnum:]_.-]+$/ ||
          (bridge_type != "linux" && bridge_type != "ovs" && bridge_type != "null") ||
          (ports_mode != "null" && ports_mode != "list" && ports_mode != "empty")) {
        invalid = 1
        active = 0
        return
      }
      if (ports_mode == "null") ports_value = "null"
      printf "%s\t%s\t%s\n", bridge_name, bridge_type, ports_value
      found++
      active = 0
    }
    /^[^[:space:]#][^:]*:/ {
      emit_bridge()
      section = $0
      sub(/:.*/, "", section)
      in_bridges = (section == "pve_host_bridges")
      next
    }
    !in_bridges { next }
    /^  - name:/ {
      emit_bridge()
      active = 1
      bridge_name = field_value($0)
      bridge_type = ""
      ports_mode = ""
      ports_value = ""
      next
    }
    !active { next }
    /^    type:/ {
      bridge_type = field_value($0)
      next
    }
    /^    ports:/ {
      value = field_value($0)
      if (value == "null") ports_mode = "null"
      else if (value == "[]") ports_mode = "empty"
      else if (value == "") ports_mode = "list"
      else invalid = 1
      next
    }
    /^      - / {
      if (ports_mode != "list") {
        invalid = 1
        next
      }
      value = list_item($0)
      if (value !~ /^[[:alnum:]_.-]+$/) invalid = 1
      if (ports_value != "") ports_value = ports_value ","
      ports_value = ports_value value
      next
    }
    END {
      emit_bridge()
      if (found == 0 || invalid) exit 2
    }
  ' "$1"
}

parse_storage_expectations() {
  awk '
    function trim(value) {
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      return value
    }
    function emit_storage() {
      if (!active) return
      if (storage_type !~ /^[[:alnum:]_-]+$/ || storage_id !~ /^[[:alnum:]_-]+$/ || nodes == "") {
        invalid = 1
        active = 0
        return
      }
      printf "%s\t%s\t%s\n", storage_id, storage_type, nodes
      found++
      active = 0
    }
    /^[[:alpha:]][[:alnum:]_-]*:[[:space:]]+[^[:space:]]+[[:space:]]*$/ {
      emit_storage()
      header = $0
      sub(/[[:space:]]+#.*/, "", header)
      colon = index(header, ":")
      storage_type = substr(header, 1, colon - 1)
      storage_id = trim(substr(header, colon + 1))
      nodes = "*"
      active = 1
      next
    }
    active && /^[[:space:]]+nodes[[:space:]]+/ {
      nodes = $0
      sub(/^[[:space:]]+nodes[[:space:]]+/, "", nodes)
      sub(/[[:space:]]+#.*/, "", nodes)
      gsub(/,/, " ", nodes)
      nodes = trim(nodes)
      next
    }
    END {
      emit_storage()
      if (found == 0 || invalid) exit 2
    }
  ' "$1"
}

parse_qdevice_host() {
  awk '
    function trim(value) {
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      return value
    }
    {
      line = $0
      sub(/[[:space:]]*#.*/, "", line)
      if (line ~ /^[[:space:]]*device[[:space:]]*[{][[:space:]]*$/) {
        device_depth = depth + 1
      }
      if (device_depth && depth >= device_depth &&
          line ~ /^[[:space:]]*net[[:space:]]*[{][[:space:]]*$/) {
        net_depth = depth + 1
      }
      if (net_depth && depth >= net_depth && line ~ /^[[:space:]]*host[[:space:]]*:/) {
        host = line
        sub(/^[^:]*:[[:space:]]*/, "", host)
        hosts++
      }
      open_count = gsub(/[{]/, "{", line)
      close_count = gsub(/[}]/, "}", line)
      depth += open_count - close_count
      if (net_depth && depth < net_depth) net_depth = 0
      if (device_depth && depth < device_depth) {
        device_depth = 0
        net_depth = 0
      }
    }
    END {
      if (hosts != 1) exit 2
      print trim(host)
    }
  ' "$1"
}

node_is_allowed() {
  local nodes="$1"
  local node="$2"
  [[ "${nodes}" == '*' ]] && return 0
  case " ${nodes} " in
    *" ${node} "*) return 0 ;;
    *) return 1 ;;
  esac
}

bridge_members() {
  local bridge_name="$1"
  local bridge_type="$2"
  local raw_members
  if [[ "${bridge_type}" == 'ovs' ]]; then
    if ! command -v ovs-vsctl >/dev/null 2>&1; then
      return 2
    fi
    if ! ovs-vsctl br-exists "${bridge_name}" >/dev/null 2>&1; then
      return 1
    fi
    raw_members="$(ovs-vsctl list-ports "${bridge_name}" 2>/dev/null)" || return 2
    printf '%s\n' "${raw_members}"
    return 0
  fi

  if ! command -v bridge >/dev/null 2>&1; then
    return 2
  fi
  raw_members="$(bridge link show master "${bridge_name}" 2>/dev/null)" || return 2
  printf '%s\n' "${raw_members}" | awk '
    NF >= 2 {
      name = $2
      sub(/:$/, "", name)
      print name
    }
  '
}

check_bridges() {
  local bridge_data bridge_name configured_type actual_type ports port
  local member_output member_names members member
  local link_output flags carrier_file carrier_value
  local bridge_rc port_expected_count

  if [[ ! -r "${host_vars}" ]]; then
    report UNKNOWN "network bridges: C1 host_vars file is not readable: ${host_vars}"
    return
  fi
  if ! bridge_data="$(parse_bridge_expectations "${host_vars}")"; then
    report UNKNOWN 'network bridges: cannot parse the frozen pve_host_bridges YAML structure'
    return
  fi

  while IFS=$'\t' read -r bridge_name configured_type ports; do
    [[ -n "${bridge_name}" ]] || continue
    if ! link_output="$(ip -o link show dev "${bridge_name}" 2>/dev/null)"; then
      report FAIL "bridge ${bridge_name}: expected bridge from C1 host_vars is missing"
      continue
    fi

    actual_type="${configured_type}"
    if [[ "${actual_type}" == 'null' ]]; then
      if [[ -d "${sys_class_net}/${bridge_name}/bridge" ]]; then
        actual_type='linux'
      elif command -v ovs-vsctl >/dev/null 2>&1 && ovs-vsctl br-exists "${bridge_name}" >/dev/null 2>&1; then
        actual_type='ovs'
      else
        report UNKNOWN "bridge ${bridge_name}: C1 type is null and live Linux/OVS type could not be determined"
        continue
      fi
    elif [[ "${actual_type}" == 'linux' ]]; then
      if [[ ! -d "${sys_class_net}/${bridge_name}/bridge" ]]; then
        report FAIL "bridge ${bridge_name}: expected Linux bridge, but sysfs does not identify it as a Linux bridge"
        continue
      fi
    elif [[ "${actual_type}" == 'ovs' ]]; then
      if ! command -v ovs-vsctl >/dev/null 2>&1; then
        report UNKNOWN "bridge ${bridge_name}: ovs-vsctl is unavailable for the expected OVS bridge"
        continue
      fi
      if ! ovs-vsctl br-exists "${bridge_name}" >/dev/null 2>&1; then
        report FAIL "bridge ${bridge_name}: expected OVS bridge does not exist"
        continue
      fi
    fi

    if [[ "${ports}" == 'null' ]]; then
      report UNKNOWN "bridge ${bridge_name} (${actual_type}): C1 host_vars has unknown physical ports"
      continue
    fi

    if member_output="$(bridge_members "${bridge_name}" "${actual_type}")"; then
      bridge_rc=0
    else
      bridge_rc=$?
    fi
    if [[ "${bridge_rc}" -eq 1 ]]; then
      report FAIL "bridge ${bridge_name} (${actual_type}): expected bridge is not present in its configured implementation"
      continue
    elif [[ "${bridge_rc}" -ne 0 ]]; then
      report UNKNOWN "bridge ${bridge_name} (${actual_type}): read-only member query failed"
      continue
    fi
    if [[ "${actual_type}" == 'ovs' ]]; then
      member_names="${member_output}"
    else
      member_names="${member_output}"
    fi
    members=' '
    while IFS= read -r member; do
      [[ -n "${member}" ]] && members+="${member} "
    done <<<"${member_names}"

    if [[ -z "${ports}" ]]; then
      report PASS "bridge ${bridge_name} (${actual_type}): C1 host_vars declares no physical member ports"
      continue
    fi

    port_expected_count=0
    IFS=',' read -r -a expected_ports <<<"${ports}"
    for port in "${expected_ports[@]}"; do
      [[ -n "${port}" ]] || continue
      port_expected_count=$((port_expected_count + 1))
      if ! link_output="$(ip -o link show dev "${port}" 2>/dev/null)"; then
        member_names="${members# }"
        member_names="${member_names% }"
        [[ -n "${member_names}" ]] || member_names='none'
        report FAIL "bridge ${bridge_name} (${actual_type}): expected physical port ${port} is missing; actual member(s): ${member_names}"
        continue
      fi
      if [[ " ${members} " != *" ${port} "* ]]; then
        member_names="${members# }"
        member_names="${member_names% }"
        [[ -n "${member_names}" ]] || member_names='none'
        report FAIL "bridge ${bridge_name} (${actual_type}): expected physical port ${port} is not a member; actual member(s): ${member_names}"
        continue
      fi

      flags="${link_output#*<}"
      if [[ "${flags}" == "${link_output}" || "${flags}" != *'>'* ]]; then
        report UNKNOWN "bridge ${bridge_name}: cannot determine administrative UP state for physical port ${port}"
        continue
      fi
      flags="${flags%%>*}"
      case ",${flags}," in
        *,UP,*) ;;
        *) report FAIL "bridge ${bridge_name}: physical port ${port} is administratively DOWN"; continue ;;
      esac

      carrier_file="${sys_class_net}/${port}/carrier"
      if [[ ! -r "${carrier_file}" ]] || ! IFS= read -r carrier_value <"${carrier_file}"; then
        report UNKNOWN "bridge ${bridge_name}: carrier state for physical port ${port} is not readable"
        continue
      fi
      case "${carrier_value}" in
        1) report PASS "bridge ${bridge_name} (${actual_type}): expected physical port ${port} is a member, UP, carrier=1" ;;
        0) report FAIL "bridge ${bridge_name}: expected physical port ${port} is a member but carrier=0 (link DOWN)" ;;
        *) report UNKNOWN "bridge ${bridge_name}: unexpected carrier value for physical port ${port}: ${carrier_value}" ;;
      esac
    done
    if [[ "${port_expected_count}" -eq 0 ]]; then
      report UNKNOWN "bridge ${bridge_name}: physical port list in C1 host_vars is malformed"
    fi
  done <<<"${bridge_data}"
}

check_storage() {
  local storage_data storage_status_output storage_query_ok
  local storage_id storage_type nodes status
  local eligible_count pbs_eligible_count

  if [[ ! -r "${storage_config}" ]]; then
    report UNKNOWN "storage: shared storage.cfg is not readable: ${storage_config}"
    return
  fi
  if ! storage_data="$(parse_storage_expectations "${storage_config}")"; then
    report UNKNOWN 'storage: cannot parse storage IDs and nodes limits from storage.cfg'
    return
  fi

  if storage_status_output="$(pvesm status 2>/dev/null)"; then
    storage_query_ok=1
  else
    storage_query_ok=0
  fi

  eligible_count=0
  pbs_eligible_count=0
  while IFS=$'\t' read -r storage_id storage_type nodes; do
    [[ -n "${storage_id}" ]] || continue
    if ! node_is_allowed "${nodes}" 'pve1'; then
      report UNKNOWN "storage ${storage_id}: nodes=${nodes} excludes pve1; manually confirm recovery target storage mapping"
      continue
    fi
    eligible_count=$((eligible_count + 1))
    if [[ "${storage_type}" == 'pbs' ]]; then
      pbs_eligible_count=$((pbs_eligible_count + 1))
    fi

    if [[ "${storage_query_ok}" -ne 1 ]]; then
      report UNKNOWN "storage ${storage_id}: pvesm status query failed"
    else
      if status="$(printf '%s\n' "${storage_status_output}" | awk -v wanted="${storage_id}" '
        $1 == wanted { print tolower($3); found = 1; exit }
        END { if (!found) exit 1 }
      ')"; then
        if [[ "${status}" == 'active' ]]; then
          report PASS "storage ${storage_id}: nodes permits pve1 and pvesm reports active"
        else
          report FAIL "storage ${storage_id}: nodes permits pve1 but pvesm status is ${status}"
        fi
      else
        report FAIL "storage ${storage_id}: nodes permits pve1 but it is missing from pvesm status"
      fi
    fi

    if [[ "${storage_type}" == 'pbs' ]]; then
      if pvesm list "${storage_id}" --content backup >/dev/null 2>&1; then
        report PASS "PBS storage ${storage_id}: read-only backup listing succeeded"
      else
        report FAIL "PBS storage ${storage_id}: read-only backup listing failed"
      fi
    fi
  done <<<"${storage_data}"

  if [[ "${eligible_count}" -eq 0 ]]; then
    report FAIL 'storage: no configured storage is permitted for pve1 by nodes limits'
  fi
  if [[ "${pbs_eligible_count}" -eq 0 ]]; then
    report FAIL 'PBS: no PBS storage is permitted for pve1 by storage.cfg nodes limits'
  fi
}

check_quorum() {
  local vote_output expected_votes total_votes quorum quorum_raw quorate quorate_normalized flags
  if ! vote_output="$(pvecm status 2>/dev/null)"; then
    report UNKNOWN 'corosync votes: pvecm status read-only query failed'
    return
  fi
  expected_votes="$(trim_awk_value "${vote_output}" 'Expected votes')"
  total_votes="$(trim_awk_value "${vote_output}" 'Total votes')"
  quorum_raw="$(trim_awk_value "${vote_output}" 'Quorum')"
  quorum="${quorum_raw%%[!0-9]*}"
  quorate="$(trim_awk_value "${vote_output}" 'Quorate')"
  if [[ -z "${quorate}" ]]; then
    flags="$(trim_awk_value "${vote_output}" 'Flags')"
    if [[ -n "${flags}" ]]; then
      case " ${flags} " in
        *' Quorate '*) quorate='Yes' ;;
        *) quorate='No' ;;
      esac
    fi
  fi
  if [[ ! "${expected_votes}" =~ ^[0-9]+$ || ! "${total_votes}" =~ ^[0-9]+$ ||
        ! "${quorum}" =~ ^[0-9]+$ || -z "${quorate}" ]]; then
    report UNKNOWN 'corosync votes: pvecm status did not contain all expected vote fields'
    return
  fi
  quorate_normalized="$(printf '%s' "${quorate}" | tr '[:upper:]' '[:lower:]')"
  if [[ "${expected_votes}" -ne 3 || "${quorum}" -ne 2 || "${total_votes}" -lt "${quorum}" ||
        "${quorate_normalized}" != 'yes' ]]; then
    report FAIL "corosync votes: current=${total_votes}, expected=${expected_votes}, quorum=${quorum}, Quorate=${quorate}; expected votes=3, quorum=2, current votes>=quorum and Quorate=Yes"
    return
  fi
  report PASS "corosync votes: current=${total_votes}, expected=${expected_votes}, quorum=${quorum}, Quorate=${quorate}"
}

check_qdevice() {
  local qdevice_output connected configured_qnetd_host
  if [[ ! -r "${corosync_config}" ]]; then
    report UNKNOWN "QDevice target: shared corosync config is not readable: ${corosync_config}"
  elif ! configured_qnetd_host="$(parse_qdevice_host "${corosync_config}")"; then
    report UNKNOWN 'QDevice target: cannot parse exactly one host from the corosync device net block'
  elif [[ "${configured_qnetd_host}" != '192.168.1.53' ]]; then
    report FAIL "QDevice target: configured qnetd host is ${configured_qnetd_host}, expected 192.168.1.53"
  else
    report PASS 'QDevice target: shared corosync config points to qnetd 192.168.1.53'
  fi

  if ! qdevice_output="$(corosync-qdevice-tool -s -v 2>/dev/null)"; then
    report UNKNOWN 'QDevice: read-only corosync-qdevice-tool query failed'
    return
  fi
  connected="$(printf '%s\n' "${qdevice_output}" | awk '
    {
      line = tolower($0)
      if (line ~ /^[[:space:]]*disconnected([[:space:]]|$)/ ||
          line ~ /^[[:space:]]*(qdevice[[:space:]]+)?(state|status)[[:space:]]*:[[:space:]]*disconnected([[:space:]]|$)/ ||
          line ~ /not connected/ ||
          line ~ /^[[:space:]]*connected[[:space:]]*:[[:space:]]*no[[:space:]]*$/) {
        print "no"
        exit
      }
      if (line ~ /^[[:space:]]*connected[[:space:]]*:[[:space:]]*yes[[:space:]]*$/ ||
          line ~ /^[[:space:]]*connected[[:space:]]*$/ ||
          line ~ /^[[:space:]]*(qdevice[[:space:]]+)?(state|status)[[:space:]]*:[[:space:]]*connected([[:space:]]|$)/) {
        print "yes"
        exit
      }
    }
  ')"
  case "${connected}" in
    yes) report PASS 'QDevice: connected to its configured qnetd witness' ;;
    no) report FAIL 'QDevice: not connected to its configured qnetd witness' ;;
    *) report UNKNOWN 'QDevice: status output does not identify a connected/disconnected state' ;;
  esac
}

check_pve0_drift() {
  local local_version local_kernel remote_output remote_version remote_kernel
  if ! local_version="$(pveversion 2>/dev/null)"; then
    report UNKNOWN 'pve0 version/kernel comparison: local pveversion query failed'
    return
  fi
  if ! local_kernel="$(uname -r 2>/dev/null)"; then
    report UNKNOWN 'pve0 version/kernel comparison: local uname query failed'
    return
  fi
  if ! remote_output="$(ssh -o BatchMode=yes -o ConnectTimeout=5 \
    -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ControlMaster=no \
    -o ControlPath=none "${pve0_target}" 'pveversion && uname -r' 2>/dev/null)"; then
    report UNKNOWN 'pve0 version/kernel comparison: 未知：pve0 不可达或只读 SSH 查询失败'
    return
  fi
  if [[ "${remote_output}" != *$'\n'* ]]; then
    report UNKNOWN 'pve0 version/kernel comparison: pve0 returned incomplete pveversion/uname data'
    return
  fi
  remote_version="${remote_output%%$'\n'*}"
  remote_kernel="${remote_output#*$'\n'}"
  remote_kernel="${remote_kernel%%$'\n'*}"
  if [[ -z "${remote_version}" || -z "${remote_kernel}" ]]; then
    report UNKNOWN 'pve0 version/kernel comparison: pve0 returned incomplete pveversion/uname data'
  elif [[ "${local_version}" == "${remote_version}" && "${local_kernel}" == "${remote_kernel}" ]]; then
    report PASS "pveversion/kernel match pve0: pveversion=${local_version}; kernel=${local_kernel}"
  else
    report FAIL "pveversion/kernel differ from pve0: pve1=${local_version} kernel=${local_kernel}; pve0=${remote_version} kernel=${remote_kernel}"
  fi
}

check_reboot_required() {
  local marker_present current_kernel kernel_images latest_kernel installed_kernels image version
  marker_present=0
  if [[ -e "${reboot_required}" ]]; then
    marker_present=1
  fi

  if ! current_kernel="$(uname -r 2>/dev/null)"; then
    if [[ "${marker_present}" -eq 1 ]]; then
      report FAIL "reboot: ${reboot_required} exists; current kernel could not be queried"
    else
      report UNKNOWN 'reboot: running kernel could not be queried'
    fi
    return
  fi
  if [[ ! -d "${boot_dir}" ]]; then
    if [[ "${marker_present}" -eq 1 ]]; then
      report FAIL "reboot: ${reboot_required} exists; installed kernels could not be read from ${boot_dir}"
    else
      report UNKNOWN "reboot: boot directory is not readable: ${boot_dir}"
    fi
    return
  fi

  shopt -s nullglob
  kernel_images=("${boot_dir}"/vmlinuz-*)
  shopt -u nullglob
  if [[ "${#kernel_images[@]}" -eq 0 ]]; then
    if [[ "${marker_present}" -eq 1 ]]; then
      report FAIL "reboot: ${reboot_required} exists; no installed vmlinuz-* images found in ${boot_dir}"
    else
      report UNKNOWN "reboot: no installed vmlinuz-* images found in ${boot_dir}"
    fi
    return
  fi

  installed_kernels=''
  for image in "${kernel_images[@]}"; do
    version="${image##*/vmlinuz-}"
    installed_kernels+="${version}"$'\n'
  done
  if ! latest_kernel="$(printf '%s' "${installed_kernels}" | sort -V | tail -n 1)" || [[ -z "${latest_kernel}" ]]; then
    if [[ "${marker_present}" -eq 1 ]]; then
      report FAIL "reboot: ${reboot_required} exists; latest installed kernel could not be determined"
    else
      report UNKNOWN 'reboot: latest installed kernel could not be determined'
    fi
    return
  fi

  if [[ "${marker_present}" -eq 1 || "${current_kernel}" != "${latest_kernel}" ]]; then
    if [[ "${marker_present}" -eq 1 ]]; then
      report FAIL "reboot pending: ${reboot_required} exists; running=${current_kernel}; latest installed=${latest_kernel}"
    else
      report FAIL "reboot pending: running kernel=${current_kernel}; installed latest kernel=${latest_kernel}"
    fi
  else
    report PASS "reboot: no reboot-required marker; running kernel=${current_kernel} matches installed latest kernel=${latest_kernel}"
  fi
}

check_bridges
check_storage
check_quorum
check_qdevice
check_pve0_drift
check_reboot_required

if [[ "${fail_count}" -gt 0 ]]; then
  exit 1
fi
if [[ "${unknown_count}" -gt 0 ]]; then
  exit 2
fi
exit 0
