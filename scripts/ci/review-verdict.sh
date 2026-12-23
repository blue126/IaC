#!/bin/bash
# Validate, evaluate and summarise a structured Claude review verdict.
#
#   review-verdict.sh validate VERDICT_FILE   upstream state + schema checks
#   review-verdict.sh evaluate VERDICT_FILE   exit 0 pass, 10 needs_fix, 11 human_required
#   review-verdict.sh summary VERDICT_FILE HEAD_SHA
#                                             Markdown for the Jenkins build summary
#
# validate also requires REVIEW_RESULT=success and REVIEW_CONCLUSION=success,
# as the review-verdict job of .github/workflows/claude-review.yml does. On
# GitHub, human_required and needs_fix go on to a human-approved review-override
# environment; this script has no override and exits 11 / 10 for them.
# The jq filter is the one inlined in that workflow; tests/ci/review-policy-gate-test.sh
# runs both on the same fixtures until the workflow is removed (migration PR-B).

set -euo pipefail

fail() {
  echo "$*" >&2
  exit 1
}

validate() {
  local verdict_file="$1"

  [[ "${REVIEW_RESULT:-}" == "success" ]] || fail "Claude review job did not succeed: ${REVIEW_RESULT:-}"
  [[ "${REVIEW_CONCLUSION:-}" == "success" ]] || fail "Claude review conclusion is missing, redacted, or unsuccessful"
  [[ -s "${verdict_file}" ]] || fail "Claude verdict is empty or was redacted from the job output"

  jq -e '
    def valid_string($maximum):
      if type == "string" then length >= 1 and length <= $maximum else false end;
    def valid_path:
      (valid_string(512))
      and (startswith("/") | not)
      and (split("/") | all(.[]; . != "" and . != "." and . != ".."));
    def valid_finding:
      type == "object"
      and (keys | sort == ["actionable", "fingerprint", "path", "severity", "summary"])
      and (.fingerprint | valid_string(256))
      and (.severity == "blocking" or .severity == "non_blocking")
      and (.actionable | type == "boolean")
      and (.path | valid_path)
      and (.summary | valid_string(2000));
    type == "object"
    and (keys | sort == ["findings", "status"])
    and (.status == "pass" or .status == "needs_fix" or .status == "human_required")
    and (.findings | type == "array" and length <= 20 and all(.[]; valid_finding))
    and ([.findings[].fingerprint] | length == (unique | length))
    and (
      if .status == "pass" then
        all(.findings[]; .severity != "blocking")
      elif .status == "needs_fix" then
        any(.findings[]; .severity == "blocking" and .actionable)
      else true
      end
    )
  ' "${verdict_file}" >/dev/null || fail "Claude verdict failed schema validation"
}

evaluate() {
  local status

  status="$(jq -er '.status' "$1")"
  case "${status}" in
    pass) exit 0 ;;
    needs_fix) exit 10 ;;
    human_required) exit 11 ;;
    *) fail "Validated verdict has an unknown status: ${status}" ;;
  esac
}

summary() {
  local verdict_file="$1"
  local head_sha="$2"

  [[ "${head_sha}" =~ ^[0-9a-f]{40}$ ]] || fail "summary needs a 40-character head SHA"
  # Escaped like the GitHub comment renderer: the summary is shown as HTML.
  jq -r --arg sha "${head_sha}" '
    def safe:
      gsub("[\\r\\n]+"; " ")
      | gsub("@"; "&#64;")
      | @html;
    [
      "## Claude Review",
      "",
      ("- Head: `" + $sha + "`"),
      ("- Status: `" + .status + "`"),
      ""
    ]
    + if (.findings | length) == 0 then
        ["No findings."]
      else
        ["### Findings", "", "<ul>"]
        + [.findings[] |
            "<li><strong>" + (.severity | safe) + "</strong> "
            + "<code>" + (.path | safe) + "</code> — "
            + (.summary | safe) + " "
            + "(<code>" + (.fingerprint | safe) + "</code>; actionable: "
            + (.actionable | tostring) + ")</li>"
          ]
        + ["</ul>"]
      end
    | join("\n")
  ' "${verdict_file}"
}

command -v jq >/dev/null 2>&1 || fail "jq is required"
case "${1:-}" in
  validate)
    [[ $# -eq 2 ]] || fail "usage: review-verdict.sh validate VERDICT_FILE"
    validate "$2"
    ;;
  evaluate)
    [[ $# -eq 2 ]] || fail "usage: review-verdict.sh evaluate VERDICT_FILE"
    evaluate "$2"
    ;;
  summary)
    [[ $# -eq 3 ]] || fail "usage: review-verdict.sh summary VERDICT_FILE HEAD_SHA"
    summary "$2" "$3"
    ;;
  *)
    fail "usage: review-verdict.sh validate|evaluate|summary ..."
    ;;
esac
