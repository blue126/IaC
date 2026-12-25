#!/bin/bash
# Managed by Ansible - do not edit manually
# ExecStopPost of gitea-github-mirror.service: push a Bark alert when the
# GitHub mirror keeps failing, and another one when it recovers.
#
# systemd sets SERVICE_RESULT and STATE_DIRECTORY; BARK_KEY comes from the
# unit's EnvironmentFile. A message that cannot be sent is retried by the next
# run, one minute later.

set -euo pipefail

# Shorter outages are normal network trouble; the next run catches up.
readonly ALERT_AFTER=600
readonly REPEAT_AFTER=14400

since_file="${STATE_DIRECTORY:?}/failing-since"
alerted_file="${STATE_DIRECTORY}/alerted-at"

# read_time FILE: the epoch seconds in FILE, or 0 if it is missing or damaged.
read_time() {
  local value=""
  [[ ! -f "$1" ]] || value="$(< "$1")"
  [[ "${value}" =~ ^[0-9]{1,12}$ ]] || value=0
  echo "$((10#${value}))"
}

# notify TITLE BODY: fixed text only, so the JSON needs no escaping. The key is
# sent on stdin, never in argv.
notify() {
  if [[ ! "${BARK_KEY:-}" =~ ^[A-Za-z0-9]+$ ]]; then
    echo "BARK_KEY is empty or malformed; no alert sent" >&2
    return 1
  fi
  printf '{"device_key":"%s","title":"%s","body":"%s","group":"homelab"}' "${BARK_KEY}" "$1" "$2" |
    curl -sS --fail --connect-timeout 5 --max-time 20 -o /dev/null \
      -H 'Content-Type: application/json' --data-binary @- https://api.day.app/push
}

now="$(date +%s)"
since="$(read_time "${since_file}")"
alerted="$(read_time "${alerted_file}")"

if [[ "${SERVICE_RESULT:?}" == "success" ]]; then
  if [[ "${alerted}" -gt 0 ]]; then
    notify "GitHub 镜像已恢复" "Gitea 的 main 又能推送到 GitHub 了。"
    echo "Recovery sent"
  fi
  rm -f "${since_file}" "${alerted_file}"
  exit 0
fi

if [[ "${since}" -eq 0 ]]; then
  echo "${now}" > "${since_file}"
  exit 0
fi
if [[ $((now - since)) -lt "${ALERT_AFTER}" || $((now - alerted)) -lt "${REPEAT_AFTER}" ]]; then
  exit 0
fi
notify "GitHub 镜像推送失败" "已持续 $(((now - since) / 60)) 分钟。在 CT119 上查看：journalctl -u gitea-github-mirror.service"
echo "${now}" > "${alerted_file}"
echo "Alert sent"
