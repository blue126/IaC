#!/bin/bash
# List every file touched on main since the last successful build.
#
# Usage: changed-files.sh <override-base> <previous-successful-commit>
# Either argument may be empty. Paths go to stdout, the chosen range to stderr.
#
# Every mainline commit counts, not the net diff: a change that failed halfway
# and was then reverted still has to reach its playbook or Terraform again.
# Any git error exits non-zero, because an empty list would read as "nothing to
# deploy" and a successful build moves the base forward.
set -euo pipefail

override="${1:-}"
previous="${2:-}"

usable() {
    [[ "$1" =~ ^[0-9a-f]{40}$ ]] && git merge-base --is-ancestor "$1" HEAD 2>/dev/null
}

if [[ -n "$override" ]]; then
    if ! usable "$override"; then
        echo "CHANGE_BASE must be a full commit SHA that is an ancestor of HEAD." >&2
        exit 1
    fi
    base="$override"
    echo "Comparing with CHANGE_BASE ${base}; earlier undeployed changes are skipped on purpose." >&2
elif usable "$previous"; then
    base="$previous"
    echo "Comparing with the last successful build: ${base}" >&2
else
    base="$(git rev-parse --verify --quiet 'HEAD~1^{commit}')" || {
        echo "No usable base commit: no successful build and no parent commit." >&2
        exit 1
    }
    echo "WARNING: last successful commit '${previous}' is unusable; comparing with the previous commit only." >&2
fi

git -c core.quotePath=false log -m --first-parent --no-renames --format= --name-only "${base}..HEAD" | LC_ALL=C sort -u
