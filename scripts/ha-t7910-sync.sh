#!/bin/bash
# Keep the Home Assistant T7910 engine and its packages in step with homeassistant/.
#   check            read-only: compare sha256 of each file on HA with the repository
#   deploy [--force] back up and write the files that differ, then run `ha core check`
#                    (refused while the repository files differ from HEAD)
# The engine runs as a fresh process on every tick, so it is live as soon as it
# is written; package files take effect only after a Home Assistant core restart,
# and `ha core check` validates only the YAML configuration.
# Per-file states:
#   in_sync  HA equals the working-tree file
#   behind   HA equals an earlier committed version of the file (safe to deploy)
#   drift    HA matches no committed version (hand-edited, or never deployed from here)
#   missing  the file does not exist on HA
# Exit codes: 0 all in_sync (check) or deploy succeeded, 1 not in sync or deploy
# refused/failed, 2 usage or SSH errors (including a partial deploy).
set -euo pipefail

readonly target='admin@192.168.1.114'
readonly -a ssh_options=(
  -F /dev/null
  -o BatchMode=yes
  -o IdentitiesOnly=yes
  -o StrictHostKeyChecking=yes
  -o UpdateHostKeys=no
  -o ConnectTimeout=10
)
readonly -a files=(
  scripts/t7910_engine.py
  packages/t7910-power.yaml
  packages/t7910-coordinator.yaml
)
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly repo_root
readonly repo_dir=homeassistant
readonly ha_dir=/config

usage() {
  echo "Usage: $0 check | deploy [--force]" >&2
  exit 2
}

sha256() {
  shasum -a 256 | awk '{print $1}'
}

ha() {
  ssh "${ssh_options[@]}" "${target}" "$@"
}

# Print "<sha256|missing> <path>" for every HA file in one SSH round trip.
remote_hashes() {
  local remote_paths=() file
  for file in "${files[@]}"; do
    remote_paths+=("${ha_dir}/${file}")
  done
  ha "sudo -n sh -c 'for f; do if [ -f \"\$f\" ]; then sha256sum \"\$f\"; else echo \"missing \$f\"; fi; done' sh ${remote_paths[*]}"
}

# Classify one file given the HA hash.
classify() {
  local file="$1" remote="$2" local_path commit
  local_path="${repo_dir}/${file}"
  if [[ "${remote}" == missing ]]; then
    echo missing
    return
  fi
  if [[ "$(sha256 <"${repo_root}/${local_path}")" == "${remote}" ]]; then
    echo in_sync
    return
  fi
  while IFS= read -r commit; do
    if [[ "$(git -C "${repo_root}" show "${commit}:${local_path}" | sha256)" == "${remote}" ]]; then
      echo behind
      return
    fi
  done < <(git -C "${repo_root}" log --format=%H -- "${local_path}")
  echo drift
}

declare -a states=()

collect_states() {
  local output file remote path
  if ! output="$(remote_hashes)"; then
    echo "error: cannot read files on ${target}" >&2
    exit 2
  fi
  states=()
  for file in "${files[@]}"; do
    remote=""
    while read -r hash path; do
      if [[ "${path}" == "${ha_dir}/${file}" ]]; then
        remote="${hash}"
      fi
    done <<<"${output}"
    if [[ -z "${remote}" ]]; then
      echo "error: no hash returned for ${ha_dir}/${file}" >&2
      exit 2
    fi
    states+=("$(classify "${file}" "${remote}")")
  done
}

cmd_check() {
  local i rc=0
  collect_states
  for i in "${!files[@]}"; do
    echo "${states[i]} ${files[i]}"
    if [[ "${states[i]}" != in_sync ]]; then
      rc=1
    fi
  done
  return "${rc}"
}

# Abort a deploy after a failed SSH backup or write, naming what is already on HA.
abort_partial() {
  local stamp="$1"
  shift
  echo "error: deploy interrupted; files already written: ${*:-none}" >&2
  echo "restore any written file from its ${ha_dir}/<file>.bak-${stamp} copy" >&2
  exit 2
}

cmd_deploy() {
  local force="$1" i file stamp written=() package_changed=false repo_paths=() dirty
  # Deploy only committed content, so a later check can match HA to a commit.
  for file in "${files[@]}"; do
    repo_paths+=("${repo_dir}/${file}")
  done
  if ! dirty="$(git -C "${repo_root}" status --porcelain -- "${repo_paths[@]}")"; then
    echo "error: cannot read git status in ${repo_root}" >&2
    exit 2
  fi
  if [[ -n "${dirty}" ]]; then
    echo "refusing: repository files differ from HEAD; commit them first:" >&2
    echo "${dirty}" >&2
    exit 1
  fi
  collect_states
  for i in "${!files[@]}"; do
    echo "${states[i]} ${files[i]}"
    if [[ "${states[i]}" == drift && "${force}" != true ]]; then
      echo "refusing: ${ha_dir}/${files[i]} differs from every committed version; inspect it, then rerun with --force" >&2
      exit 1
    fi
  done

  stamp="$(date +%Y%m%dT%H%M%S)"
  # Back up every target before the first write.
  for i in "${!files[@]}"; do
    if [[ "${states[i]}" == in_sync || "${states[i]}" == missing ]]; then
      continue
    fi
    file="${ha_dir}/${files[i]}"
    if ! ha "sudo -n cp -p '${file}' '${file}.bak-${stamp}'" </dev/null; then
      abort_partial "${stamp}"
    fi
    echo "backup ${file}.bak-${stamp}"
  done

  for i in "${!files[@]}"; do
    if [[ "${states[i]}" == in_sync ]]; then
      continue
    fi
    file="${ha_dir}/${files[i]}"
    # Write a sibling temp file (copied first to keep mode and owner) and
    # rename it, so an engine tick never reads a half-written file.
    if ! ha "sudo -n sh -c 'set -e; t=\"\$1.tmp-\$2\"; if [ -f \"\$1\" ]; then cp -p \"\$1\" \"\$t\"; fi; cat >\"\$t\"; mv -f \"\$t\" \"\$1\"' sh '${file}' '${stamp}'" \
      <"${repo_root}/${repo_dir}/${files[i]}"; then
      abort_partial "${stamp}" ${written[@]+"${written[@]}"}
    fi
    written+=("${files[i]}")
    if [[ "${files[i]}" == packages/* ]]; then
      package_changed=true
    fi
    echo "wrote ${file}"
  done

  if [[ "${#written[@]}" -eq 0 ]]; then
    echo "nothing to deploy"
    return 0
  fi

  collect_states
  for i in "${!files[@]}"; do
    if [[ "${states[i]}" != in_sync ]]; then
      echo "error: ${ha_dir}/${files[i]} is ${states[i]} after writing" >&2
      exit 1
    fi
  done

  if ! ha 'sudo -n -i ha core check' </dev/null; then
    echo "error: ha core check failed; the engine is already live as written, while package changes" >&2
    echo "await a core restart: do not restart core until fixed (packages: restore .bak-${stamp})" >&2
    exit 1
  fi
  echo "ha core check passed"
  if [[ "${package_changed}" == true ]]; then
    echo "package files changed: restart Home Assistant core to load them"
  fi
}

[[ "$#" -ge 1 ]] || usage
case "$1" in
  check)
    [[ "$#" -eq 1 ]] || usage
    cmd_check
    ;;
  deploy)
    if [[ "$#" -eq 1 ]]; then
      cmd_deploy false
    elif [[ "$#" -eq 2 && "$2" == --force ]]; then
      cmd_deploy true
    else
      usage
    fi
    ;;
  *) usage ;;
esac
