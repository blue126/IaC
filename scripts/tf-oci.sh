#!/bin/bash
# Run Terraform for terraform/oci against its pg backend (architecture AD-4,
# AD-16). The Mac is the root's only writer: the writer role's password lives
# in the macOS login keychain (service "tfstate-pg", account "tf_oci_writer")
# and nowhere else. Before handing over to Terraform, checks
# ci/tfstate-writers.yml and, after init, the state's lineage and that the
# serial has not gone back below the last backup.
#
# Usage: scripts/tf-oci.sh <terraform args...>
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
root_dir="${repo_root}/terraform/oci"
table="${repo_root}/ci/tfstate-writers.yml"
cert="${repo_root}/ansible/roles/tfstate-pg/files/server.crt"

read_table() { # field; the table is flat YAML, read with the stdlib only
  python3 - "$table" "$1" <<'PY'
import re, sys
block = re.search(r"^  terraform/oci:\n((?:    .*\n)+)", open(sys.argv[1]).read(), re.M)
fields = dict(re.findall(r"^    (\w+): (.*)$", block.group(1), re.M)) if block else {}
print(fields.get(sys.argv[2], ""))
PY
}

[[ "$(read_table phase)" == "pg" ]] || { echo "Error: terraform/oci is not in its pg phase." >&2; exit 1; }
[[ "$(read_table writer)" == "mac" ]] || { echo "Error: the Mac is not the writer of terraform/oci." >&2; exit 1; }
[[ "$(uname -s)" == "Darwin" ]] || { echo "Error: run this on the Mac." >&2; exit 1; }
if [[ -e "${root_dir}/terraform.tfstate" ]]; then
  echo "Error: ${root_dir}/terraform.tfstate exists; the state is in pg." >&2
  exit 1
fi

database="$(read_table database)"
role="$(read_table writer_role)"
lineage="$(read_table lineage)"
password="$(security find-generic-password -s tfstate-pg -a "${role}" -w)"
encoded="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "${password}")"

export PG_CONN_STR="postgres://${role}:${encoded}@tfstate.willfan.me/${database}?sslmode=verify-full&sslrootcert=${cert}"
export PG_SKIP_SCHEMA_CREATION=true PG_SKIP_TABLE_CREATION=true PG_SKIP_INDEX_CREATION=true

cd "${root_dir}"
if [[ "${1:-}" != "init" ]]; then
  pulled="$(terraform state pull)"
  read -r got_lineage got_serial < <(python3 -c 'import json, sys; d = json.load(sys.stdin); print(d["lineage"], d["serial"])' <<<"${pulled}")
  [[ "${got_lineage}" == "${lineage}" ]] || { echo "Error: lineage ${got_lineage} does not match ${lineage}." >&2; exit 1; }
  last_backup=""
  if [[ -d backups ]]; then
    last_backup="$(find backups -name 'terraform.tfstate.serial-*' | sed -E 's/.*serial-([0-9]+).*/\1/' | sort -n | tail -1)"
  fi
  if [[ -n "${last_backup}" && "${got_serial}" -lt "${last_backup}" ]]; then
    echo "Error: serial ${got_serial} is below the last backup ${last_backup}." >&2
    exit 1
  fi
fi
exec terraform "$@"
