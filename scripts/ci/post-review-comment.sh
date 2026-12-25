#!/bin/bash
# Create or update the one Claude review comment on a Gitea pull request.
#
#   post-review-comment.sh SUMMARY_FILE
#
# SUMMARY_FILE is the output of `review-verdict.sh summary`, which escapes the
# model's text. The comment is found by the marker on its first line and by its
# author, so nobody else's comment is ever edited.
#
# Environment:
#   GITEA_API                  API URL of the repository
#   CHANGE_ID                  pull request number
#   REVIEW_GITEA_USER          bot account that owns the token
#   CLAUDE_REVIEW_GITEA_TOKEN  its token (write:issue), passed to curl on stdin
#   BUILD_URL                  Jenkins build linked from the comment (optional)

set -euo pipefail

readonly MARKER='<!-- iac-claude-review -->'

fail() {
  echo "$*" >&2
  exit 1
}

[[ $# -eq 1 ]] || fail "usage: post-review-comment.sh SUMMARY_FILE"
summary_file="$1"
[[ -s "${summary_file}" ]] || fail "The review summary is empty"
[[ "${GITEA_API:-}" =~ ^https?://[^[:space:]]+$ ]] || fail "GITEA_API is not a URL"
[[ "${CHANGE_ID:-}" =~ ^[1-9][0-9]*$ ]] || fail "CHANGE_ID is not a pull request number"
[[ -n "${REVIEW_GITEA_USER:-}" ]] || fail "REVIEW_GITEA_USER is not set"
# The token is written into a curl config line, so refuse quotes and whitespace.
[[ "${CLAUDE_REVIEW_GITEA_TOKEN:-}" =~ ^[A-Za-z0-9_-]+$ ]] || fail "CLAUDE_REVIEW_GITEA_TOKEN is empty or malformed"

work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT

# api OUTPUT CURL_ARGUMENT...; the token never appears in argv.
api() {
  local output="$1"
  shift
  if ! printf 'header = "Authorization: token %s"\n' "${CLAUDE_REVIEW_GITEA_TOKEN}" |
    curl -sS --fail-with-body --connect-timeout 5 --max-time 30 --config - -o "${output}" "$@"; then
    [[ ! -s "${output}" ]] || head -c 500 "${output}" >&2
    fail "Gitea API request failed"
  fi
}

# Gitea 28.5.0 returns every comment at once and ignores page and limit; other
# versions may page. Read until X-Total-Count is reached or a page adds nothing.
# An incomplete list is an error: posting from it could add a second comment.
comments="${work}/comments.json"
echo '[]' > "${comments}"
seen=0
page=1
while :; do
  api "${work}/page.json" -D "${work}/headers" "${GITEA_API}/issues/${CHANGE_ID}/comments?limit=50&page=${page}"
  total="$(tr -d '\r' < "${work}/headers" | awk -F ': *' 'tolower($1) == "x-total-count" { print $2 }')"
  jq -s 'add | unique_by(.id)' "${comments}" "${work}/page.json" > "${work}/merged.json"
  mv "${work}/merged.json" "${comments}"
  count="$(jq length "${comments}")"
  if [[ "${total}" =~ ^[0-9]+$ && "${count}" -ge "${total}" ]]; then
    break
  fi
  if [[ "${count}" -eq "${seen}" ]]; then
    [[ -z "${total}" ]] || fail "Gitea listed ${count} of ${total} comments"
    break
  fi
  seen="${count}"
  page=$((page + 1))
done

comment_id="$(jq -r --arg user "${REVIEW_GITEA_USER}" --arg marker "${MARKER}" '
  [.[] | select(.user.login == $user and (.body | startswith($marker)))][0].id // empty
' "${comments}")"

{
  printf '%s\n' "${MARKER}"
  cat "${summary_file}"
  # The blank line ends the HTML block of the findings list.
  if [[ "${BUILD_URL:-}" =~ ^https?://[^[:space:]\<\>]+$ ]]; then
    printf '\n- Jenkins build: <%s>\n' "${BUILD_URL}"
  fi
} > "${work}/body.md"
jq -n --rawfile body "${work}/body.md" '{body: $body}' > "${work}/request.json"

if [[ -n "${comment_id}" ]]; then
  method=PATCH
  url="${GITEA_API}/issues/comments/${comment_id}"
else
  method=POST
  url="${GITEA_API}/issues/${CHANGE_ID}/comments"
fi
api "${work}/response.json" -X "${method}" -H 'Content-Type: application/json' --data-binary "@${work}/request.json" "${url}"
echo "Review comment (${method}): $(jq -r '.html_url // empty' "${work}/response.json")"
