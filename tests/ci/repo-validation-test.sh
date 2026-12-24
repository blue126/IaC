#!/bin/bash

set -euo pipefail

REPOSITORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CLASSIFIER="${REPOSITORY_ROOT}/scripts/ci/classify-pr.sh"
TERRAFORM_VALIDATOR="${REPOSITORY_ROOT}/scripts/ci/validate-terraform.sh"
ANSIBLE_VALIDATOR="${REPOSITORY_ROOT}/scripts/ci/validate-ansible.sh"
DOCUMENTATION_VALIDATOR="${REPOSITORY_ROOT}/scripts/ci/validate-documentation.sh"
REPOSITORY_VALIDATOR="${REPOSITORY_ROOT}/scripts/ci/validate-repository.sh"
SUITES_VALIDATOR="${REPOSITORY_ROOT}/scripts/ci/validate-test-suites.sh"
FIXTURE_REPOSITORY="$(mktemp -d)"
MOCK_BIN="$(mktemp -d)"
MOCK_LOG="${MOCK_BIN}/commands.log"

cleanup() {
  rm -rf "${FIXTURE_REPOSITORY}"
  rm -rf "${MOCK_BIN}"
}
trap cleanup EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

assert_file_contains() {
  local path="$1"
  local expected="$2"

  grep -Fq -- "${expected}" "${path}" || fail "${path} must contain: ${expected}"
}

assert_output() {
  local output="$1"
  local expected="$2"

  grep -Fxq "${expected}" <<<"${output}" || fail "expected output line: ${expected}"
}

commit_fixture() {
  local path="$1"
  local content="$2"

  mkdir -p "$(dirname "${FIXTURE_REPOSITORY}/${path}")"
  printf '%s\n' "${content}" >"${FIXTURE_REPOSITORY}/${path}"
  git -C "${FIXTURE_REPOSITORY}" add -- "${path}"
  git -C "${FIXTURE_REPOSITORY}" commit -q -m "test: change ${path}"
}

git -C "${FIXTURE_REPOSITORY}" init -q
git -C "${FIXTURE_REPOSITORY}" config user.email "ci-test@example.invalid"
git -C "${FIXTURE_REPOSITORY}" config user.name "CI Test"
git -C "${FIXTURE_REPOSITORY}" commit -q --allow-empty -m "test: baseline"

base_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
commit_fixture "docs/guide.md" "documentation"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "terraform_applicable=false"
assert_output "${output}" "terraform_roots="
assert_output "${output}" "ansible_applicable=false"
assert_output "${output}" "docs_applicable=true"
assert_output "${output}" "hugo_applicable=true"
assert_output "${output}" "shell_applicable=false"
assert_output "${output}" "python_applicable=false"
assert_output "${output}" "test_suites="
assert_output "${output}" "governance_sensitive=false"

base_sha="${head_sha}"
commit_fixture "terraform/oci/main.tf" "terraform {}"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "terraform_applicable=true"
assert_output "${output}" "terraform_roots=terraform/oci"

# The OCI mock tests, their fixture builder and the validator that runs them
# select terraform/oci.
while IFS='|' read -r terraform_path expected_roots; do
  base_sha="${head_sha}"
  commit_fixture "${terraform_path}" "# terraform root trigger fixture"
  head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
  output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
  assert_output "${output}" "terraform_roots=${expected_roots}"
done <<'TERRAFORM_ROOTS'
tests/oci-ingress/ingress.tftest.hcl|terraform/oci
tests/oci-ingress/hub-instance.tftest.hcl|terraform/oci
tests/oci-ingress/prepare-oci-terraform.py|terraform/oci
tests/oci-ingress/restored-hub/main.tf|terraform/oci
tests/oci-ingress/other.tftest.hcl|terraform/oci
scripts/ci/validate-terraform.sh|terraform/oci
TERRAFORM_ROOTS

base_sha="${head_sha}"
commit_fixture "terraform/modules/proxmox-vm/main.tf" "variable \"name\" {}"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "terraform_roots=terraform/proxmox,terraform/oci,terraform/netbox-integration"

for retired_path in terraform/esxi/main.tf terraform/modules/esxi-vm/main.tf; do
  base_sha="${head_sha}"
  commit_fixture "${retired_path}" "# retained historical configuration"
  head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
  output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
  assert_output "${output}" "terraform_applicable=false"
  assert_output "${output}" "terraform_roots="
done

base_sha="${head_sha}"
commit_fixture "ansible/playbooks/example.yml" "---"
commit_fixture "scripts/example.sh" "#!/bin/bash"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "ansible_applicable=true"
assert_output "${output}" "shell_applicable=true"
assert_output "${output}" "governance_sensitive=false"

base_sha="${head_sha}"
commit_fixture "requirements.txt" "ansible-core>=2.16,<2.21"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "ansible_applicable=true"

base_sha="${head_sha}"
commit_fixture ".github/workflows/repo-validation.yml" "name: validation"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "governance_sensitive=true"

base_sha="${head_sha}"
commit_fixture ".github/CODEOWNERS" "/scripts/ci/ @blue126"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "governance_sensitive=true"

base_sha="${head_sha}"
commit_fixture ".github/actions/custom/action.yml" "name: custom"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "governance_sensitive=true"

base_sha="${head_sha}"
commit_fixture "terraform/proxmox/ordinary.tf" "terraform {}"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "governance_sensitive=false"

base_sha="${head_sha}"
git -C "${FIXTURE_REPOSITORY}" mv .github/workflows/repo-validation.yml moved-workflow.yml
git -C "${FIXTURE_REPOSITORY}" commit -q -m "test: rename governance workflow"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "governance_sensitive=true"

base_sha="${head_sha}"
commit_fixture "tests/ci/policy-test.sh" "#!/bin/bash"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "governance_sensitive=true"

base_sha="${head_sha}"
commit_fixture "scripts/ci/validate-documentation.sh" "#!/bin/bash"
head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
assert_output "${output}" "docs_applicable=true"
assert_output "${output}" "hugo_applicable=true"

# Each hermetic test suite runs when its tests or the code they exercise change.
while IFS='|' read -r suite_path expected_suites; do
  base_sha="${head_sha}"
  commit_fixture "${suite_path}" "# suite trigger fixture"
  head_sha="$(git -C "${FIXTURE_REPOSITORY}" rev-parse HEAD)"
  output="$(cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${base_sha}" "${head_sha}")"
  assert_output "${output}" "test_suites=${expected_suites}"
done <<'SUITES'
scripts/gateway-backup/gateway-backup.sh|gateway-backup
tests/gateway-backup/gateway-backup-test.sh|gateway-backup
scripts/ci/validate-test-suites.sh|gateway-backup
requirements.txt|gateway-backup
tests/ci/fixtures/ansible.cfg|gateway-backup
ansible/roles/netbox/tasks/main.yml|
SUITES

if (cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "not-a-commit" "${head_sha}") >/dev/null 2>&1; then
  fail "invalid base SHA must fail"
fi

empty_tree="$(git -C "${FIXTURE_REPOSITORY}" mktree </dev/null)"
orphan_sha="$(printf '%s\n' 'test: orphan' | git -C "${FIXTURE_REPOSITORY}" commit-tree "${empty_tree}")"
if (cd "${FIXTURE_REPOSITORY}" && "${CLASSIFIER}" "${orphan_sha}" "${head_sha}") >/dev/null 2>&1; then
  fail "commits without a merge base must fail classification"
fi

cat >"${MOCK_BIN}/mock-tool" <<'EOF'
#!/bin/bash
set -euo pipefail
tool="${0##*/}"
printf '%s %s\n' "${tool}" "$*" >>"${MOCK_LOG}"
if [[ "${tool}" == ansible-* && -n "${MOCK_EXPECT_CI_ROOT:-}" ]]; then
  [[ "${ANSIBLE_CONFIG}" == "${MOCK_EXPECT_CI_ROOT}/tests/ci/fixtures/ansible.cfg" ]]
  [[ "${ANSIBLE_INVENTORY}" == "${MOCK_EXPECT_CI_ROOT}/tests/ci/fixtures/inventory.yml" ]]
  [[ "${ANSIBLE_ROLES_PATH}" == "${MOCK_EXPECT_CI_ROOT}/ansible/roles" ]]
  [[ -z "${ANSIBLE_VAULT_PASSWORD_FILE+x}" ]]
  [[ -z "${ANSIBLE_VAULT_IDENTITY_LIST+x}" ]]
fi
if [[ ( "${tool}" == python3 || "${tool}" == suite-bash ) && -n "${MOCK_EXPECT_SUITE_ENV:-}" ]]; then
  [[ "${ANSIBLE_HOME}" == "${TMPDIR}/.ansible" ]]
  [[ "${ANSIBLE_LOCAL_TEMP}" == "${ANSIBLE_HOME}/tmp" ]]
  [[ "${ANSIBLE_REMOTE_TEMP}" == "${ANSIBLE_HOME}/remote-tmp" ]]
  [[ -z "${ANSIBLE_CONFIG+x}" && -z "${ANSIBLE_VAULT_PASSWORD_FILE+x}" ]]
  [[ "$(umask)" == 0022 ]]
fi
if [[ -n "${MOCK_FAIL_MATCH:-}" && "${tool} $*" == *"${MOCK_FAIL_MATCH}"* ]]; then
  exit 9
fi
if [[ -n "${MOCK_FAIL_SUFFIX:-}" && "${tool} $*" == *"${MOCK_FAIL_SUFFIX}" ]]; then
  exit 9
fi
EOF
chmod +x "${MOCK_BIN}/mock-tool"
for tool in terraform python3 ansible-galaxy ansible-lint ansible-playbook suite-bash; do
  ln -s "${MOCK_BIN}/mock-tool" "${MOCK_BIN}/${tool}"
done
for tool in terraform-validator ansible-validator documentation-validator test-suites-validator; do
  ln -s "${MOCK_BIN}/mock-tool" "${MOCK_BIN}/${tool}"
done

cat >"${MOCK_BIN}/classifier" <<'EOF'
#!/bin/bash
set -euo pipefail
printf '%s\n' "${MOCK_CLASSIFICATION}"
EOF
chmod +x "${MOCK_BIN}/classifier"

export MOCK_LOG
if TERRAFORM_BIN="${MOCK_BIN}/terraform" "${TERRAFORM_VALIDATOR}" terraform/esxi >/dev/null 2>&1; then
  fail "retired ESXi must be rejected by the Terraform validator"
fi
TERRAFORM_BIN="${MOCK_BIN}/terraform" \
  "${TERRAFORM_VALIDATOR}" terraform/oci terraform/proxmox >/dev/null
grep -Fq "terraform -chdir=${REPOSITORY_ROOT} fmt -check -recursive terraform/modules" "${MOCK_LOG}" || \
  fail "Terraform modules formatting command was not executed"
grep -Fq "terraform -chdir=${REPOSITORY_ROOT} fmt -check -recursive terraform/oci" "${MOCK_LOG}" || \
  fail "Terraform OCI formatting command was not executed"
grep -Fq "terraform -chdir=${REPOSITORY_ROOT} fmt -check -recursive terraform/proxmox" "${MOCK_LOG}" || \
  fail "Terraform Proxmox formatting command was not executed"
grep -Fq "terraform -chdir=${REPOSITORY_ROOT}/terraform/oci init -backend=false -input=false" "${MOCK_LOG}" || \
  fail "Terraform OCI init command was not executed without a backend"
grep -Fq "terraform -chdir=${REPOSITORY_ROOT}/terraform/proxmox validate" "${MOCK_LOG}" || \
  fail "Terraform Proxmox validation command was not executed"

# The OCI and startup mock tests run in fixtures built by the real prepare
# scripts (terraform is mocked), and the fixtures are removed afterwards.
mock_test_fixture() {
  local pattern="$1"
  { grep -E "^terraform -chdir=[^ ]+/${pattern} test\$" "${MOCK_LOG}" || true; } | \
    sed -E 's/^terraform -chdir=([^ ]+) test$/\1/' | tail -n 1
}
oci_fixture="$(mock_test_fixture 'oci-terraform-[^/ ]+')"
[[ -n "${oci_fixture}" ]] || fail "Terraform OCI mock tests were not executed"
grep -Fq "terraform -chdir=${oci_fixture} init -backend=false -input=false" "${MOCK_LOG}" || \
  fail "Terraform OCI test fixture was not initialized without a backend"
[[ ! -e "${oci_fixture}" ]] || fail "Terraform OCI test fixture was not removed: ${oci_fixture}"
if grep -Eq "^terraform -chdir=[^ ]+/proxmox test\$" "${MOCK_LOG}"; then
  fail "terraform/proxmox has no mock tests"
fi

# terraform/remotecc now lives in the private remotecc repository (IaC/).
if TERRAFORM_BIN="${MOCK_BIN}/terraform" "${TERRAFORM_VALIDATOR}" terraform/remotecc >/dev/null 2>&1; then
  fail "terraform/remotecc must be rejected by the Terraform validator"
fi

for failing_root in terraform/oci; do
  : >"${MOCK_LOG}"
  if TERRAFORM_BIN="${MOCK_BIN}/terraform" MOCK_FAIL_SUFFIX=" test" \
    "${TERRAFORM_VALIDATOR}" "${failing_root}" >/dev/null 2>&1; then
    fail "Terraform mock test failure must propagate for ${failing_root}"
  fi
  failed_fixture="$(mock_test_fixture 'oci-[^ ]+')"
  [[ -n "${failed_fixture}" ]] || fail "Terraform mock tests were not executed for ${failing_root}"
  [[ ! -e "${failed_fixture}" ]] || fail "Terraform test fixture was not removed after a failure: ${failed_fixture}"
done

if TERRAFORM_BIN="${MOCK_BIN}/terraform" MOCK_FAIL_MATCH="terraform/oci validate" \
  "${TERRAFORM_VALIDATOR}" terraform/oci >/dev/null 2>&1; then
  fail "Terraform validation failure must propagate"
fi

if TERRAFORM_BIN="${MOCK_BIN}/missing-terraform" \
  "${TERRAFORM_VALIDATOR}" terraform/oci >/dev/null 2>&1; then
  fail "missing Terraform must fail"
fi

: >"${MOCK_LOG}"
MOCK_EXPECT_CI_ROOT="${REPOSITORY_ROOT}" \
ANSIBLE_CONFIG="/ci-test/deployment.cfg" \
ANSIBLE_VAULT_PASSWORD_FILE="/ci-test/must-not-read-vault" \
ANSIBLE_VAULT_IDENTITY_LIST="default@/ci-test/must-not-read-vault" \
PYTHON_BIN="${MOCK_BIN}/python3" \
ANSIBLE_GALAXY_BIN="${MOCK_BIN}/ansible-galaxy" \
ANSIBLE_LINT_BIN="${MOCK_BIN}/ansible-lint" \
ANSIBLE_PLAYBOOK_BIN="${MOCK_BIN}/ansible-playbook" \
  "${ANSIBLE_VALIDATOR}" >/dev/null
grep -Fq "python3 -m pip install --disable-pip-version-check -r ${REPOSITORY_ROOT}/requirements.txt" "${MOCK_LOG}" || \
  fail "Ansible Python dependencies were not installed from the repository manifest"
grep -Fq "ansible-galaxy collection install -r ${REPOSITORY_ROOT}/ansible/requirements.yml" "${MOCK_LOG}" || \
  fail "Ansible collections were not installed from the repository manifest"
grep -Fq "python3 - ${REPOSITORY_ROOT}/ansible" "${MOCK_LOG}" || \
  fail "Ansible YAML files were not parsed with the CI Python runtime"
grep -Fq "python3 ${REPOSITORY_ROOT}/tests/ci/ansible-shell-tasks-test.py" "${MOCK_LOG}" || \
  fail "Ansible shell probe regression tests were not executed"
grep -Fq "python3 ${REPOSITORY_ROOT}/tests/ci/jenkins-role-fixture-test.py" "${MOCK_LOG}" || \
  fail "Ansible role safety fixtures were not executed"
grep -Fq "ansible-lint -c ${REPOSITORY_ROOT}/.ansible-lint playbooks roles" "${MOCK_LOG}" || \
  fail "Ansible lint was not executed"
grep -Fq "ansible-playbook -i ${REPOSITORY_ROOT}/tests/ci/fixtures/inventory.yml" "${MOCK_LOG}" || \
  fail "Ansible syntax checks did not use the CI-only inventory"

if PYTHON_BIN="${MOCK_BIN}/python3" \
  ANSIBLE_GALAXY_BIN="${MOCK_BIN}/ansible-galaxy" \
  ANSIBLE_LINT_BIN="${MOCK_BIN}/ansible-lint" \
  ANSIBLE_PLAYBOOK_BIN="${MOCK_BIN}/ansible-playbook" \
  MOCK_FAIL_MATCH="ansible-lint" \
  "${ANSIBLE_VALIDATOR}" >/dev/null 2>&1; then
  fail "Ansible lint failure must propagate"
fi

# Galaxy installs are retried: a transient failure recovers, a lasting one
# still fails before any later check runs. The mock sleep keeps this fast.
galaxy_mock_bin="${MOCK_BIN}/galaxy-retry"
mkdir -p "${galaxy_mock_bin}"
cat >"${galaxy_mock_bin}/ansible-galaxy" <<'EOF'
#!/bin/bash
set -euo pipefail
printf 'galaxy\n' >>"${MOCK_GALAXY_CALLS}"
(($(wc -l <"${MOCK_GALAXY_CALLS}") > MOCK_GALAXY_FAILURES))
EOF
printf '#!/bin/bash\nexit 0\n' >"${galaxy_mock_bin}/sleep"
chmod +x "${galaxy_mock_bin}/ansible-galaxy" "${galaxy_mock_bin}/sleep"
run_galaxy_retry() {
  : >"${MOCK_LOG}"
  : >"${galaxy_mock_bin}/calls"
  PATH="${galaxy_mock_bin}:${PATH}" \
  MOCK_GALAXY_CALLS="${galaxy_mock_bin}/calls" \
  MOCK_GALAXY_FAILURES="$1" \
  PYTHON_BIN="${MOCK_BIN}/python3" \
  ANSIBLE_GALAXY_BIN="${galaxy_mock_bin}/ansible-galaxy" \
  ANSIBLE_LINT_BIN="${MOCK_BIN}/ansible-lint" \
  ANSIBLE_PLAYBOOK_BIN="${MOCK_BIN}/ansible-playbook" \
    "${ANSIBLE_VALIDATOR}" >/dev/null 2>&1
}
run_galaxy_retry 2 || fail "a transient Galaxy failure must be retried"
grep -Fq "ansible-lint" "${MOCK_LOG}" || fail "validation did not continue after the Galaxy retry"
if run_galaxy_retry 3; then
  fail "a lasting Galaxy failure must fail the validation"
fi
[[ "$(wc -l <"${galaxy_mock_bin}/calls")" -eq 3 ]] || fail "Galaxy must be tried exactly three times"
if grep -Fq "ansible-lint" "${MOCK_LOG}"; then
  fail "validation must stop when Galaxy keeps failing"
fi

python3 "${REPOSITORY_ROOT}/tests/ci/ansible-yaml-scan-test.py"

: >"${MOCK_LOG}"
PYTHON_BIN="${MOCK_BIN}/python3" "${DOCUMENTATION_VALIDATOR}" false >/dev/null
grep -Fq "python3 tests/doc-claims/doc-claims-test.py" "${MOCK_LOG}" || \
  fail "Documentation claim fixtures were not executed"
grep -Fq "python3 tools/check-doc-claims.py --root . --output tmp/doc-accuracy/report.json" "${MOCK_LOG}" || \
  fail "Repository documentation claims were not checked"

if PYTHON_BIN="${MOCK_BIN}/missing-python" \
  "${DOCUMENTATION_VALIDATOR}" false >/dev/null 2>&1; then
  fail "missing Python must fail documentation validation"
fi

mock_venv="${MOCK_BIN}/venv"
mock_tools="${MOCK_BIN}/tools"
mock_tools_without_setsid="${MOCK_BIN}/tools-without-setsid"
mkdir -p "${mock_venv}" "${mock_tools}" "${mock_tools_without_setsid}"
for tool in python3 ansible-playbook; do
  ln -s "${MOCK_BIN}/mock-tool" "${mock_venv}/${tool}"
done
for tool in setsid flock; do
  ln -s "${MOCK_BIN}/mock-tool" "${mock_tools}/${tool}"
  [[ "${tool}" == setsid ]] || ln -s "${MOCK_BIN}/mock-tool" "${mock_tools_without_setsid}/${tool}"
done

: >"${MOCK_LOG}"
output="$(
  MOCK_EXPECT_SUITE_ENV=1 \
  ANSIBLE_CONFIG="/ci-test/deployment.cfg" \
  ANSIBLE_VAULT_PASSWORD_FILE="/ci-test/must-not-read-vault" \
  TEST_SUITES_VENV_BIN="${mock_venv}" \
  TEST_SUITES_BASH_BIN="${MOCK_BIN}/suite-bash" \
  TEST_SUITES_TOOL_PATH="${mock_tools}" \
    "${SUITES_VALIDATOR}" gateway-backup
)"
grep -Fxq "suite-bash tests/gateway-backup/gateway-backup-test.sh" "${MOCK_LOG}" || \
  fail "suite validator did not run gateway-backup-test.sh"
assert_output "${output}" "test_suites_status=passed suites=gateway-backup not_run=$( [[ "$(uname -s)" == Linux ]] && echo 0 || echo 1 )"

# A test whose tool or platform is missing is reported NOT RUN.
output="$(TEST_SUITES_VENV_BIN="${mock_venv}" TEST_SUITES_BASH_BIN="${MOCK_BIN}/suite-bash" \
  TEST_SUITES_TOOL_PATH="${mock_tools_without_setsid}" "${SUITES_VALIDATOR}" gateway-backup)"
grep -Eq '^NOT RUN: tests/gateway-backup/gateway-backup-ctl-test\.sh \(needs (Linux|setsid)\)' <<<"${output}" || \
  fail "a test without its tool or platform must be reported NOT RUN"
if REPO_VALIDATION_REQUIRE_ALL=1 TEST_SUITES_VENV_BIN="${mock_venv}" TEST_SUITES_BASH_BIN="${MOCK_BIN}/suite-bash" \
  TEST_SUITES_TOOL_PATH="${mock_tools_without_setsid}" "${SUITES_VALIDATOR}" gateway-backup >/dev/null 2>&1; then
  fail "a NOT RUN test must fail when REPO_VALIDATION_REQUIRE_ALL=1"
fi

if MOCK_FAIL_MATCH="gateway-backup-test.sh" TEST_SUITES_VENV_BIN="${mock_venv}" \
  TEST_SUITES_BASH_BIN="${MOCK_BIN}/suite-bash" \
  TEST_SUITES_TOOL_PATH="${mock_tools}" "${SUITES_VALIDATOR}" gateway-backup >/dev/null 2>&1; then
  fail "suite test failure must propagate"
fi
status=0
TEST_SUITES_VENV_BIN="${mock_venv}" "${SUITES_VALIDATOR}" unknown-suite >/dev/null 2>&1 || status=$?
[[ "${status}" -eq 2 ]] || fail "unknown test suite must be rejected"
if TEST_SUITES_VENV_BIN="${MOCK_BIN}/missing-venv" "${SUITES_VALIDATOR}" gateway-backup >/dev/null 2>&1; then
  fail "missing .venv toolchain must fail suite validation"
fi

mock_classification="$(printf '%s\n' \
  'changed_files_count=2' \
  'terraform_applicable=true' \
  'terraform_roots=terraform/proxmox,terraform/oci' \
  'ansible_applicable=true' \
  'docs_applicable=true' \
  'hugo_applicable=false' \
  'shell_applicable=false' \
  'python_applicable=false' \
  'test_suites=gateway-backup' \
  'governance_sensitive=true')"
: >"${MOCK_LOG}"
output="$(
  MOCK_CLASSIFICATION="${mock_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  TERRAFORM_VALIDATOR_BIN="${MOCK_BIN}/terraform-validator" \
  ANSIBLE_VALIDATOR_BIN="${MOCK_BIN}/ansible-validator" \
  DOCUMENTATION_VALIDATOR_BIN="${MOCK_BIN}/documentation-validator" \
  TEST_SUITES_VALIDATOR_BIN="${MOCK_BIN}/test-suites-validator" \
  GITHUB_OUTPUT="" \
  GITHUB_STEP_SUMMARY="${MOCK_BIN}/summary.md" \
    "${REPOSITORY_VALIDATOR}" base-sha head-sha
)"
assert_output "${output}" "governance_status=human_required enforcement=shadow"
assert_output "${output}" "repo_validation_status=passed"
grep -Fq "terraform-validator terraform/proxmox terraform/oci" "${MOCK_LOG}" || \
  fail "Repository validator did not forward selected Terraform roots"
grep -Fxq "ansible-validator " "${MOCK_LOG}" || \
  fail "Repository validator did not run Ansible validation"
grep -Fq "documentation-validator false" "${MOCK_LOG}" || \
  fail "Repository validator did not forward Hugo applicability"
grep -Fxq "test-suites-validator gateway-backup" "${MOCK_LOG}" || \
  fail "Repository validator did not forward selected test suites"
grep -Fq "Governance-sensitive change" "${MOCK_BIN}/summary.md" || \
  fail "Governance-sensitive changes must be visible in the job summary"

if MOCK_CLASSIFICATION="${mock_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  TERRAFORM_VALIDATOR_BIN="${MOCK_BIN}/terraform-validator" \
  ANSIBLE_VALIDATOR_BIN="${MOCK_BIN}/ansible-validator" \
  DOCUMENTATION_VALIDATOR_BIN="${MOCK_BIN}/documentation-validator" \
  TEST_SUITES_VALIDATOR_BIN="${MOCK_BIN}/test-suites-validator" \
  MOCK_FAIL_MATCH="terraform-validator" \
  GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" base-sha head-sha >/dev/null 2>&1; then
  fail "Repository validator must propagate child validation failures"
fi

invalid_classification="${mock_classification/ansible_applicable=true/ansible_applicable=invalid}"
if MOCK_CLASSIFICATION="${invalid_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" base-sha head-sha >/dev/null 2>&1; then
  fail "Repository validator must reject invalid classifier booleans"
fi

missing_roots_classification="${mock_classification/terraform_roots=terraform\/proxmox,terraform\/oci/terraform_roots=}"
if MOCK_CLASSIFICATION="${missing_roots_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" base-sha head-sha >/dev/null 2>&1; then
  fail "Repository validator must reject applicable Terraform without roots"
fi

# Force the Python branch with real immutable refs while recording child calls.
python_classification="${mock_classification/terraform_applicable=true/terraform_applicable=false}"
python_classification="${python_classification/ansible_applicable=true/ansible_applicable=false}"
python_classification="${python_classification/docs_applicable=true/docs_applicable=false}"
python_classification="${python_classification/python_applicable=false/python_applicable=true}"
python_classification="${python_classification/test_suites=gateway-backup/test_suites=}"
real_git="$(command -v git)"
cat >"${MOCK_BIN}/git" <<EOF
#!/bin/bash
if [[ "\${CI_FIXTURE_GIT_DIFF_EMPTY:-}" == 1 && "\${1:-}" == diff ]]; then exit 0; fi
exec "${real_git}" "\$@"
EOF
chmod +x "${MOCK_BIN}/git"
validation_head=fixture-head
export CI_FIXTURE_GIT_DIFF_EMPTY=1
export PATH="${MOCK_BIN}:${PATH}"
: >"${MOCK_LOG}"
MOCK_CLASSIFICATION="${python_classification}" \
CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
PYTHON_BIN="${MOCK_BIN}/python3" \
GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" "${validation_head}" "${validation_head}" >/dev/null
for peer_suite in jenkins-peer-test.py jenkins-toolchain-unpack-test.py jenkins-peer-repair-test.py; do
  grep -Fxq "python3 tests/ci/${peer_suite}" "${MOCK_LOG}" || fail "validator did not execute ${peer_suite}"
done
if MOCK_CLASSIFICATION="${python_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  PYTHON_BIN="${MOCK_BIN}/python3" \
  MOCK_FAIL_MATCH="jenkins-peer-repair-test.py" \
  GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" "${validation_head}" "${validation_head}" >/dev/null 2>&1; then
  fail "peer regression failure must propagate through repository validation"
fi
grep -Fxq "python3 ${REPOSITORY_ROOT}/tests/ci/jenkins-peer-pipeline-test.py" "${MOCK_LOG}" || \
  fail "validator did not execute jenkins-peer-pipeline-test.py"
if MOCK_CLASSIFICATION="${python_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  PYTHON_BIN="${MOCK_BIN}/python3" \
  MOCK_FAIL_MATCH="jenkins-peer-pipeline-test.py" \
  GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" "${validation_head}" "${validation_head}" >/dev/null 2>&1; then
  fail "peer pipeline contract failure must propagate through repository validation"
fi
grep -Fxq "python3 ${REPOSITORY_ROOT}/tests/ci/jenkins-pr-lane-test.py" "${MOCK_LOG}" || \
  fail "validator did not execute jenkins-pr-lane-test.py"
if MOCK_CLASSIFICATION="${python_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  PYTHON_BIN="${MOCK_BIN}/python3" \
  MOCK_FAIL_MATCH="jenkins-pr-lane-test.py" \
  GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" "${validation_head}" "${validation_head}" >/dev/null 2>&1; then
  fail "PR lane contract failure must propagate through repository validation"
fi
grep -Fxq "python3 ${REPOSITORY_ROOT}/tests/ci/gitea-address-consistency-test.py" "${MOCK_LOG}" || \
  fail "validator did not execute gitea-address-consistency-test.py"
if MOCK_CLASSIFICATION="${python_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  PYTHON_BIN="${MOCK_BIN}/python3" \
  MOCK_FAIL_MATCH="gitea-address-consistency-test.py" \
  GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" "${validation_head}" "${validation_head}" >/dev/null 2>&1; then
  fail "Gitea address contract failure must propagate through repository validation"
fi

grep -Fxq "python3 ${REPOSITORY_ROOT}/tests/ci/jenkins-agent-egress-test.py" "${MOCK_LOG}" || \
  fail "validator did not execute jenkins-agent-egress-test.py"
if MOCK_CLASSIFICATION="${python_classification}" \
  CLASSIFIER_BIN="${MOCK_BIN}/classifier" \
  PYTHON_BIN="${MOCK_BIN}/python3" \
  MOCK_FAIL_MATCH="jenkins-agent-egress-test.py" \
  GITHUB_OUTPUT="" \
  "${REPOSITORY_VALIDATOR}" "${validation_head}" "${validation_head}" >/dev/null 2>&1; then
  fail "egress contract failure must propagate through repository validation"
fi

workflow="${REPOSITORY_ROOT}/.github/workflows/repo-validation.yml"
jenkinsfile="${REPOSITORY_ROOT}/Jenkinsfile"
[[ -f "${workflow}" ]] || fail "repository validation workflow is missing"
assert_file_contains "${workflow}" "types: [opened, synchronize, reopened]"
if grep -Fq "ready_for_review" "${workflow}"; then
  fail "repository validation must not rerun for an unchanged SHA on ready_for_review"
fi
assert_file_contains "${workflow}" 'group: repo-validation-${{ github.event.pull_request.number }}'
assert_file_contains "${workflow}" "cancel-in-progress: true"
assert_file_contains "${workflow}" "name: repo-validation"
assert_file_contains "${workflow}" "contents: read"
assert_file_contains "${workflow}" "persist-credentials: false"
assert_file_contains "${workflow}" 'BASE_SHA: ${{ github.event.pull_request.base.sha }}'
assert_file_contains "${workflow}" 'HEAD_SHA: ${{ github.event.pull_request.head.sha }}'
assert_file_contains "${workflow}" 'scripts/ci/validate-repository.sh "${BASE_SHA}" "${HEAD_SHA}"'
assert_file_contains "${workflow}" 'scripts/ci/classify-pr.sh "${BASE_SHA}" "${HEAD_SHA}"'
assert_file_contains "${workflow}" "if: steps.classify.outputs.terraform_applicable == 'true'"
assert_file_contains "${workflow}" "if: steps.classify.outputs.hugo_applicable == 'true'"
assert_file_contains "${workflow}" "if: steps.classify.outputs.ansible_applicable == 'true'"
assert_file_contains "${workflow}" "path: ansible/collections"
assert_file_contains "${workflow}" "if: steps.classify.outputs.test_suites != ''"
assert_file_contains "${workflow}" "run: scripts/setup-dev-env.sh"
assert_file_contains "${workflow}" "REPO_VALIDATION_REQUIRE_ALL: '1'"
assert_file_contains "${workflow}" "if: steps.classify.outputs.ansible_applicable == 'true' || steps.classify.outputs.python_applicable == 'true'"
assert_file_contains "${workflow}" "sudo apt-get install -y -qq --no-install-recommends nftables"
assert_file_contains "${workflow}" "REPO_VALIDATION_ALLOW_ROOT: '1'"
assert_file_contains "${workflow}" "key: \${{ runner.os }}-ansible-collections-\${{ hashFiles('ansible/requirements.yml') }}"
grep -Fxq '        run: tests/ci/review-policy-gate-test.sh' "${workflow}" || {
  fail "repository validation must run the local review policy gate contract test without arguments"
}
if grep -Eq 'agent-project-bootstrap|\.governance-runtime|validate-review-verdict\.sh|evaluate-ai-review-gate\.sh' "${workflow}"; then
  fail "repository validation workflow must not set up or invoke an external governance runtime"
fi

if grep -Eq '^[[:space:]]*uses:' "${workflow}" && \
  grep -Ev '^[[:space:]]*uses:[[:space:]]+[^@[:space:]]+@[0-9a-f]{40}([[:space:]]+#.*)?$' \
    < <(grep -E '^[[:space:]]*uses:' "${workflow}") | grep -q .; then
  fail "every third-party Action must use a full commit SHA"
fi

if grep -Eq 'pull_request_target|secrets\.|[[:space:]][a-z-]+:[[:space:]]*write' \
  "${workflow}"; then
  fail "repository validation workflow contains a privileged trigger, secret, or write permission"
fi

if grep -Eiq 'terraform[[:space:]]+(plan|apply)|ansible-playbook|deploy-pages|upload-pages|docker[[:space:]]+push' \
  "${workflow}"; then
  fail "repository validation workflow contains a deploy, publish, plan, or apply command"
fi

# The collections cache is keyed on this manifest's hash, so every entry must
# pin its version; a floating requirement would let the cache freeze whatever
# version happened to be resolved first.
unpinned_collections="$(awk '
  /^[[:space:]]*-[[:space:]]*name:/ { name = $0; pinned = 0; next }
  /^[[:space:]]*version:/ { pinned = 1; next }
  { if (name != "" && !pinned) print name; name = "" }
  END { if (name != "" && !pinned) print name }
' "${REPOSITORY_ROOT}/ansible/requirements.yml")"
[[ -z "${unpinned_collections}" ]] || \
  fail "every Ansible collection must pin a version: ${unpinned_collections}"

# main saves the collections cache that PRs restore, so its key must be the
# repo-validation key character for character, and it stays read-only.
cache_workflow="${REPOSITORY_ROOT}/.github/workflows/refresh-ansible-collections-cache.yml"
collections_key="$(grep -E '^[[:space:]]*key:.*ansible-collections-' "${workflow}" | sed -E 's/^[[:space:]]*//')"
[[ -n "${collections_key}" ]] || fail "repo-validation must cache Ansible collections"
grep -Fxq "          ${collections_key}" "${cache_workflow}" || \
  fail "refresh-ansible-collections-cache must save under the repo-validation key: ${collections_key}"
assert_file_contains "${cache_workflow}" "path: ansible/collections"
assert_file_contains "${cache_workflow}" "branches: [main]"
assert_file_contains "${cache_workflow}" "persist-credentials: false"
if grep -Ev '^[[:space:]]*uses:[[:space:]]+[^@[:space:]]+@[0-9a-f]{40}([[:space:]]+#.*)?$' \
    < <(grep -E '^[[:space:]]*uses:' "${cache_workflow}") | grep -q .; then
  fail "refresh-ansible-collections-cache must pin every Action to a full commit SHA"
fi
if grep -Eq '^[[:space:]]*pull_request(_target)?:|secrets\.|[[:space:]][a-z-]+:[[:space:]]*write' "${cache_workflow}"; then
  fail "refresh-ansible-collections-cache must run only on main, without secrets or write permissions"
fi

assert_file_contains "${jenkinsfile}" "stage('Approval - Terraform Apply')"
assert_file_contains "${jenkinsfile}" "Review the Terraform plan above. Proceed with apply?"
assert_file_contains "${jenkinsfile}" "stage('Approval - Ansible Deploy')"
assert_file_contains "${jenkinsfile}" "Proceed with Ansible deployment?"
input_count="$(grep -c 'input message:' "${jenkinsfile}")"
[[ "${input_count}" -eq 2 ]] || fail "Jenkinsfile must retain exactly two deployment input gates"

if grep -Eq 'NEEDS_TF_ESXI|workspaces.add\('\''esxi'\''\)' "${jenkinsfile}"; then
  fail "retired ESXi must not be initialized or refreshed by Jenkins"
fi
if grep -Fq "build job: 'ESXi-Provisioning'" "${REPOSITORY_ROOT}/Jenkinsfile-webhook-router"; then
  fail "retired ESXi must not route to provisioning"
fi

echo "PASS: repository validation fixtures"
