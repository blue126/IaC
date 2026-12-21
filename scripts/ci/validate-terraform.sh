#!/bin/bash

set -euo pipefail

REPOSITORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TERRAFORM_BIN="${TERRAFORM_BIN:-terraform}"

if [[ "$#" -eq 0 ]]; then
  echo "terraform_status=not_applicable reason=no_terraform_roots_selected"
  exit 0
fi

if ! command -v "${TERRAFORM_BIN}" >/dev/null 2>&1; then
  echo "Required tool is unavailable: ${TERRAFORM_BIN}" >&2
  exit 1
fi

selected_roots=()
for root in "$@"; do
  case "${root}" in
    terraform/proxmox | terraform/oci | terraform/netbox-integration)
      selected_roots+=("${root}")
      ;;
    *)
      echo "Unsupported Terraform root: ${root}" >&2
      exit 2
      ;;
  esac
done

# Mock-provider test fixtures are temporary roots built under the temp directory by
# tests/oci-ingress/prepare-oci-terraform.py (<temp>/oci-*) and
# tests/pr-agent-firewall/prepare-pr-agent-terraform.py (<temp>/pve-*). Cleanup is
# registered before any of them is built and removes only such a directory.
temp_root="${TMPDIR:-/tmp}"
temp_root="${temp_root%/}"
fixture_dirs=()

remove_fixture_dir() {
  local dir="$1"
  local name="${dir#"${temp_root}/"}"
  if [[ -z "${dir}" || "${name}" == "${dir}" || ( "${name}" != oci-* && "${name}" != pve-* ) || "${name}" == */* ]]; then
    echo "Refusing to remove unexpected Terraform test fixture path: ${dir}" >&2
    return 0
  fi
  rm -rf -- "${dir}"
}

cleanup() {
  local dir
  for dir in "${fixture_dirs[@]+"${fixture_dirs[@]}"}"; do
    remove_fixture_dir "${dir}"
  done
}
trap cleanup EXIT

# Runs the mock-provider tests of a root: they read no credentials or state and
# never apply for real.
run_mock_tests() {
  local root="$1"
  local output
  local fixture
  case "${root}" in
    terraform/oci)
      # Prints the fixture root, <temp>/oci-terraform-*.
      output="$(python3 "${REPOSITORY_ROOT}/tests/oci-ingress/prepare-oci-terraform.py")"
      [[ -n "${output}" ]] || { echo "OCI test fixture path is empty" >&2; return 1; }
      fixture_dirs+=("${output}")
      fixture="${output}"
      ;;
    terraform/proxmox)
      # Prints the fixture root, <temp>/pve-terraform-*.
      output="$(python3 "${REPOSITORY_ROOT}/tests/pr-agent-firewall/prepare-pr-agent-terraform.py")"
      [[ -n "${output}" ]] || { echo "PR agent test fixture path is empty" >&2; return 1; }
      fixture_dirs+=("${output}")
      fixture="${output}"
      ;;
    *)
      return 0
      ;;
  esac
  "${TERRAFORM_BIN}" -chdir="${fixture}" init -backend=false -input=false
  "${TERRAFORM_BIN}" -chdir="${fixture}" test
}

"${TERRAFORM_BIN}" -chdir="${REPOSITORY_ROOT}" fmt -check -recursive terraform/modules

for root in "${selected_roots[@]}"; do
  "${TERRAFORM_BIN}" -chdir="${REPOSITORY_ROOT}" fmt -check -recursive "${root}"
  "${TERRAFORM_BIN}" -chdir="${REPOSITORY_ROOT}/${root}" init -backend=false -input=false
  "${TERRAFORM_BIN}" -chdir="${REPOSITORY_ROOT}/${root}" validate
  run_mock_tests "${root}"
done

echo "terraform_status=passed roots=$(IFS=,; echo "${selected_roots[*]}")"
