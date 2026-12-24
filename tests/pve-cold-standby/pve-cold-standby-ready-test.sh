#!/bin/bash
# Offline contract tests for the pve1 cold-standby readiness check.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
script="${repo_root}/scripts/pbs/pve-cold-standby-ready.sh"
if [[ ! -f "${script}" ]]; then
  printf 'FAIL: readiness script is missing: %s\n' "${script}" >&2
  exit 1
fi

fixture_parent="${PVE_READY_TEST_SCRATCH:-}"
if [[ -z "${fixture_parent}" && -n "${HERMES_HOME:-}" ]]; then
  fixture_parent="${HERMES_HOME}/cache/scratch"
fi
if [[ -z "${fixture_parent}" ]]; then
  fixture_parent="${TMPDIR:-}"
fi
if [[ -z "${fixture_parent}" || ! -d "${fixture_parent}" ]]; then
  printf 'Set PVE_READY_TEST_SCRATCH to an existing temporary directory.\n' >&2
  exit 1
fi
fixture_root="$(mktemp -d "${fixture_parent}/pve-cold-standby-test.XXXXXXXX")"
input_root="${fixture_root}/inputs"
log_root="${fixture_root}/logs"
bin_dir="${fixture_root}/bin"
readonly_dir="${fixture_root}/readonly"
mkdir -p "${input_root}/sys/class/net/eno1" \
  "${input_root}/sys/class/net/enp1s0" \
  "${input_root}/sys/class/net/vmbr0/bridge" \
  "${input_root}/sys/class/net/vmbr1/bridge" \
  "${input_root}/sys/class/net/vmbr2/bridge" \
  "${input_root}/boot" "${log_root}" "${bin_dir}" "${readonly_dir}"

host_vars="${input_root}/pve1.yml"
storage_config="${input_root}/storage.cfg"
corosync_config="${input_root}/corosync.conf"
printf '1\n' >"${input_root}/sys/class/net/eno1/carrier"
printf '1\n' >"${input_root}/sys/class/net/enp1s0/carrier"
printf 'kernel fixture\n' >"${input_root}/boot/vmlinuz-7.0.14-32-pve"
printf 'kernel fixture\n' >"${input_root}/boot/vmlinuz-7.0.14-34-pve"
cp "${repo_root}/ansible/inventory/host_vars/pve1.yml" "${host_vars}"
cat >"${storage_config}" <<'CFG'
dir: local
    path /var/lib/vz
    content iso,vztmpl,backup
    nodes pve0,pve1
pbs: pbs-backup
    server 192.0.2.20
    datastore fixture
    content backup
    nodes pve0,pve1
CFG

cat >"${bin_dir}/fixture-command" <<'FAKE'
#!/bin/bash
set -euo pipefail
tool="${0##*/}"
log_invocation() {
  local log_file="$1"
  shift
  local logged_arguments=''
  if [[ "$#" -gt 0 ]]; then
    printf -v logged_arguments '%q ' "$@"
  fi
  printf '%s\t%s\n' "${tool}" "${logged_arguments}" >>"${log_file}"
}
log_invocation "${PVE_TEST_CALLS}" "$@"
unsafe() {
  log_invocation "${PVE_TEST_WRITE_ATTEMPTS}" "$@"
  exit 99
}
case "${tool}" in
  ip)
    [[ "$#" -eq 5 && "$1" == '-o' && "$2" == 'link' && "$3" == 'show' && "$4" == 'dev' ]] || unsafe "$@"
    if [[ "${PVE_TEST_MISSING_PORT:-}" == "$5" ]]; then
      exit 1
    fi
    if [[ "${PVE_TEST_ADMIN_DOWN_PORT:-}" == "$5" ]]; then
      printf '2: %s: <BROADCAST,MULTICAST> mtu 1500 state DOWN mode DEFAULT group default qlen 1000\n' "$5"
    else
      printf '2: %s: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 state UP mode DEFAULT group default qlen 1000\n' "$5"
    fi
    ;;
  bridge)
    [[ "$#" -eq 4 && "$1" == 'link' && "$2" == 'show' && "$3" == 'master' ]] || unsafe "$@"
    case "$4" in
      vmbr2) exit 0 ;;
      vmbr0) printf '2: eno1 state forwarding priority 32 cost 2\n' ;;
      vmbr1) printf '3: %s state forwarding priority 32 cost 2\n' "${PVE_TEST_ACTUAL_PORT:-enp1s0}" ;;
      *) exit 1 ;;
    esac
    ;;
  ovs-vsctl)
    case "${1:-}" in
      br-exists)
        [[ "$#" -eq 2 ]] || unsafe "$@"
        case " ${PVE_TEST_OVS_BRIDGES:-} " in *" $2 "*) exit 0 ;; *) exit 1 ;; esac
        ;;
      list-ports)
        [[ "$#" -eq 2 ]] || unsafe "$@"
        case " ${PVE_TEST_OVS_BRIDGES:-} " in
          *" $2 "*) printf '%s\n' "${PVE_TEST_OVS_PORT:-enp1s0}" ;;
          *) exit 1 ;;
        esac
        ;;
      *) unsafe "$@" ;;
    esac
    ;;
  pvesm)
    case "${1:-}" in
      status)
        if [[ "${PVE_TEST_PBS_INACTIVE:-0}" == '1' ]]; then
          printf 'Name Type Status Total Used Available %%\nlocal dir active 1000 100 900 10%%\npbs-backup pbs inactive 1000 100 900 10%%\n'
        else
          printf 'Name Type Status Total Used Available %%\nlocal dir active 1000 100 900 10%%\npbs-backup pbs active 1000 100 900 10%%\n'
        fi
        ;;
      list)
        [[ "$#" -eq 4 && "$2" == 'pbs-backup' && "$3" == '--content' && "$4" == 'backup' ]] || unsafe "$@"
        if [[ "${PVE_TEST_PBS_UNREADABLE:-0}" == '1' ]]; then
          printf 'fixture: PBS storage is not readable\n' >&2
          exit 1
        fi
        printf 'Volid Format Type Size\npbs-backup:fixture/vm/100/2026-12-17T00:00:00Z pbs-vm backup 1024\n'
        ;;
      *) unsafe "$@" ;;
    esac
    ;;
  pvecm)
    [[ "$#" -eq 1 && "$1" == 'status' ]] || unsafe "$@"
    case "${PVE_TEST_QUORATE_FORMAT:-field}" in
      flags)
        printf 'Expected votes: 3\nTotal votes: %s\nQuorum: 2\nFlags: Quorate Qdevice\n' "${PVE_TEST_TOTAL_VOTES:-2}"
        ;;
      real-not-quorate)
        printf '%s\n' \
          'Cluster information' \
          '-------------------' \
          'Name: fixture-cluster' \
          'Config Version: 7' \
          'Transport: knet' \
          'Secure auth: on' \
          '' \
          'Quorum information' \
          '------------------' \
          'Date: fixture' \
          'Quorum provider: corosync_votequorum' \
          'Nodes: 1' \
          'Node ID: 1' \
          'Ring ID: 1.1' \
          'Quorate: No' \
          '' \
          'Votequorum information' \
          '----------------------' \
          'Expected votes: 3' \
          'Highest expected: 3' \
          'Total votes: 1' \
          'Quorum: 2 Activity blocked' \
          'Flags: 2Node Qdevice'
        ;;
      *)
        printf 'Expected votes: 3\nTotal votes: %s\nQuorum: 2\nQuorate: %s\n' \
          "${PVE_TEST_TOTAL_VOTES:-2}" "${PVE_TEST_QUORATE:-Yes}"
        ;;
    esac
    ;;
  sort)
    [[ "$#" -eq 1 && "$1" == '-V' ]] || unsafe "$@"
    python3 -c 'import re, sys; values = sys.stdin.read().splitlines(); key = lambda value: [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value)]; print("\n".join(sorted(values, key=key)))'
    ;;
  pveversion)
    [[ "$#" -eq 0 ]] || unsafe "$@"
    printf '%s\n' "${PVE_TEST_LOCAL_VERSION:-pve-manager/9.3.1/fixture}"
    ;;
  uname)
    [[ "$#" -eq 1 && "$1" == '-r' ]] || unsafe "$@"
    printf '%s\n' "${PVE_TEST_LOCAL_KERNEL:-7.0.14-34-pve}"
    ;;
  corosync-qdevice-tool)
    [[ "$#" -eq 2 && "$1" == '-s' && "$2" == '-v' ]] || unsafe "$@"
    if [[ "${PVE_TEST_QDEVICE_CONNECTED:-Yes}" == 'Yes' ]]; then
      printf 'Connected\nTLS active: Yes (client certificate sent)\n'
    else
      printf 'Disconnected\nTLS active: No\n'
    fi
    ;;
  ssh)
    found_target=0
    for arg in "$@"; do
      [[ "$arg" != 'pve0' ]] || found_target=1
    done
    [[ "${found_target}" -eq 1 && "${!#}" == 'pveversion && uname -r' ]] || unsafe "$@"
    if [[ "${PVE_TEST_PVE0_UNREACHABLE:-0}" == '1' ]]; then
      exit 255
    fi
    printf '%s\n%s\n' \
      "${PVE_TEST_REMOTE_VERSION:-pve-manager/9.3.1/fixture}" \
      "${PVE_TEST_REMOTE_KERNEL:-7.0.14-34-pve}"
    ;;
  *)
    unsafe "$@"
    ;;
esac
FAKE
chmod +x "${bin_dir}/fixture-command"
for tool in ip bridge ovs-vsctl pvesm pvecm pveversion uname sort corosync-qdevice-tool ssh \
  apt apt-get dpkg systemctl ifup ifdown shutdown poweroff reboot mount umount \
  rm mv cp install tee touch ln mkdir chmod chown truncate dd ifreload nmcli \
  qm pct vzdump pvesh proxmox-backup-client ha-manager pvenode sed pveum \
  ansible-playbook terraform; do
  ln -s fixture-command "${bin_dir}/${tool}"
done

cat >"${readonly_dir}/readonly-command" <<'READONLY'
#!/bin/bash
set -euo pipefail
tool="${0##*/}"
case "${tool}" in
  awk) real_tool="${PVE_TEST_REAL_AWK}" ;;
  tr) real_tool="${PVE_TEST_REAL_TR}" ;;
  tail) real_tool="${PVE_TEST_REAL_TAIL}" ;;
  dirname) real_tool="${PVE_TEST_REAL_DIRNAME}" ;;
  python3) real_tool="${PVE_TEST_REAL_PYTHON}" ;;
  *) exit 99 ;;
esac
local_arguments=''
if [[ "$#" -gt 0 ]]; then
  printf -v local_arguments '%q ' "$@"
fi
printf '%s\t%s\n' "${tool}" "${local_arguments}" >>"${PVE_TEST_CALLS}"
exec "${real_tool}" "$@"
READONLY
chmod +x "${readonly_dir}/readonly-command"
for tool in awk tr tail dirname python3; do
  ln -s readonly-command "${readonly_dir}/${tool}"
done
PVE_TEST_REAL_AWK="$(command -v awk)"
PVE_TEST_REAL_TR="$(command -v tr)"
PVE_TEST_REAL_TAIL="$(command -v tail)"
PVE_TEST_REAL_DIRNAME="$(command -v dirname)"
PVE_TEST_REAL_PYTHON="$(command -v python3)"
export PVE_TEST_REAL_AWK PVE_TEST_REAL_TR PVE_TEST_REAL_TAIL PVE_TEST_REAL_DIRNAME PVE_TEST_REAL_PYTHON

ovs_host_vars="${input_root}/pve0.yml"
cp "${repo_root}/ansible/inventory/host_vars/pve0.yml" "${ovs_host_vars}"

export PVE_TEST_CALLS="${log_root}/calls.log"
export PVE_TEST_WRITE_ATTEMPTS="${log_root}/write-attempts.log"
: >"${PVE_TEST_CALLS}"

snapshot_inputs() {
  find "${input_root}" -type f -exec shasum -a 256 {} \; | sort
}

write_corosync_fixture() {
  cat >"${corosync_config}" <<CFG
quorum {
    device {
        model: net
        net {
            host: ${PVE_TEST_QNETD_HOST}
            port: 5403
            tls: on
        }
    }
}
CFG
}

assert_contains() {
  local haystack="$1"
  local needle="$2"
  if [[ "${haystack}" != *"${needle}"* ]]; then
    printf 'FAIL: expected output to contain: %s\n--- output ---\n%s\n' "${needle}" "${haystack}" >&2
    exit 1
  fi
}

assert_no_write_attempts() {
  if [[ -e "${PVE_TEST_WRITE_ATTEMPTS}" ]]; then
    printf 'FAIL: readiness script attempted a write command:\n' >&2
    printf '%s\n' "$(<"${PVE_TEST_WRITE_ATTEMPTS}")" >&2
    exit 1
  fi
}

assert_calls_allowlisted() {
  local tool arguments
  while IFS=$'\t' read -r tool arguments; do
    case "${tool}" in
      awk|bridge|corosync-qdevice-tool|dirname|ip|ovs-vsctl|pvecm|pvesm|pveversion|python3|sort|ssh|tail|tr|uname) ;;
      *)
        printf 'FAIL: command call is not on the read-only allowlist: %s %s\n' "${tool}" "${arguments}" >&2
        exit 1
        ;;
    esac
  done <"${PVE_TEST_CALLS}"
}

run_case() {
  local name="$1"
  local expected_rc="$2"
  local expected_text="$3"
  local marker="${input_root}/reboot-required-${name}"
  local before after actual_rc
  if [[ "${name}" == 'reboot-marker' ]]; then
    printf 'fixture reboot required\n' >"${marker}"
  fi
  before="$(snapshot_inputs)"
  if LAST_OUTPUT=$(PATH="${bin_dir}:${readonly_dir}" \
    PVE_READY_SYS_CLASS_NET="${input_root}/sys/class/net" \
    PVE_READY_BOOT_DIR="${input_root}/boot" \
    PVE_READY_STORAGE_CONFIG="${PVE_TEST_STORAGE_CONFIG:-${storage_config}}" \
    PVE_READY_COROSYNC_CONFIG="${corosync_config}" \
    PVE_READY_REBOOT_REQUIRED="${marker}" \
    PVE_READY_HOST_VARS="${PVE_TEST_HOST_VARS:-${host_vars}}" \
    PVE_READY_PVE0_TARGET='pve0' \
    PVE_TEST_CASE="${name}" \
    "${script}" 2>&1); then
    actual_rc=0
  else
    actual_rc="$?"
  fi
  after="$(snapshot_inputs)"
  if [[ "${actual_rc}" != "${expected_rc}" ]]; then
    printf 'FAIL: %s expected exit %s, got %s\n--- output ---\n%s\n' \
      "${name}" "${expected_rc}" "${actual_rc}" "${LAST_OUTPUT}" >&2
    exit 1
  fi
  assert_contains "${LAST_OUTPUT}" "${expected_text}"
  if [[ "${before}" != "${after}" ]]; then
    printf 'FAIL: %s modified an input fixture\n' "${name}" >&2
    exit 1
  fi
  assert_no_write_attempts
  assert_calls_allowlisted
  printf 'PASS: %s (exit %s)\n' "${name}" "${actual_rc}"
}

run_usage_error_case() {
  local actual_rc
  if LAST_OUTPUT=$(PATH="${bin_dir}:${readonly_dir}" \
    "${script}" --invalid-option 2>&1); then
    actual_rc=0
  else
    actual_rc="$?"
  fi
  if [[ "${actual_rc}" -ne 64 ]]; then
    printf 'FAIL: invalid option expected exit 64, got %s\n--- output ---\n%s\n' \
      "${actual_rc}" "${LAST_OUTPUT}" >&2
    exit 1
  fi
  assert_contains "${LAST_OUTPUT}" 'Unknown argument: --invalid-option'
  assert_no_write_attempts
  assert_calls_allowlisted
  printf 'PASS: invalid-option (exit %s)\n' "${actual_rc}"
}

reset_scenario() {
  PVE_TEST_MISSING_PORT=''
  PVE_TEST_ADMIN_DOWN_PORT=''
  PVE_TEST_ACTUAL_PORT='enp1s0'
  PVE_TEST_OVS_BRIDGES=''
  PVE_TEST_OVS_PORT='enp1s0'
  PVE_TEST_PBS_INACTIVE='0'
  PVE_TEST_PBS_UNREADABLE='0'
  PVE_TEST_TOTAL_VOTES='2'
  PVE_TEST_QUORATE='Yes'
  PVE_TEST_QUORATE_FORMAT='field'
  PVE_TEST_QDEVICE_CONNECTED='Yes'
  PVE_TEST_QNETD_HOST='192.168.1.53'
  PVE_TEST_PVE0_UNREACHABLE='0'
  PVE_TEST_HOST_VARS="${host_vars}"
  PVE_TEST_STORAGE_CONFIG="${storage_config}"
  PVE_TEST_LOCAL_VERSION='pve-manager/9.3.1/fixture'
  PVE_TEST_REMOTE_VERSION='pve-manager/9.3.1/fixture'
  PVE_TEST_LOCAL_KERNEL='7.0.14-34-pve'
  PVE_TEST_REMOTE_KERNEL='7.0.14-34-pve'
  export PVE_TEST_MISSING_PORT PVE_TEST_ADMIN_DOWN_PORT PVE_TEST_ACTUAL_PORT PVE_TEST_OVS_BRIDGES PVE_TEST_OVS_PORT
  export PVE_TEST_PBS_INACTIVE PVE_TEST_PBS_UNREADABLE PVE_TEST_TOTAL_VOTES PVE_TEST_QUORATE
  export PVE_TEST_QUORATE_FORMAT
  export PVE_TEST_PVE0_UNREACHABLE PVE_TEST_QDEVICE_CONNECTED PVE_TEST_QNETD_HOST PVE_TEST_HOST_VARS
  export PVE_TEST_LOCAL_VERSION PVE_TEST_REMOTE_VERSION
  export PVE_TEST_LOCAL_KERNEL PVE_TEST_REMOTE_KERNEL
  printf '1\n' >"${input_root}/sys/class/net/enp1s0/carrier"
  write_corosync_fixture
}

reset_scenario
run_usage_error_case

reset_scenario
run_case all-pass 0 'PASS'
assert_contains "${LAST_OUTPUT}" 'current=2, expected=3, quorum=2, Quorate=Yes'
assert_contains "${LAST_OUTPUT}" 'PBS storage pbs-backup: read-only backup listing succeeded'

storage_pve0_only_config="${input_root}/storage-pve0-only.cfg"
cp "${storage_config}" "${storage_pve0_only_config}"
cat >>"${storage_pve0_only_config}" <<'CFG'
dir: pve0-only
    path /var/lib/pve0-only
    content images,rootdir
    nodes pve0
CFG
reset_scenario
PVE_TEST_STORAGE_CONFIG="${storage_pve0_only_config}"
run_case storage-pve0-only 2 'UNKNOWN | storage pve0-only'
assert_contains "${LAST_OUTPUT}" 'nodes=pve0'
assert_contains "${LAST_OUTPUT}" 'manually confirm recovery target storage mapping'

reset_scenario
PVE_TEST_QUORATE_FORMAT='flags'
export PVE_TEST_QUORATE_FORMAT
run_case pvecm-flags-format 0 'Quorate=Yes'

reset_scenario
PVE_TEST_MISSING_PORT='enp1s0'
PVE_TEST_ACTUAL_PORT='enp1s0f0np0'
export PVE_TEST_MISSING_PORT PVE_TEST_ACTUAL_PORT
run_case missing-member 1 'vmbr1'
assert_contains "${LAST_OUTPUT}" 'enp1s0'
assert_contains "${LAST_OUTPUT}" 'enp1s0f0np0'

reset_scenario
printf '0\n' >"${input_root}/sys/class/net/enp1s0/carrier"
run_case link-down 1 'carrier'

reset_scenario
PVE_TEST_ADMIN_DOWN_PORT='enp1s0'
export PVE_TEST_ADMIN_DOWN_PORT
run_case interface-admin-down 1 'administratively DOWN'

reset_scenario
PVE_TEST_PBS_UNREADABLE='1'
export PVE_TEST_PBS_UNREADABLE
run_case pbs-unreadable 1 'PBS'

reset_scenario
PVE_TEST_PBS_INACTIVE='1'
export PVE_TEST_PBS_INACTIVE
run_case pbs-inactive 1 'pvesm status is inactive'

reset_scenario
PVE_TEST_TOTAL_VOTES='1'
PVE_TEST_QUORATE='No'
export PVE_TEST_TOTAL_VOTES PVE_TEST_QUORATE
run_case votes-insufficient 1 'votes'

reset_scenario
PVE_TEST_TOTAL_VOTES='2'
PVE_TEST_QUORATE='No'
export PVE_TEST_TOTAL_VOTES PVE_TEST_QUORATE
run_case not-quorate 1 'Quorate'

reset_scenario
PVE_TEST_QUORATE_FORMAT='real-not-quorate'
export PVE_TEST_QUORATE_FORMAT
run_case not-quorate-real-format 1 'FAIL | corosync votes: current=1'
assert_contains "${LAST_OUTPUT}" 'Quorate=No'

reset_scenario
PVE_TEST_QDEVICE_CONNECTED='No'
export PVE_TEST_QDEVICE_CONNECTED
run_case qdevice-disconnected 1 'not connected'

reset_scenario
PVE_TEST_QNETD_HOST='192.168.1.54'
export PVE_TEST_QNETD_HOST
write_corosync_fixture
run_case qdevice-target-mismatch 1 'configured qnetd host is 192.168.1.54'

reset_scenario
PVE_TEST_PVE0_UNREACHABLE='1'
export PVE_TEST_PVE0_UNREACHABLE
run_case pve0-unreachable 2 '未知：pve0 不可达'

reset_scenario
PVE_TEST_REMOTE_KERNEL='7.0.14-32-pve'
export PVE_TEST_REMOTE_KERNEL
run_case pve0-kernel-gap 1 'pveversion/kernel differ from pve0'
assert_contains "${LAST_OUTPUT}" 'pve0=pve-manager/9.3.1/fixture kernel=7.0.14-32-pve'

reset_scenario
run_case reboot-marker 1 'reboot'

reset_scenario
PVE_TEST_LOCAL_KERNEL='7.0.14-32-pve'
export PVE_TEST_LOCAL_KERNEL
run_case kernel-reboot-pending 1 'installed latest kernel'

reset_scenario
run_case linux-bridge 0 'bridge vmbr1'

reset_scenario
PVE_TEST_HOST_VARS="${ovs_host_vars}"
PVE_TEST_OVS_BRIDGES='vmbr1'
export PVE_TEST_HOST_VARS PVE_TEST_OVS_BRIDGES
run_case ovs-bridge 0 'bridge vmbr1'
if ! grep -Fq "$(printf 'ovs-vsctl\tbr-exists vmbr1')" "${PVE_TEST_CALLS}" || \
  ! grep -Fq "$(printf 'ovs-vsctl\tlist-ports vmbr1')" "${PVE_TEST_CALLS}"; then
  printf 'FAIL: OVS bridge case did not use read-only ovs-vsctl queries.\n' >&2
  exit 1
fi

reset_scenario
PVE_TEST_PVE0_UNREACHABLE='1'
PVE_TEST_MISSING_PORT='enp1s0'
export PVE_TEST_PVE0_UNREACHABLE PVE_TEST_MISSING_PORT
run_case failure-takes-precedence 1 'FAIL'

printf 'Offline readiness matrix passed. Fixtures retained at %s\n' "${fixture_root}"
