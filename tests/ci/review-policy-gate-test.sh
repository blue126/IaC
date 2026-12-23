#!/bin/bash

set -euo pipefail

REPOSITORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WORKFLOW="${REPOSITORY_ROOT}/.github/workflows/claude-review.yml"
REPOSITORY_WORKFLOW="${REPOSITORY_ROOT}/.github/workflows/repo-validation.yml"
FIXTURE_DIR="$(mktemp -d)"

cleanup() {
  rm -rf "${FIXTURE_DIR}"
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

assert_file_lacks() {
  local path="$1"
  local pattern="$2"

  if grep -Eq -- "${pattern}" "${path}"; then
    fail "${path} must not reference: ${pattern}"
  fi
}

assert_step_precedes() {
  local first_step="$1"
  local second_step="$2"
  local first_line
  local second_line

  first_line="$(grep -nF "      - name: ${first_step}" "${WORKFLOW}" | cut -d: -f1 | sed -n '1p')"
  second_line="$(grep -nF "      - name: ${second_step}" "${WORKFLOW}" | cut -d: -f1 | sed -n '1p')"
  [[ -n "${first_line}" && -n "${second_line}" && "${first_line}" -lt "${second_line}" ]] || {
    fail "${first_step} must precede ${second_step}"
  }
}

assert_count() {
  local path="$1"
  local pattern="$2"
  local expected="$3"
  local actual

  actual="$(grep -Ec -- "${pattern}" "${path}" || true)"
  [[ "${actual}" -eq "${expected}" ]] || {
    fail "${path} must contain ${expected} matches for ${pattern}, got ${actual}"
  }
}

extract_run_step() {
  local step_name="$1"
  local output_path="$2"

  awk -v target="      - name: ${step_name}" '
    $0 == target { found = 1; next }
    found && $0 == "        run: |" { capture = 1; next }
    capture && /^      - name:/ { exit }
    capture && $0 != "" && substr($0, 1, 10) != "          " { exit }
    capture {
      sub(/^          /, "")
      print
    }
  ' "${WORKFLOW}" > "${output_path}"
  [[ -s "${output_path}" ]] || fail "unable to extract run step: ${step_name}"
}

run_validator() {
  local verdict_path="$1"
  local review_result="${2-success}"
  local review_conclusion="${3-success}"

  RUNNER_TEMP="${FIXTURE_DIR}" \
    REVIEW_RESULT="${review_result}" \
    REVIEW_CONCLUSION="${review_conclusion}" \
    STRUCTURED_OUTPUT="$(<"${verdict_path}")" \
    bash "${validator_script}"
}

run_evaluator() {
  : > "${FIXTURE_DIR}/github-output"
  GITHUB_OUTPUT="${FIXTURE_DIR}/github-output" \
    STRUCTURED_OUTPUT="$(<"$1")" bash "${evaluator_script}"
}

# Run the final review-policy-gate decision with VERDICT_RESULT, VERDICT_STATUS
# and OVERRIDE_RESULT; prints the exit status.
run_policy() {
  local status=0

  VERDICT_RESULT="$1" VERDICT_STATUS="$2" OVERRIDE_RESULT="$3" \
    bash "${policy_script}" >/dev/null 2>&1 || status=$?
  printf '%s\n' "${status}"
}

# scripts/ci/review-verdict.sh: the same checks for the Jenkins review lane.
VERDICT_SCRIPT="${REPOSITORY_ROOT}/scripts/ci/review-verdict.sh"

run_script_validator() {
  local verdict_path="$1"
  local review_result="${2-success}"
  local review_conclusion="${3-success}"

  REVIEW_RESULT="${review_result}" REVIEW_CONCLUSION="${review_conclusion}" \
    bash "${VERDICT_SCRIPT}" validate "${verdict_path}"
}

run_script_evaluator() {
  bash "${VERDICT_SCRIPT}" evaluate "$1"
}

# The workflow validator and the script must agree on every fixture.
assert_same_validation() {
  local verdict_path="$1"
  local label="$2"
  local workflow_status=0
  local script_status=0

  run_validator "${verdict_path}" "${@:3}" >/dev/null 2>&1 || workflow_status=1
  run_script_validator "${verdict_path}" "${@:3}" >/dev/null 2>&1 || script_status=1
  [[ "${workflow_status}" -eq "${script_status}" ]] || {
    fail "workflow and review-verdict.sh disagree on ${label}: ${workflow_status} vs ${script_status}"
  }
}

write_verdict() {
  local path="$1"
  local status="$2"
  local findings="$3"

  jq -n --arg status "${status}" --argjson findings "${findings}" \
    '{status:$status,findings:$findings}' > "${path}"
}

[[ -f "${WORKFLOW}" ]] || fail "Claude Review workflow is missing"
[[ -x "${VERDICT_SCRIPT}" ]] || fail "scripts/ci/review-verdict.sh is missing or not executable"
[[ ! -e "${REPOSITORY_ROOT}/.github/workflows/claude-code-review.yml" ]] || {
  fail "legacy Claude comment workflow must be removed"
}
[[ ! -e "${REPOSITORY_ROOT}/.github/workflows/ai-review-gate.yml" ]] || {
  fail "legacy AI review gate workflow must be removed"
}
command -v jq >/dev/null 2>&1 || fail "jq is required"

assert_file_contains "${WORKFLOW}" "name: Claude Review"
assert_file_contains "${WORKFLOW}" "types: [opened, synchronize, ready_for_review, reopened]"
assert_file_contains "${WORKFLOW}" 'group: claude-review-${{ github.event.pull_request.number }}'
assert_file_contains "${WORKFLOW}" 'if: github.event.pull_request.draft == false'
assert_file_contains "${WORKFLOW}" 'if: ${{ always() && github.event.pull_request.draft == false }}'
assert_file_contains "${WORKFLOW}" "name: claude-review"
assert_file_contains "${WORKFLOW}" "name: review-policy-gate"
assert_file_contains "${WORKFLOW}" "name: review-verdict"
assert_file_contains "${WORKFLOW}" "name: human-override"
assert_file_contains "${WORKFLOW}" "needs: claude-review"
assert_file_contains "${WORKFLOW}" "needs: [review-verdict, human-override]"
assert_file_contains "${WORKFLOW}" 'verdict: ${{ steps.export-verdict.outputs.verdict }}'
assert_file_contains "${WORKFLOW}" 'STRUCTURED_OUTPUT: ${{ needs.claude-review.outputs.verdict }}'
assert_file_contains "${WORKFLOW}" 'REVIEW_RESULT: ${{ needs.claude-review.result }}'
assert_file_contains "${WORKFLOW}" '${{ github.event.pull_request.base.sha }}'
assert_file_contains "${WORKFLOW}" '"required":["status","findings"]'
assert_file_lacks "${WORKFLOW}" '"repository"|"pull_request"|"reviewed_sha"'
assert_file_contains "${WORKFLOW}" "maxItems\":20"
assert_file_contains "${WORKFLOW}" "maxLength\":512"
assert_file_contains "${WORKFLOW}" 'marker="<!-- claude-review-head:${HEAD_SHA} -->"'
assert_file_contains "${WORKFLOW}" 'github-actions[bot]'
assert_file_contains "${WORKFLOW}" "Claude verdict is empty or was redacted"
assert_file_contains "${WORKFLOW}" "persist-credentials: false"
assert_file_contains "${WORKFLOW}" "Validated verdict has an unknown status"
assert_file_contains "${WORKFLOW}" "required check of the Protect main ruleset"
assert_file_lacks "${WORKFLOW}" "not a required check"
assert_count "${WORKFLOW}" 'uses: anthropics/claude-code-action@' 1
# --field expands {owner}/{repo}/{branch} placeholders through git, which the
# renderer job has no checkout for; findings may quote such API paths.
assert_count "${WORKFLOW}" '--raw-field body="\$\{comment_body\}"' 2
assert_file_lacks "${WORKFLOW}" '--field body='

assert_count "${WORKFLOW}" '^[[:space:]]+github_token:[[:space:]]+\$\{\{ github\.token \}\}' 1
assert_file_lacks "${WORKFLOW}" 'agent-project-bootstrap|\.governance-runtime|validate-review-verdict\.sh|evaluate-ai-review-gate\.sh'
assert_file_lacks "${REPOSITORY_WORKFLOW}" 'agent-project-bootstrap|\.governance-runtime'
assert_step_precedes "Validate structured verdict" "Render current HEAD review comment"
assert_step_precedes "Render current HEAD review comment" "Evaluate structured verdict"
assert_file_contains "${REPOSITORY_WORKFLOW}" "Run review policy gate contract tests"
grep -Fxq '        run: tests/ci/review-policy-gate-test.sh' "${REPOSITORY_WORKFLOW}" || {
  fail "repository validation must invoke the local review policy gate test without arguments"
}

# Slice one job: from its header to the next job header.
job_block() {
  awk -v target="  $1:" '
    $0 == target { found = 1; print; next }
    found && /^  [a-z][a-z-]*:$/ { exit }
    found { print }
  ' "${WORKFLOW}"
}

claude_job="$(job_block claude-review)"
verdict_job="$(job_block review-verdict)"
override_job="$(job_block human-override)"
gate_job="$(job_block review-policy-gate)"
[[ -n "${claude_job}" && -n "${verdict_job}" && -n "${override_job}" && -n "${gate_job}" ]] || {
  fail "workflow must define claude-review, review-verdict, human-override and review-policy-gate jobs"
}

if grep -Eq 'id-token:[[:space:]]*write|[[:space:]][a-z-]+:[[:space:]]*write' <<< "${claude_job}"; then
  fail "Claude review job must not have OIDC or GitHub write permission"
fi
grep -Fq "pull-requests: write" <<< "${verdict_job}" || fail "deterministic renderer must have PR comment permission"
if grep -Eq 'CLAUDE_CODE_OAUTH_TOKEN|id-token:[[:space:]]*write|contents:[[:space:]]*write|issues:[[:space:]]*write|actions:[[:space:]]*write|checks:[[:space:]]*write' <<< "${verdict_job}"; then
  fail "review-verdict must receive only the documented pull-request comment write permission"
fi
grep -Fq 'status: ${{ steps.evaluate-verdict.outputs.status }}' <<< "${verdict_job}" || {
  fail "review-verdict must export the evaluated status"
}

# human-override: only human_required and needs_fix, behind the review-override environment.
grep -Fxq '    environment: review-override' <<< "${override_job}" || {
  fail "human-override must run in the review-override environment"
}
grep -Fxq "    if: \${{ needs.review-verdict.outputs.status == 'human_required' || needs.review-verdict.outputs.status == 'needs_fix' }}" <<< "${override_job}" || {
  fail "human-override must run only for human_required and needs_fix verdicts"
}
grep -Fxq '    needs: review-verdict' <<< "${override_job}" || fail "human-override must depend on review-verdict"
if grep -Eq 'always\(\)|CLAUDE_CODE_OAUTH_TOKEN|secrets\.|:[[:space:]]*write' <<< "${override_job}"; then
  fail "human-override must not run after a failed verdict or receive secrets or write permission"
fi
grep -Fq 'actions/runs/${RUN_ID}/approvals' <<< "${override_job}" || {
  fail "human-override must confirm a recorded approval for this run"
}

# review-policy-gate: the required check, deciding from job results only.
grep -Fxq '    permissions: {}' <<< "${gate_job}" || fail "review-policy-gate must have no token permissions"
if grep -Eq 'CLAUDE_CODE_OAUTH_TOKEN|secrets\.|environment:' <<< "${gate_job}"; then
  fail "review-policy-gate must not receive secrets or an environment"
fi

if grep -Eq '^[[:space:]]*uses:' "${WORKFLOW}" && \
  grep -Ev '^[[:space:]]*uses:[[:space:]]+[^@[:space:]]+@[0-9a-f]{40}([[:space:]]+#.*)?$' \
    < <(grep -E '^[[:space:]]*uses:' "${WORKFLOW}") | grep -q .; then
  fail "all Claude Review actions must be pinned to full commit SHAs"
fi

validator_script="${FIXTURE_DIR}/validate-structured-verdict.sh"
evaluator_script="${FIXTURE_DIR}/evaluate-structured-verdict.sh"
renderer_script="${FIXTURE_DIR}/render-review-comment.sh"
extract_run_step "Validate structured verdict" "${validator_script}"
extract_run_step "Evaluate structured verdict" "${evaluator_script}"
policy_script="${FIXTURE_DIR}/apply-review-policy.sh"
override_script="${FIXTURE_DIR}/confirm-human-approval.sh"
extract_run_step "Render current HEAD review comment" "${renderer_script}"
extract_run_step "Apply review policy" "${policy_script}"
extract_run_step "Confirm human approval of this run" "${override_script}"
bash -n "${validator_script}"
bash -n "${evaluator_script}"
bash -n "${renderer_script}"
bash -n "${policy_script}"
bash -n "${override_script}"

pass_verdict="${FIXTURE_DIR}/pass.json"
needs_fix_verdict="${FIXTURE_DIR}/needs-fix.json"
human_required_verdict="${FIXTURE_DIR}/human-required.json"
write_verdict "${pass_verdict}" pass '[]'
write_verdict "${needs_fix_verdict}" needs_fix \
  '[{"fingerprint":"blocking-1","severity":"blocking","actionable":true,"path":"scripts/example.sh","summary":"A concrete blocking issue"}]'
write_verdict "${human_required_verdict}" human_required \
  '[{"fingerprint":"ambiguous-1","severity":"blocking","actionable":false,"path":"docs/example.md","summary":"A blocking concern needs human judgment"}]'
pass_with_advisory_verdict="${FIXTURE_DIR}/pass-with-advisory.json"
write_verdict "${pass_with_advisory_verdict}" pass \
  '[{"fingerprint":"advisory-1","severity":"non_blocking","actionable":true,"path":"docs/example.md","summary":"A non-blocking suggestion"}]'

run_validator "${pass_verdict}" >/dev/null || fail "valid pass verdict must validate"
run_evaluator "${pass_verdict}" >/dev/null || fail "pass verdict must exit 0"
grep -Fxq 'status=pass' "${FIXTURE_DIR}/github-output" || fail "pass verdict must export status=pass"
run_validator "${pass_with_advisory_verdict}" >/dev/null || fail "pass verdict with an advisory must validate"
run_evaluator "${pass_with_advisory_verdict}" >/dev/null || fail "pass verdict with an advisory must exit 0"
run_validator "${needs_fix_verdict}" >/dev/null || fail "valid needs_fix verdict must validate"
run_evaluator "${needs_fix_verdict}" >/dev/null || fail "needs_fix verdict must continue to human-override"
grep -Fxq 'status=needs_fix' "${FIXTURE_DIR}/github-output" || {
  fail "needs_fix verdict must export status=needs_fix"
}
run_validator "${human_required_verdict}" >/dev/null || fail "valid human_required verdict must validate"
run_evaluator "${human_required_verdict}" >/dev/null || fail "human_required verdict must continue to human-override"
grep -Fxq 'status=human_required' "${FIXTURE_DIR}/github-output" || {
  fail "human_required verdict must export status=human_required"
}

# Final gate decision: only pass, or human_required/needs_fix with an approved override.
for expectation in \
  'success|pass|skipped|0' \
  'success|human_required|success|0' \
  'success|human_required|skipped|11' \
  'success|human_required|failure|11' \
  'success|human_required|cancelled|11' \
  'failure||skipped|1' \
  'failure|human_required|success|1' \
  'skipped||skipped|1' \
  'cancelled||skipped|1' \
  'success||skipped|1' \
  'success|needs_fix|success|0' \
  'success|needs_fix|skipped|11' \
  'success|needs_fix|failure|11' \
  'success|needs_fix|cancelled|11' \
  'failure|needs_fix|success|1'; do
  IFS='|' read -r verdict_result verdict_status override_result expected <<< "${expectation}"
  actual="$(run_policy "${verdict_result}" "${verdict_status}" "${override_result}")"
  [[ "${actual}" -eq "${expected}" ]] || {
    fail "gate ${verdict_result}/${verdict_status:-none}/${override_result} must exit ${expected}, got ${actual}"
  }
done

for verdict in "${pass_verdict}" "${pass_with_advisory_verdict}" "${needs_fix_verdict}" "${human_required_verdict}"; do
  run_script_validator "${verdict}" >/dev/null || fail "review-verdict.sh must validate ${verdict##*/}"
  assert_same_validation "${verdict}" "${verdict##*/}"
done
run_script_evaluator "${pass_verdict}" >/dev/null || fail "review-verdict.sh: pass verdict must exit 0"
for expectation in "${needs_fix_verdict}|10" "${human_required_verdict}|11"; do
  IFS='|' read -r verdict expected <<< "${expectation}"
  set +e
  run_script_evaluator "${verdict}" >/dev/null 2>&1
  status=$?
  set -e
  [[ ${status} -eq ${expected} ]] || fail "review-verdict.sh: ${verdict##*/} must exit ${expected}, got ${status}"
done

human_required_actionable_verdict="${FIXTURE_DIR}/human-required-actionable.json"
jq '.status = "human_required"' "${needs_fix_verdict}" > "${human_required_actionable_verdict}"
run_validator "${human_required_actionable_verdict}" >/dev/null || {
  fail "human_required verdict may retain an actionable blocking finding"
}

invalid_verdict="${FIXTURE_DIR}/invalid.json"
for invalid_case in extra-top-level invalid-finding unknown-severity duplicate-fingerprint absolute-path parent-path oversized-path oversized-fingerprint oversized-summary too-many-findings inconsistent-pass inconsistent-needs-fix malformed empty bad-upstream; do
  case "${invalid_case}" in
    extra-top-level)
      jq '.repository = "blue126/IaC"' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    invalid-finding)
      jq '.findings = [{"fingerprint":7,"severity":"blocking","actionable":"yes","path":"docs/example.md","summary":"Bad types"}]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    unknown-severity)
      jq '.findings = [{"fingerprint":"unknown-severity","severity":"unexpected","actionable":false,"path":"docs/example.md","summary":"Unknown severity"}]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    duplicate-fingerprint)
      jq '.findings = [
        {"fingerprint":"duplicate","severity":"non_blocking","actionable":true,"path":"docs/one.md","summary":"One"},
        {"fingerprint":"duplicate","severity":"non_blocking","actionable":false,"path":"docs/two.md","summary":"Two"}
      ]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    absolute-path)
      jq '.findings = [{"fingerprint":"absolute","severity":"non_blocking","actionable":true,"path":"/etc/passwd","summary":"Illegal path"}]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    parent-path)
      jq '.findings = [{"fingerprint":"parent","severity":"non_blocking","actionable":true,"path":"docs/../secret","summary":"Illegal path"}]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    oversized-path)
      jq --arg path "$(printf 'a%.0s' {1..513})" '.findings = [{"fingerprint":"oversized","severity":"non_blocking","actionable":true,"path":$path,"summary":"Oversized path"}]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    oversized-fingerprint)
      jq --arg fingerprint "$(printf 'a%.0s' {1..257})" '.findings = [{"fingerprint":$fingerprint,"severity":"non_blocking","actionable":true,"path":"docs/example.md","summary":"Oversized fingerprint"}]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    oversized-summary)
      jq --arg summary "$(printf 'a%.0s' {1..2001})" '.findings = [{"fingerprint":"summary","severity":"non_blocking","actionable":true,"path":"docs/example.md","summary":$summary}]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    too-many-findings)
      jq '.findings = [range(0; 21) | {fingerprint:("finding-" + tostring),severity:"non_blocking",actionable:true,path:"docs/example.md",summary:"Too many"}]' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    inconsistent-pass)
      jq '.status = "pass"' "${needs_fix_verdict}" > "${invalid_verdict}"
      ;;
    inconsistent-needs-fix)
      jq '.status = "needs_fix" | .findings = []' "${pass_verdict}" > "${invalid_verdict}"
      ;;
    malformed)
      printf '%s\n' '{"status":"pass"}' > "${invalid_verdict}"
      ;;
    empty)
      : > "${invalid_verdict}"
      ;;
    bad-upstream)
      cp "${pass_verdict}" "${invalid_verdict}"
      ;;
  esac

  if [[ "${invalid_case}" == "bad-upstream" ]]; then
    if run_validator "${invalid_verdict}" failure success >/dev/null 2>&1; then
      fail "failed upstream review must fail before validation"
    fi
    if run_script_validator "${invalid_verdict}" failure success >/dev/null 2>&1; then
      fail "review-verdict.sh: failed upstream review must fail before validation"
    fi
  else
    if run_validator "${invalid_verdict}" >/dev/null 2>&1; then
      fail "${invalid_case} verdict must fail local validation"
    fi
    if run_script_validator "${invalid_verdict}" >/dev/null 2>&1; then
      fail "review-verdict.sh: ${invalid_case} verdict must fail validation"
    fi
    assert_same_validation "${invalid_verdict}" "${invalid_case}"
  fi
done

for upstream_case in 'skipped|success' 'success|failure' 'success|' 'success|redacted'; do
  IFS='|' read -r review_result review_conclusion <<< "${upstream_case}"
  if run_validator "${pass_verdict}" "${review_result}" "${review_conclusion}" >/dev/null 2>&1; then
    fail "upstream state must fail before local validation: ${upstream_case}"
  fi
  if run_script_validator "${pass_verdict}" "${review_result}" "${review_conclusion}" >/dev/null 2>&1; then
    fail "review-verdict.sh: upstream state must fail before validation: ${upstream_case}"
  fi
done

mock_bin="${FIXTURE_DIR}/bin"
mock_log="${FIXTURE_DIR}/gh.log"
mkdir -p "${mock_bin}"
cat > "${mock_bin}/gh" <<'SH'
#!/bin/bash
set -euo pipefail
if [[ " $* " == *" --paginate "* ]]; then
  printf '%s\n' "${MOCK_COMMENT_ID:-}"
  exit 0
fi
method=""
body=""
previous=""
for argument in "$@"; do
  if [[ "${previous}" == "--method" ]]; then method="${argument}"; fi
  if [[ "${argument}" == body=* ]]; then body="${argument#body=}"; fi
  previous="${argument}"
done
{
  printf 'method=%s\n' "${method}"
  printf 'body=%s\n' "${body}"
  printf '%s\n' '--END--'
} >> "${MOCK_LOG}"
SH
chmod +x "${mock_bin}/gh"

: > "${mock_log}"
PATH="${mock_bin}:${PATH}" MOCK_LOG="${mock_log}" MOCK_COMMENT_ID="" \
  RUNNER_TEMP="${FIXTURE_DIR}" REPOSITORY="blue126/IaC" PULL_REQUEST="27" \
  HEAD_SHA="0123456789abcdef0123456789abcdef01234567" \
  STRUCTURED_OUTPUT="$(<"${pass_verdict}")" bash "${renderer_script}"
grep -Fq 'method=POST' "${mock_log}" || fail "renderer must create the first HEAD comment"

renderer_verdict="${FIXTURE_DIR}/renderer.json"
write_verdict "${renderer_verdict}" pass \
  '[{"fingerprint":"advisory-1","severity":"non_blocking","actionable":false,"path":"docs/unsafe.md","summary":"Review <img src=x> @octocat"}]'
run_validator "${renderer_verdict}" >/dev/null || fail "renderer fixture must validate"
: > "${mock_log}"
PATH="${mock_bin}:${PATH}" MOCK_LOG="${mock_log}" MOCK_COMMENT_ID="123" \
  RUNNER_TEMP="${FIXTURE_DIR}" REPOSITORY="blue126/IaC" PULL_REQUEST="27" \
  HEAD_SHA="0123456789abcdef0123456789abcdef01234567" \
  STRUCTURED_OUTPUT="$(<"${renderer_verdict}")" bash "${renderer_script}"
grep -Fq 'method=PATCH' "${mock_log}" || fail "renderer must update an existing HEAD comment"
grep -Fq '&lt;img src=x&gt;' "${mock_log}" || fail "renderer must HTML-escape finding content"
grep -Fq '&amp;#64;octocat' "${mock_log}" || fail "renderer must neutralize user mentions"
grep -Fq 'actionable: false' "${mock_log}" || fail "renderer must display actionable state"

: > "${mock_log}"
PATH="${mock_bin}:${PATH}" MOCK_LOG="${mock_log}" MOCK_COMMENT_ID="" \
  RUNNER_TEMP="${FIXTURE_DIR}" REPOSITORY="blue126/IaC" PULL_REQUEST="27" \
  HEAD_SHA="0123456789abcdef0123456789abcdef01234567" \
  STRUCTURED_OUTPUT="$(<"${human_required_verdict}")" bash "${renderer_script}"
grep -Fq 'review-override' "${mock_log}" || fail "human_required comment must explain the review-override approval"
: > "${mock_log}"
PATH="${mock_bin}:${PATH}" MOCK_LOG="${mock_log}" MOCK_COMMENT_ID="" \
  RUNNER_TEMP="${FIXTURE_DIR}" REPOSITORY="blue126/IaC" PULL_REQUEST="27" \
  HEAD_SHA="0123456789abcdef0123456789abcdef01234567" \
  STRUCTURED_OUTPUT="$(<"${needs_fix_verdict}")" bash "${renderer_script}"
grep -Fq 'review-override' "${mock_log}" || fail "needs_fix comment must explain the false-positive override"
grep -Fq 'false positive' "${mock_log}" || fail "needs_fix override must be limited to verified false positives"
: > "${mock_log}"
PATH="${mock_bin}:${PATH}" MOCK_LOG="${mock_log}" MOCK_COMMENT_ID="" \
  RUNNER_TEMP="${FIXTURE_DIR}" REPOSITORY="blue126/IaC" PULL_REQUEST="27" \
  HEAD_SHA="0123456789abcdef0123456789abcdef01234567" \
  STRUCTURED_OUTPUT="$(<"${pass_verdict}")" bash "${renderer_script}"
if grep -Fq 'review-override' "${mock_log}"; then
  fail "pass comment must not offer a human override"
fi

# The approval check filters the run's review history with the step's jq.
approvals_bin="${FIXTURE_DIR}/approvals-bin"
mkdir -p "${approvals_bin}"
cat > "${approvals_bin}/gh" <<'SH'
#!/bin/bash
set -euo pipefail
[[ "$2" == "repos/blue126/IaC/actions/runs/42/approvals" && "$3" == "--jq" ]] || exit 3
jq -r "$4" <<< "${MOCK_APPROVALS}"
SH
chmod +x "${approvals_bin}/gh"

run_override_check() {
  PATH="${approvals_bin}:${PATH}" REPOSITORY="blue126/IaC" RUN_ID="42" \
    MOCK_APPROVALS="$1" bash "${override_script}" >/dev/null 2>&1
}

run_override_check '[{"state":"approved","environments":[{"name":"review-override"}],"user":{"login":"blue126"}}]' || {
  fail "a recorded review-override approval must pass the override check"
}
for approvals in \
  '[]' \
  '[{"state":"rejected","environments":[{"name":"review-override"}],"user":{"login":"blue126"}}]' \
  '[{"state":"approved","environments":[{"name":"github-pages"}],"user":{"login":"blue126"}}]'; do
  if run_override_check "${approvals}"; then
    fail "override check must fail without an approved review-override entry: ${approvals}"
  fi
done

summary="$(bash "${VERDICT_SCRIPT}" summary "${renderer_verdict}" 0123456789abcdef0123456789abcdef01234567)"
grep -Fq '&lt;img src=x&gt;' <<< "${summary}" || fail "review-verdict.sh summary must HTML-escape finding content"
grep -Fq '&amp;#64;octocat' <<< "${summary}" || fail "review-verdict.sh summary must neutralize user mentions"
grep -Fq -- '- Status: `pass`' <<< "${summary}" || fail "review-verdict.sh summary must show the status"
if bash "${VERDICT_SCRIPT}" summary "${renderer_verdict}" not-a-sha >/dev/null 2>&1; then
  fail "review-verdict.sh summary must refuse a malformed head SHA"
fi

echo "Review policy gate contract tests passed"
