#!/bin/bash

set -euo pipefail

REPOSITORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FIXTURE_DIR="$(mktemp -d)"

cleanup() {
  rm -rf "${FIXTURE_DIR}"
}
trap cleanup EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# scripts/ci/review-verdict.sh decides the Jenkins review lane (ci/jenkins/Jenkinsfile-pr-review).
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

write_verdict() {
  local path="$1"
  local status="$2"
  local findings="$3"

  jq -n --arg status "${status}" --argjson findings "${findings}" \
    '{status:$status,findings:$findings}' > "${path}"
}

[[ -x "${VERDICT_SCRIPT}" ]] || fail "scripts/ci/review-verdict.sh is missing or not executable"
command -v jq >/dev/null 2>&1 || fail "jq is required"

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

for verdict in "${pass_verdict}" "${pass_with_advisory_verdict}" "${needs_fix_verdict}" "${human_required_verdict}"; do
  run_script_validator "${verdict}" >/dev/null || fail "review-verdict.sh must validate ${verdict##*/}"
done
run_script_evaluator "${pass_verdict}" >/dev/null || fail "review-verdict.sh: pass verdict must exit 0"
run_script_evaluator "${pass_with_advisory_verdict}" >/dev/null || {
  fail "review-verdict.sh: pass verdict with an advisory must exit 0"
}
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
run_script_validator "${human_required_actionable_verdict}" >/dev/null || {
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
    if run_script_validator "${invalid_verdict}" failure success >/dev/null 2>&1; then
      fail "review-verdict.sh: failed upstream review must fail before validation"
    fi
  else
    if run_script_validator "${invalid_verdict}" >/dev/null 2>&1; then
      fail "review-verdict.sh: ${invalid_case} verdict must fail validation"
    fi
  fi
done

for upstream_case in 'skipped|success' 'success|failure' 'success|' 'success|redacted'; do
  IFS='|' read -r review_result review_conclusion <<< "${upstream_case}"
  if run_script_validator "${pass_verdict}" "${review_result}" "${review_conclusion}" >/dev/null 2>&1; then
    fail "review-verdict.sh: upstream state must fail before validation: ${upstream_case}"
  fi
done

renderer_verdict="${FIXTURE_DIR}/renderer.json"
write_verdict "${renderer_verdict}" pass \
  '[{"fingerprint":"advisory-1","severity":"non_blocking","actionable":false,"path":"docs/unsafe.md","summary":"Review <img src=x> @octocat"}]'
run_script_validator "${renderer_verdict}" >/dev/null || fail "renderer fixture must validate"
summary="$(bash "${VERDICT_SCRIPT}" summary "${renderer_verdict}" 0123456789abcdef0123456789abcdef01234567)"
grep -Fq '&lt;img src=x&gt;' <<< "${summary}" || fail "review-verdict.sh summary must HTML-escape finding content"
grep -Fq ' &#64;octocat' <<< "${summary}" || fail "review-verdict.sh summary must neutralize user mentions"
if grep -Fq '@' <<< "${summary}"; then
  fail "review-verdict.sh summary must not contain a raw @"
fi
grep -Fq -- '- Status: `pass`' <<< "${summary}" || fail "review-verdict.sh summary must show the status"
if bash "${VERDICT_SCRIPT}" summary "${renderer_verdict}" not-a-sha >/dev/null 2>&1; then
  fail "review-verdict.sh summary must refuse a malformed head SHA"
fi

echo "Review policy gate contract tests passed"
