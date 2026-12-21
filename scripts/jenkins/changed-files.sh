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
    # No usable last success (first build, discarded history, rewritten main):
    # treat every tracked file as changed rather than guess a narrower range.
    # The approvals still show the full scope; CHANGE_BASE narrows it on purpose.
    echo "WARNING: last successful commit '${previous}' is unusable; treating every file at HEAD as changed." >&2
    git -c core.quotePath=false ls-tree -r --name-only HEAD | LC_ALL=C sort -u
    exit 0
fi

git -c core.quotePath=false log -m --first-parent --no-renames --format= --name-only "${base}..HEAD" | LC_ALL=C sort -u
