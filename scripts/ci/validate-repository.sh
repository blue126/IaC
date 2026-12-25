#!/bin/bash

set -euo pipefail

REPOSITORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CLASSIFIER_BIN="${CLASSIFIER_BIN:-${REPOSITORY_ROOT}/scripts/ci/classify-pr.sh}"
TERRAFORM_VALIDATOR_BIN="${TERRAFORM_VALIDATOR_BIN:-${REPOSITORY_ROOT}/scripts/ci/validate-terraform.sh}"
ANSIBLE_VALIDATOR_BIN="${ANSIBLE_VALIDATOR_BIN:-${REPOSITORY_ROOT}/scripts/ci/validate-ansible.sh}"
DOCUMENTATION_VALIDATOR_BIN="${DOCUMENTATION_VALIDATOR_BIN:-${REPOSITORY_ROOT}/scripts/ci/validate-documentation.sh}"
TEST_SUITES_VALIDATOR_BIN="${TEST_SUITES_VALIDATOR_BIN:-${REPOSITORY_ROOT}/scripts/ci/validate-test-suites.sh}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if [[ "$#" -ne 2 ]]; then
  echo "Usage: $0 <base-sha> <head-sha>" >&2
  exit 2
fi

base_sha="$1"
head_sha="$2"
classification="$(cd "${REPOSITORY_ROOT}" && "${CLASSIFIER_BIN}" "${base_sha}" "${head_sha}")"

changed_files_count=""
terraform_applicable=""
terraform_roots=""
ansible_applicable=""
docs_applicable=""
hugo_applicable=""
shell_applicable=""
python_applicable=""
test_suites=""
governance_sensitive=""

while IFS='=' read -r key value; do
  case "${key}" in
    changed_files_count) changed_files_count="${value}" ;;
    terraform_applicable) terraform_applicable="${value}" ;;
    terraform_roots) terraform_roots="${value}" ;;
    ansible_applicable) ansible_applicable="${value}" ;;
    docs_applicable) docs_applicable="${value}" ;;
    hugo_applicable) hugo_applicable="${value}" ;;
    shell_applicable) shell_applicable="${value}" ;;
    python_applicable) python_applicable="${value}" ;;
    test_suites) test_suites="${value}" ;;
    governance_sensitive) governance_sensitive="${value}" ;;
  esac
done <<<"${classification}"

required_values=(
  "${changed_files_count}"
  "${terraform_applicable}"
  "${ansible_applicable}"
  "${docs_applicable}"
  "${hugo_applicable}"
  "${shell_applicable}"
  "${python_applicable}"
  "${governance_sensitive}"
)
for value in "${required_values[@]}"; do
  if [[ -z "${value}" ]]; then
    echo "Classifier output is incomplete" >&2
    exit 1
  fi
done

for boolean_value in \
  "${terraform_applicable}" "${ansible_applicable}" "${docs_applicable}" \
  "${hugo_applicable}" "${shell_applicable}" "${python_applicable}" \
  "${governance_sensitive}"; do
  if [[ "${boolean_value}" != true && "${boolean_value}" != false ]]; then
    echo "Classifier emitted an invalid boolean: ${boolean_value}" >&2
    exit 1
  fi
done

if [[ "${terraform_applicable}" == true && -z "${terraform_roots}" ]]; then
  echo "Classifier selected Terraform validation without any roots" >&2
  exit 1
fi

printf '%s\n' "${classification}"

if [[ "${terraform_applicable}" == true ]]; then
  IFS=',' read -r -a roots <<<"${terraform_roots}"
  "${TERRAFORM_VALIDATOR_BIN}" "${roots[@]}"
else
  echo "terraform_status=not_applicable reason=no_terraform_changes"
fi

if [[ "${ansible_applicable}" == true ]]; then
  "${ANSIBLE_VALIDATOR_BIN}"
else
  echo "ansible_status=not_applicable reason=no_ansible_changes"
fi

if [[ "${docs_applicable}" == true ]]; then
  "${DOCUMENTATION_VALIDATOR_BIN}" "${hugo_applicable}"
else
  echo "documentation_status=not_applicable reason=no_documentation_changes"
  echo "hugo_status=not_applicable reason=no_site_inputs_changed"
fi

if [[ -n "${test_suites}" ]]; then
  IFS=',' read -r -a suites <<<"${test_suites}"
  "${TEST_SUITES_VALIDATOR_BIN}" "${suites[@]}"
else
  echo "test_suites_status=not_applicable reason=no_test_suite_inputs_changed"
fi

if [[ "${shell_applicable}" == true ]]; then
  checked_shell_files=0
  shell_files_path="$(mktemp)"
  trap 'rm -f "${shell_files_path}"' EXIT
  if ! (cd "${REPOSITORY_ROOT}" && git diff --no-renames --name-only \
    --diff-filter=ACMRTD -z "${base_sha}...${head_sha}" --) >"${shell_files_path}"; then
    echo "Unable to enumerate changed shell files" >&2
    exit 1
  fi
  while IFS= read -r -d '' changed_file; do
    if [[ "${changed_file}" == *.sh && -f "${REPOSITORY_ROOT}/${changed_file}" ]]; then
      bash -n "${REPOSITORY_ROOT}/${changed_file}"
      checked_shell_files=$((checked_shell_files + 1))
    fi
  done <"${shell_files_path}"

  if [[ "${checked_shell_files}" -eq 0 ]]; then
    echo "shell_status=not_applicable reason=only_deleted_shell_files_changed"
  else
    echo "shell_status=passed files=${checked_shell_files}"
  fi
else
  echo "shell_status=not_applicable reason=no_shell_changes"
fi

if [[ "${python_applicable}" == true ]]; then
  if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
    echo "Required tool is unavailable: ${PYTHON_BIN}" >&2
    exit 1
  fi
  python_cache_path="$(mktemp -d)"
  python_files_path="$(mktemp)"
  trap 'rm -f "${shell_files_path:-}" "${python_files_path}"; rm -rf "${python_cache_path}"' EXIT
  if ! (cd "${REPOSITORY_ROOT}" && git diff --no-renames --name-only \
    --diff-filter=ACMRTD -z "${base_sha}...${head_sha}" --) >"${python_files_path}"; then
    echo "Unable to enumerate changed Python files" >&2
    exit 1
  fi
  peer_suites=(
    jenkins-peer-test.py
    jenkins-toolchain-unpack-test.py
    jenkins-peer-repair-test.py
  )
  for peer_suite in "${peer_suites[@]}"; do
    (cd "${REPOSITORY_ROOT}" && "${PYTHON_BIN}" "tests/ci/${peer_suite}")
  done
  echo "jenkins_peer_regressions=passed suites=${#peer_suites[@]}"
  checked_python_files=0
  while IFS= read -r -d '' changed_file; do
    if [[ "${changed_file}" == *.py && -f "${REPOSITORY_ROOT}/${changed_file}" ]]; then
      PYTHONPYCACHEPREFIX="${python_cache_path}" "${PYTHON_BIN}" -m py_compile \
        "${REPOSITORY_ROOT}/${changed_file}"
      checked_python_files=$((checked_python_files + 1))
    fi
  done <"${python_files_path}"
  if [[ "${checked_python_files}" -eq 0 ]]; then
    echo "python_status=not_applicable reason=only_deleted_python_files_changed"
  else
    echo "python_status=passed files=${checked_python_files}"
  fi
else
  echo "python_status=not_applicable reason=no_python_changes"
fi

# Always run: a change to terraform/proxmox/pbs.tf alone must still be checked
# against the HA engine's PBS_VMID (the PR #320 failure mode).
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/t7910-engine-contract-test.py"
echo "t7910_engine_contract_status=passed"
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/t7910-engine-power-off-test.py"
echo "t7910_engine_power_off_status=passed"
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/ha-t7910-sync-test.py"
echo "ha_t7910_sync_status=passed"
# Always run: job entries must reference existing pipelines and nodes, stay
# disabled on the peer identities and bind no HCP credential.
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/jenkins-agent-jobs-test.py"
echo "jenkins_agent_jobs_contract_status=passed"
# Always run: Jenkinsfile-peer flow contract and lock names in every Jenkinsfile.
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/jenkins-peer-pipeline-test.py"
echo "jenkins_peer_pipeline_contract_status=passed"
# Always run: the state, plan and inventory checks Jenkinsfile-peer calls, and
# that they know every resource type terraform/proxmox uses.
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/jenkins-peer-terraform-test.py"
echo "jenkins_peer_terraform_status=passed"
# Always run: Gitea migration lane pipelines stay on iac-validate and bind
# only their stage tokens (ci/jenkins/Jenkinsfile-*).
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/jenkins-pr-lane-test.py"
echo "jenkins_pr_lane_contract_status=passed"
# Always run: how pr/claude-review posts its one PR comment.
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/review-comment-test.py"
echo "review_comment_status=passed"
# Always run: when the GitHub mirror of CT119 alerts and recovers.
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/gitea-mirror-alert-test.py"
echo "gitea_mirror_alert_status=passed"
# Always run: a change to terraform/proxmox/gitea.tf alone must still be checked
# against every Gitea address literal.
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/gitea-address-consistency-test.py"
echo "gitea_address_consistency_status=passed"
# Always run: how the controller Jenkinsfile lists undeployed changes.
"${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/jenkins-changed-files-test.py"
echo "jenkins_changed_files_status=passed"
# Always run: CT110 egress rules, agent unit and update gate (AD-10). When
# Ansible or Python checks apply, its prerequisites (jinja2, PyYAML and, on
# Linux, nft) are required; the workflow installs nftables for those runs.
egress_require_all=0
if [[ "${ansible_applicable}" == true || "${python_applicable}" == true ]]; then
  egress_require_all="${REPO_VALIDATION_REQUIRE_ALL:-0}"
  if ! "${PYTHON_BIN}" -c 'import jinja2, yaml' >/dev/null 2>&1; then
    "${PYTHON_BIN}" -m pip install --disable-pip-version-check -r "${REPOSITORY_ROOT}/requirements.txt"
  fi
fi
egress_output="$(REPO_VALIDATION_REQUIRE_ALL="${egress_require_all}" \
  "${PYTHON_BIN}" "${REPOSITORY_ROOT}/tests/ci/jenkins-agent-egress-test.py" 2>&1)" || {
  printf '%s\n' "${egress_output}" >&2
  exit 1
}
printf '%s\n' "${egress_output}"
if grep -q '^NOT RUN:' <<<"${egress_output}"; then
  echo "jenkins_agent_egress_contract_status=not_run"
elif [[ "${egress_output}" =~ skipped=([0-9]+) ]]; then
  echo "jenkins_agent_egress_contract_status=passed skipped=${BASH_REMATCH[1]}"
else
  echo "jenkins_agent_egress_contract_status=passed"
fi

if [[ "${governance_sensitive}" == true ]]; then
  echo "governance_status=human_required enforcement=shadow"
  echo "::warning title=Human review required::This PR changes governance-sensitive files; Phase 1 remains shadow-only."
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    echo '### ⚠️ Governance-sensitive change: human review required' >>"${GITHUB_STEP_SUMMARY}"
  fi
else
  echo "governance_status=not_applicable reason=no_governance_sensitive_changes"
fi

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "changed_files_count=${changed_files_count}"
    echo "governance_sensitive=${governance_sensitive}"
  } >>"${GITHUB_OUTPUT}"
fi

echo "repo_validation_status=passed"
