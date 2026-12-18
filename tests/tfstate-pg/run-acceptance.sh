#!/bin/bash
# Acceptance tests T1-T4 for the Terraform pg state backend (research report
# "self-hosted Terraform state backend", architecture AD-4/AD-16).
# Runs from the Mac against the tfstate_acceptance database only.
# Terraform versions and psql run from their official container images.
#
# Required environment:
#   TFSTATE_PG_WRITER_PASSWORD   password of tf_acceptance_writer
#   TFSTATE_PG_READER_PASSWORD   password of tf_reader
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
root_dir="${repo_root}/tests/tfstate-pg/root"
cert="${repo_root}/ansible/roles/tfstate-pg/files/server.crt"
host="tfstate.willfan.me"
db="tfstate_acceptance"
work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT

conn() { # role password
  echo "postgres://${1}:${2}@${host}/${db}?sslmode=verify-full&sslrootcert=/certs/server.crt"
}

# tf <version> <role> <password> <terraform args...>
tf() {
  local version="$1" role="$2" password="$3"
  shift 3
  docker run --rm -i \
    -v "${work}/root:/root-dir" -v "${cert}:/certs/server.crt:ro" -w /root-dir \
    -e PG_CONN_STR="$(conn "${role}" "${password}")" \
    -e PG_SKIP_SCHEMA_CREATION=true -e PG_SKIP_TABLE_CREATION=true \
    -e PG_SKIP_INDEX_CREATION=true -e TF_IN_AUTOMATION=1 \
    "hashicorp/terraform:${version}" "$@"
}

writer() { tf "$1" tf_acceptance_writer "${TFSTATE_PG_WRITER_PASSWORD}" "${@:2}"; }
reader() { tf "$1" tf_reader "${TFSTATE_PG_READER_PASSWORD}" "${@:2}"; }

sql() { # read-only query as tf_reader
  docker run --rm -v "${cert}:/certs/server.crt:ro" \
    postgres:18.7-alpine psql "$(conn tf_reader "${TFSTATE_PG_READER_PASSWORD}")" -tAc "$1"
}

pass() { echo "PASS $*"; }
fail() {
  echo "FAIL $*"
  for log in "${work}"/*.log; do [[ -f "${log}" ]] && { echo "--- ${log##*/}"; tail -20 "${log}"; }; done
  exit 1
}

mkdir -p "${work}/root"
cp "${root_dir}/main.tf" "${work}/root/"

writer 1.17.1 init -input=false >/dev/null
writer 1.17.1 apply -input=false -auto-approve -var revision=base >/dev/null

# T1: a held lock blocks a second writer; killing the holder releases it.
writer 1.17.1 apply -input=false -auto-approve -var revision=t1 -var hold_seconds=60 \
  >"${work}/t1-holder.log" 2>&1 &
holder=$!
sleep 15
if writer 1.17.1 plan -input=false -lock-timeout=0s >/dev/null 2>"${work}/t1-blocked.log"; then
  fail "T1 second writer ran while the lock was held"
fi
grep -q "Error acquiring the state lock" "${work}/t1-blocked.log" || fail "T1 unexpected error"
kill -9 "${holder}" 2>/dev/null || true
docker ps -q --filter ancestor=hashicorp/terraform:1.17.1 | xargs -r docker kill >/dev/null
wait "${holder}" 2>/dev/null || true
writer 1.17.1 plan -input=false -lock-timeout=30s >/dev/null || fail "T1 lock not released after kill"
pass "T1 lock held and released on crash"

# T2: tf_reader can init, plan without lock and pull, but cannot apply.
rm -rf "${work}/root/.terraform"
reader 1.17.1 init -input=false >/dev/null || fail "T2 reader init"
reader 1.17.1 plan -input=false -lock=false >/dev/null || fail "T2 reader plan"
reader 1.17.1 state pull >/dev/null || fail "T2 reader state pull"
if reader 1.17.1 apply -input=false -auto-approve -lock=false -var revision=t2 >/dev/null 2>&1; then
  fail "T2 reader could apply"
fi
pass "T2 reader read-only"

# T3: three applies leave three consecutive serials in history; any row restores.
rm -rf "${work}/root/.terraform"
writer 1.17.1 init -input=false >/dev/null
before="$(sql "SELECT max(serial) FROM terraform_remote_state.states_history")"
for r in a b c; do
  writer 1.17.1 apply -input=false -auto-approve -var "revision=t3-${r}" >/dev/null
done
serials="$(sql "SELECT string_agg(serial::text, ',' ORDER BY serial) FROM terraform_remote_state.states_history WHERE serial > ${before}")"
IFS=',' read -r s1 s2 s3 extra <<<"${serials}"
[[ -z "${extra:-}" && $((s2 - s1)) -eq 1 && $((s3 - s2)) -eq 1 ]] || fail "T3 history serials: ${serials}"
sql "SELECT data FROM terraform_remote_state.states_history WHERE serial = ${s1} ORDER BY history_id DESC LIMIT 1" \
  >"${work}/root/restore.tfstate"
writer 1.17.1 state push -force restore.tfstate >/dev/null || fail "T3 state push"
writer 1.17.1 plan -input=false -var revision=t3-a -detailed-exitcode >/dev/null || fail "T3 restored state differs"
pass "T3 per-serial history and restore"

# T4: 1.17.1-written state is readable by 1.14.4; 1.16.0 can migrate state.
rm -rf "${work}/root/.terraform"
writer 1.14.4 init -input=false >/dev/null || fail "T4 1.14.4 init"
writer 1.14.4 plan -input=false -var revision=t3-a >/dev/null || fail "T4 1.14.4 plan"
writer 1.14.4 state pull >/dev/null || fail "T4 1.14.4 state pull"
mkdir -p "${work}/local"
writer 1.17.1 state pull >"${work}/local/terraform.tfstate"
sed 's/backend "pg" {}/backend "local" {}/' "${root_dir}/main.tf" >"${work}/local/main.tf"
docker run --rm -v "${work}/local:/root-dir" -w /root-dir hashicorp/terraform:1.16.0 \
  init -input=false >/dev/null
cp "${root_dir}/main.tf" "${work}/local/main.tf"
docker run --rm -i -v "${work}/local:/root-dir" -v "${cert}:/certs/server.crt:ro" \
  -w /root-dir -e PG_CONN_STR="$(conn tf_acceptance_writer "${TFSTATE_PG_WRITER_PASSWORD}")" \
  -e PG_SKIP_SCHEMA_CREATION=true -e PG_SKIP_TABLE_CREATION=true -e PG_SKIP_INDEX_CREATION=true \
  hashicorp/terraform:1.16.0 init -input=false -migrate-state -force-copy >/dev/null || fail "T4 1.16.0 migrate"
pass "T4 cross-version read and 1.16.0 migrate"
