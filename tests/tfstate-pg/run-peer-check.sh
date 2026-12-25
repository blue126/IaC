#!/bin/bash
# Mac Docker check of scripts/jenkins/peer-terraform.py, the helper that
# Jenkinsfile-peer runs. Not part of CI: the PR agent has no Docker.
#
# A temporary Postgres 18.7 uses the tfstate-pg role's own SQL and pg_hba
# templates and a throwaway certificate. Terraform 1.16.0 for Linux and the
# helper run in a second container. Both sit on an internal Docker network, so
# neither the gateway, CT110 nor Proxmox can be reached. Every password is
# generated here and dies with the containers.
#
# Needs Docker, openssl and ./scripts/setup-dev-env.sh (jinja2, ansible).
# Usage: tests/tfstate-pg/run-peer-check.sh
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
fixture="${repo_root}/tests/tfstate-pg/peer-root"
venv="${repo_root}/.venv/bin"
terraform_image="hashicorp/terraform:1.16.0"
postgres_image="postgres:18.7-alpine"
runner_image="python:3.11-slim-bookworm" # the Python of CT110 (Debian 12)

[[ -x "${venv}/ansible-inventory" ]] || { echo "Run ./scripts/setup-dev-env.sh first." >&2; exit 1; }

id="peer-check-$$"
pg="${id}-pg"
runner="${id}-runner"
work="$(mktemp -d)"
logs="${work}/logs"
mkdir -p "${logs}"
cleanup() {
  docker rm -fv "${pg}" "${runner}" "${id}-tf" >/dev/null 2>&1 || true
  docker network rm "${id}" >/dev/null 2>&1 || true
  rm -rf "${work}"
}
trap cleanup EXIT

home=/var/lib/jenkins-agent/iac-deploy
workspace="${home}/workspace"
root="${workspace}/terraform/proxmox"
writer_password="$(openssl rand -hex 24)"
reader_password="$(openssl rand -hex 24)"
marker_value="$(openssl rand -hex 24)"
passed=0
step=0

pass() { echo "PASS $*"; passed=$((passed + 1)); }
fail() {
  echo "FAIL $*" >&2
  echo "--- stdout" >&2; cat "${logs}/${step}.out" >&2 || true
  echo "--- stderr" >&2; tail -40 "${logs}/${step}.err" >&2 || true
  exit 1
}

# in_runner <docker exec options...> -- <command...>: run as the agent user.
in_runner() {
  local options=()
  while [[ "$1" != "--" ]]; do options+=("$1"); shift; done
  shift
  docker exec -u 1000:1000 -w "${workspace}" -e HOME="${home}" -e TF_IN_AUTOMATION=1 -e CHECKPOINT_DISABLE=1 \
    -e TF_CLI_CONFIG_FILE=/opt/terraform.rc -e BUILD_NUMBER="${step}" -e RUN_ROOT="${home}/tmp/run" \
    ${options[@]+"${options[@]}"} "${runner}" "$@"
}

# helper <writer|reader|none> <subcommand...>: sets rc; output goes to the logs.
helper() {
  local options=()
  step=$((step + 1))
  case "$1" in
    writer) export PGPASSWORD="${writer_password}"; options=(-e PGPASSWORD) ;;
    reader) export PGPASSWORD="${reader_password}"; options=(-e PGPASSWORD) ;;
    wrong) export PGPASSWORD="not-the-value"; options=(-e PGPASSWORD) ;;
  esac
  shift
  rc=0
  in_runner -e TF_VARS="${home}/tmp/case.tfvars.json" ${options[@]+"${options[@]}"} \
    -- python3 scripts/jenkins/peer-terraform.py "$@" >"${logs}/${step}.out" 2>"${logs}/${step}.err" || rc=$?
}
value() { sed -n "s/^$1=//p" "${logs}/${step}.out"; }
ok() { helper "$@"; [[ "${rc}" -eq 0 ]] || fail "$* exited ${rc}"; }
# refused <case> <expected text> <helper arguments...>
refused() {
  local name="$1" text="$2"
  shift 2
  helper "$@"
  [[ "${rc}" -ne 0 ]] || fail "${name}: accepted"
  [[ ! -s "${logs}/${step}.out" ]] || fail "${name}: printed a result"
  # Terraform wraps its messages, so compare without line breaks and frames.
  tr -d '\n│' <"${logs}/${step}.err" | tr -s ' ' | grep -qF -- "${text}" || fail "${name}: message lacks '${text}'"
  pass "${name}"
}

# terraform <arguments...>: direct call as the writer, outside the helper.
direct() {
  step=$((step + 1))
  PGPASSWORD="${writer_password}" in_runner -w "${root}" -e PGPASSWORD -e PGUSER=tf_proxmox_writer \
    -e PG_CONN_STR="postgres://tfstate.willfan.me/tfstate_proxmox?sslmode=verify-full&sslrootcert=${workspace}/ansible/roles/tfstate-pg/files/server.crt" \
    -e PG_SKIP_SCHEMA_CREATION=true -e PG_SKIP_TABLE_CREATION=true -e PG_SKIP_INDEX_CREATION=true \
    -- terraform "$@" >"${logs}/${step}.out" 2>"${logs}/${step}.err" || fail "terraform $1"
}
sql() { docker exec "${pg}" psql -U postgres -d tfstate_proxmox -tAc "$1"; }
serial() { sql "SELECT (data::jsonb->>'serial')::int FROM terraform_remote_state.states WHERE name = 'default'"; }

# vars <json object>: the Proxmox credential file of this build.
vars() {
  printf '%s' "$1" | MARKER_VALUE="${marker_value}" python3 -c \
    'import json, os, sys; print(json.dumps({**json.load(sys.stdin), "marker_value": os.environ["MARKER_VALUE"]}))' |
    in_runner -i -- sh -c 'umask 077; cat > "$HOME/tmp/case.tfvars.json"'
}
# build <vars json>: a fresh checkout and run directory, as each build has.
build() {
  in_runner -w / -- sh -c 'rm -rf "$HOME/workspace" "$HOME/tmp" && cp -R /src "$HOME/workspace" && mkdir -p "$RUN_ROOT"'
  vars "$1"
}
# case_file: Terraform code of one case, from stdin.
case_file() { in_runner -i -- sh -c 'cat > terraform/proxmox/case.tf'; }
edit() { in_runner -- sed -i "$@"; }

echo "Preparing containers in ${work}"
for name in server other; do
  subject="$([[ "${name}" == server ]] && echo tfstate.willfan.me || echo other.example)"
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=${subject}" -addext "subjectAltName=DNS:${subject}" \
    -keyout "${work}/${name}.key" -out "${work}/${name}.crt" 2>/dev/null
done

# The checkout under test: the real helper and the fixture root.
src="${work}/src"
mkdir -p "${src}/ci" "${src}/scripts/jenkins" "${src}/terraform" "${src}/ansible/roles/tfstate-pg/files"
cp "${repo_root}/scripts/jenkins/peer-terraform.py" "${src}/scripts/jenkins/"
mkdir "${src}/terraform/proxmox"
cp "${fixture}/main.tf" "${repo_root}/terraform/proxmox/.terraform.lock.hcl" "${src}/terraform/proxmox/"
cp "${fixture}/ci-guests.tf" "${src}/"
cp "${fixture}/writers.yml" "${src}/ci/tfstate-writers.yml"
cp "${work}/server.crt" "${src}/ansible/roles/tfstate-pg/files/server.crt"

# Terraform binary and a provider mirror: only this step reaches the internet.
# The committed lock file has no hash for Linux on ARM, so `providers lock` adds
# this machine's platform to the copy under test.
docker create --name "${id}-tf" -w /root-dir --entrypoint sh "${terraform_image}" \
  -c 'terraform providers mirror /mirror && terraform providers lock -fs-mirror=/mirror' >/dev/null
docker cp -q "${id}-tf:/bin/terraform" "${work}/terraform"
docker cp -q "${src}/terraform/proxmox/." "${id}-tf:/root-dir"
mkdir "${work}/mirror"
docker cp -q "${work}/mirror" "${id}-tf:/mirror"
docker start -a "${id}-tf" >/dev/null
docker cp -q "${id}-tf:/mirror/." "${work}/mirror"
docker cp -q "${id}-tf:/root-dir/.terraform.lock.hcl" "${src}/terraform/proxmox/.terraform.lock.hcl"
cat >"${work}/terraform.rc" <<'RC'
provider_installation {
  filesystem_mirror {
    path = "/opt/mirror"
  }
}
RC
# Stub of the Proxmox endpoints that an ACL import and the reads of the
# protected guests in ci-guests.tf use. It answers GET only.
cat >"${work}/proxmox-stub.py" <<'STUB'
import http.server, json, ssl

class Stub(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        answers = {
            "/access/acl": [{"path": "/vms/107", "roleid": "PVEAuditor", "type": "user", "ugid": "ha@pve", "propagate": 1}],
            "/lxc/107/config": {"digest": "0", "arch": "amd64", "cores": 1, "memory": 512, "swap": 0, "hostname": "ci",
                                "ostype": "debian", "onboot": 1},
            "/qemu/110/config": {"digest": "0", "onboot": 1, "scsihw": "virtio-scsi-pci"},
            "/status/current": {"status": "running", "name": "ci"},
            "/cluster/resources": [],
            "/pools": [],
        }
        path = self.path.split("?")[0]
        body = json.dumps({"data": next((data for end, data in answers.items() if path.endswith(end)), {})}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

server = http.server.HTTPServer(("127.0.0.1", 8006), Stub)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("/opt/stub.crt", "/opt/stub.key")
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
STUB

docker network create --internal "${id}" >/dev/null
docker run -d --init --name "${runner}" --network "${id}" "${runner_image}" sleep infinity >/dev/null
docker cp -q "${work}/terraform" "${runner}:/usr/local/bin/terraform"
docker cp -q "${work}/mirror" "${runner}:/opt/mirror"
docker cp -q "${work}/terraform.rc" "${runner}:/opt/terraform.rc"
docker cp -q "${work}/proxmox-stub.py" "${runner}:/opt/proxmox-stub.py"
docker cp -q "${work}/other.crt" "${runner}:/opt/stub.crt"
docker cp -q "${work}/other.key" "${runner}:/opt/stub.key"
docker cp -q "${src}" "${runner}:/src"
docker exec "${runner}" sh -c "mkdir -p ${home} && chown -R 1000:1000 ${home} && chmod -R a+rX /src /opt && chmod a+rx /usr/local/bin/terraform"
docker exec -d "${runner}" python3 /opt/proxmox-stub.py
runner_ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "${runner}")"

# Render the role's own templates for one database and one allowed client.
WRITER_PASSWORD="${writer_password}" READER_PASSWORD="${reader_password}" \
  "${venv}/python" - "${repo_root}/ansible/roles/tfstate-pg/templates" "${work}" "${runner_ip}" <<'PY'
import os, pathlib, sys
import jinja2
templates, target, address = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
database = {"name": "tfstate_proxmox", "writer_role": "tf_proxmox_writer",
            "writer_password": os.environ["WRITER_PASSWORD"], "writer_hosts": [address]}
# trim_blocks matches Ansible's template module.
environment = jinja2.Environment(loader=jinja2.FileSystemLoader(templates), trim_blocks=True,
                                 undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
for name in ["roles.sql", "schema.sql", "pg_hba.conf"]:
    (target / name).write_text(environment.get_template(name + ".j2").render(
        tfstate_pg_databases=[database], tfstate_pg_reader_password=os.environ["READER_PASSWORD"],
        tfstate_pg_reader_hosts=[address], item=database))
PY
docker create --name "${pg}" --network "${id}" --network-alias tfstate.willfan.me \
  -e POSTGRES_PASSWORD="$(openssl rand -hex 24)" --entrypoint sh "${postgres_image}" -c '
    mkdir -p /etc/tfstate-pg/tls
    cp /setup/server.crt /setup/server.key /etc/tfstate-pg/tls/
    cp /setup/pg_hba.conf /etc/tfstate-pg/
    chown -R postgres /etc/tfstate-pg && chmod 600 /etc/tfstate-pg/tls/server.key
    exec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/etc/tfstate-pg/tls/server.crt \
      -c ssl_key_file=/etc/tfstate-pg/tls/server.key -c ssl_min_protocol_version=TLSv1.3 \
      -c hba_file=/etc/tfstate-pg/pg_hba.conf -c password_encryption=scram-sha-256' >/dev/null
mkdir "${work}/setup"
cp "${work}"/{server.crt,server.key,other.crt,other.key,roles.sql,schema.sql,pg_hba.conf} "${work}/setup/"
docker cp -q "${work}/setup" "${pg}:/setup"
docker start "${pg}" >/dev/null

# The image first runs a temporary server without TCP; wait for the final one.
wait_pg() {
  local attempt
  for attempt in $(seq 60); do
    docker exec "${pg}" pg_isready -q -h 127.0.0.1 && return
    sleep 1
  done
  docker logs "${pg}" >&2
  echo "Postgres did not start" >&2
  exit 1
}
wait_pg
docker exec "${pg}" psql -q -U postgres -f /setup/roles.sql >/dev/null
docker exec "${pg}" psql -q -U postgres -d tfstate_proxmox -f /setup/schema.sql >/dev/null

echo "== Requirement 1: registry and backend, no credential bound"
build '{}'
ok none registry
pass "matching registry accepted"
while IFS='|' read -r field wrong; do
  build '{}'
  edit "s/^    ${field}: .*/    ${field}: ${wrong}/" ci/tfstate-writers.yml
  refused "registry ${field} wrong" "${field}:" none registry
  edit "/^    ${field}: /d" ci/tfstate-writers.yml
  refused "registry ${field} missing" "${field}:" none registry
done <<'FIELDS'
phase|local
writer|jenkins-controller
database|tfstate_oci
writer_role|tf_oci_writer
lineage|unknown
FIELDS
build '{}'
edit 's/backend "pg" {}/backend "local" {}/' terraform/proxmox/main.tf
refused "backend local" "declared 'local'" none registry
build '{}'
in_runner -- touch terraform/proxmox/terraform.tfstate
refused "local state file" "terraform/proxmox/terraform.tfstate exists" none registry
build '{}'
in_runner -- rm ci/tfstate-writers.yml
refused "registry unreadable" "unreadable" none registry
docker cp -q "${repo_root}/ci/tfstate-writers.yml" "${runner}:/tmp/repository-writers.yml"
docker cp -q "${repo_root}/terraform/proxmox/versions.tf" "${runner}:/tmp/repository-versions.tf"
build '{}'
in_runner -- sh -c 'cat /tmp/repository-writers.yml > ci/tfstate-writers.yml; cat /tmp/repository-versions.tf > terraform/proxmox/main.tf'
refused "repository as it is today" "phase: 'local'" none registry

echo "== Requirement 2: state identity"
build '{}'
refused "empty pg state" "is empty" writer state-check
refused "wrong password" "init failed" wrong state-check
# Seed the state directly, then record its lineage as the handoff will.
build '{}'
direct init -input=false -lockfile=readonly
direct apply -input=false -auto-approve "-var-file=${home}/tmp/case.tfvars.json"
lineage="$(sql "SELECT data::jsonb->>'lineage' FROM terraform_remote_state.states WHERE name = 'default'")"
build '{}'
refused "wrong lineage" "${lineage}" writer state-check
docker exec "${runner}" sed -i "s/^    lineage: .*/    lineage: ${lineage}/" /src/ci/tfstate-writers.yml
build '{}'
ok writer state-check
pass "state identity accepted"
docker cp -q "${work}/other.crt" "${runner}:/tmp/other.crt"
docker exec "${runner}" chmod a+r /tmp/other.crt
build '{}'
in_runner -- sh -c 'cat /tmp/other.crt > ansible/roles/tfstate-pg/files/server.crt'
refused "untrusted server certificate" "certificate" writer state-check
swap_certificate() { # server|other
  docker exec "${pg}" sh -c "cat /setup/$1.crt > /etc/tfstate-pg/tls/server.crt; cat /setup/$1.key > /etc/tfstate-pg/tls/server.key"
  sql "SELECT pg_reload_conf()" >/dev/null
  sleep 1
}
swap_certificate other
refused "certificate for another host name" "other.example" writer state-check
swap_certificate server

echo "== No change, inventory"
build '{}'
ok writer state-check
ok writer plan
[[ "$(value changes)" == no && "$(value serial)" == "$(serial)" ]] || fail "no change: unexpected result"
pass "plan without changes"
ok reader inventory
[[ "$(value hosts)" == 3 && "$(value serial)" == "$(serial)" ]] || fail "inventory: unexpected result"
[[ "$(in_runner -- sh -c 'stat -c %a "$RUN_ROOT/inventory/terraform.tfstate"')" == 600 ]] || fail "snapshot is not private"
pass "inventory snapshot as tf_reader"
# The real inventory plugin, with Terraform 1.16.0 in the runner and no pg credential.
step=$((step + 1))
mkdir "${work}/bin" "${work}/project"
cat >"${work}/bin/terraform" <<SHIM
#!/bin/bash
exec docker exec -u 1000:1000 -w "${root}" -e HOME="${home}" -e TF_CLI_CONFIG_FILE=/opt/terraform.rc "${runner}" terraform "\$@"
SHIM
chmod +x "${work}/bin/terraform"
in_runner -- sh -c 'cat "$RUN_ROOT/inventory/terraform.yml"' | sed "s|^project_path: .*|project_path: ${work}/project|" >"${work}/terraform.yml"
: >"${work}/ansible.cfg" # not the repository's, which needs the vault password
PATH="${work}/bin:${venv}:${PATH}" ANSIBLE_CONFIG="${work}/ansible.cfg" ANSIBLE_COLLECTIONS_PATH="${repo_root}/ansible/collections" \
  "${venv}/ansible-inventory" -i "${work}/terraform.yml" --graph peer_check >"${logs}/${step}.out" 2>"${logs}/${step}.err" || fail "ansible-inventory"
for host in n8n caddy jenkins; do
  grep -q -- "--${host}$" "${logs}/${step}.out" || fail "ansible-inventory lacks ${host}"
done
pass "inventory plugin reads the snapshot without a pg credential"
before="$(serial)"
build '{}'
ok writer state-check
sql "UPDATE terraform_remote_state.states SET name = 'aside' WHERE name = 'default'" >/dev/null
refused "inventory from an empty state" "is empty" reader inventory
sql "UPDATE terraform_remote_state.states SET name = 'default' WHERE name = 'aside'" >/dev/null

echo "== Requirement 5: CI hosts"
# plan_refused <case> <expected text>: plans the current workspace.
plan_refused() {
  ok writer state-check
  refused "$1" "$2" writer plan
}
guest() { # resource type, body
  printf 'resource "%s" "case" {\n  %s\n}\n' "$1" "$2" | case_file
}
for vmid in 107 110; do
  build '{}'
  guest proxmox_virtual_environment_vm "node_name = \"pve0\"
  vm_id = ${vmid}"
  plan_refused "create VM ${vmid}" "proxmox_virtual_environment_vm.case: touches"
  build '{}'
  guest proxmox_virtual_environment_container "node_name = \"pve0\"
  vm_id = ${vmid}"
  plan_refused "create container ${vmid}" "proxmox_virtual_environment_container.case: touches"
  build '{}'
  guest proxmox_virtual_environment_acl "path = \"/vms/${vmid}\"
  role_id = \"PVEAuditor\"
  user_id = \"ha@pve\""
  plan_refused "ACL on ${vmid}" "proxmox_virtual_environment_acl.case: touches"
done
build '{}'
case_file <<'TF'
import {
  to = proxmox_virtual_environment_acl.case
  id = "/vms/107?ha@pve?PVEAuditor"
}
resource "proxmox_virtual_environment_acl" "case" {
  path    = "/vms/107"
  role_id = "PVEAuditor"
  user_id = "ha@pve"
}
TF
plan_refused "import an ACL on 107" "proxmox_virtual_environment_acl.case: touches"
build '{}'
guest proxmox_virtual_environment_vm 'node_name = "pve0"'
plan_refused "VM without a VMID" "proxmox_virtual_environment_vm.case: cannot be judged"
build '{}'
case_file <<'TF'
resource "terraform_data" "vmid" {
  input = 105
}
resource "proxmox_virtual_environment_vm" "case" {
  node_name = "pve0"
  vm_id     = terraform_data.vmid.output
}
TF
plan_refused "VMID known only after apply" "proxmox_virtual_environment_vm.case: cannot be judged"
build '{}'
guest proxmox_virtual_environment_pool 'pool_id = "case"'
plan_refused "unknown resource type" "proxmox_virtual_environment_pool.case: resource type is not known"
build '{"hosts": {"n8n": "192.0.2.6", "caddy": "192.0.2.7", "other": "192.168.1.110"}}'
plan_refused "new host with the address of CT110" 'ansible_host.host["other"]: touches'
build '{"hosts": {"n8n": "192.0.2.6", "caddy": "192.0.2.7", "jenkins-agent": "192.0.2.8"}}'
plan_refused "new host with the name of CT110" 'ansible_host.host["jenkins-agent"]: touches'
build '{}'
edit 's/192\.168\.1\.107/192.0.2.9/' terraform/proxmox/main.tf
plan_refused "update the inventory host of CT107" "ansible_host.ci: touches"
build '{}'
edit '/^resource "ansible_host" "ci"/,/^}/d' terraform/proxmox/main.tf
plan_refused "delete the inventory host of CT107" "ansible_host.ci: touches"
case_file <<'TF'
removed {
  from = ansible_host.ci
  lifecycle {
    destroy = false
  }
}
TF
plan_refused "forget the inventory host of CT107" "ansible_host.ci: touches"
build '{}'
edit 's/^resource "ansible_host" "ci"/resource "ansible_host" "renamed"/' terraform/proxmox/main.tf
case_file <<'TF'
moved {
  from = ansible_host.ci
  to   = ansible_host.renamed
}
TF
plan_refused "rename the inventory host of CT107" "ansible_host.renamed (moved from ansible_host.ci): touches"
build '{"revision": "unparsable"}'
ok writer state-check
in_runner -- sh -c 'mkdir "$HOME/tmp/bin" && printf "#!/bin/sh\n[ \"\$1\" = show ] && { echo \"{ broken\"; exit 0; }\nexec /usr/local/bin/terraform \"\$@\"\n" > "$HOME/tmp/bin/terraform" && chmod +x "$HOME/tmp/bin/terraform"'
step=$((step + 1))
rc=0
PGPASSWORD="${writer_password}" in_runner -e PGPASSWORD -e TF_VARS="${home}/tmp/case.tfvars.json" -- \
  sh -c 'PATH="$HOME/tmp/bin:$PATH" exec python3 scripts/jenkins/peer-terraform.py plan' >"${logs}/${step}.out" 2>"${logs}/${step}.err" || rc=$?
[[ "${rc}" -ne 0 && ! -s "${logs}/${step}.out" ]] && grep -q "not a valid JSON" "${logs}/${step}.err" || fail "unparsable plan accepted"
pass "unparsable plan JSON"
build '{}'
guest proxmox_virtual_environment_vm 'node_name = "pve0"
  vm_id = 105'
ok writer state-check
ok writer plan
[[ "$(value changes)" == yes && "$(value add)" == 1 ]] || fail "VM 105: unexpected result"
pass "another guest is allowed"
[[ "$(serial)" == "${before}" ]] || fail "a plan changed the state"

echo "== Requirement 5: CI guests that already exist"
# Push the guests of ci-guests.tf into the state; the provider reads the rest from the stub.
build '{}'
direct init -input=false -lockfile=readonly
direct state pull
mv "${logs}/${step}.out" "${work}/pulled.tfstate" # the script's own copy, not a pipeline log
in_runner -i -- python3 -c '
import json, sys
state = json.load(sys.stdin)
state["serial"] += 1
for kind, attributes in {
    "container": {"id": "107", "node_name": "pve0", "vm_id": 107},
    "vm": {"id": "110", "node_name": "pve0", "vm_id": 110},
    "acl": {"id": "/vms/107?ha@pve?PVEAuditor", "path": "/vms/107", "role_id": "PVEAuditor", "user_id": "ha@pve", "propagate": True},
}.items():
    state["resources"].append({
        "mode": "managed", "type": "proxmox_virtual_environment_" + kind, "name": "ci",
        "provider": "provider[\"registry.terraform.io/bpg/proxmox\"]",
        "instances": [{"schema_version": 0, "attributes": attributes, "sensitive_attributes": []}]})
print(json.dumps(state))' <"${work}/pulled.tfstate" >"${work}/guests.tfstate"
in_runner -i -- sh -c 'umask 077; cat > "$HOME/tmp/guests.tfstate"' <"${work}/guests.tfstate"
direct state push "${home}/tmp/guests.tfstate"
guests_build() { # vars json
  build "$1"
  in_runner -- cp ci-guests.tf terraform/proxmox/
}
# guest_refused <case> <text of Terraform's own plan> <refused address>: the
# plan text proves that the case is the action it claims to be.
guest_refused() {
  plan_refused "$1" "$3: touches"
  sed 's/\x1b\[[0-9;]*m//g' "${logs}/${step}.err" | grep -qF -- "$2" || fail "$1: Terraform did not plan '$2'"
}
guests_build '{}'
ok writer state-check
ok writer plan
[[ "$(value changes)" == no ]] || fail "untouched CI guests: unexpected changes"
pass "untouched CI guests are allowed"
for guest in container:107:start_on_boot vm:110:on_boot; do
  IFS=: read -r kind vmid boot <<<"${guest}"
  type="proxmox_virtual_environment_${kind}"
  guests_build '{}'
  edit "s/${boot} .*= true/${boot} = false/" terraform/proxmox/ci-guests.tf
  guest_refused "update ${kind} ${vmid}" "${type}.ci will be updated in-place" "${type}.ci"
  # A new revision replaces terraform_data.first, and with it the guest.
  guests_build '{"revision": "replace"}'
  edit "/\"${type}\"/,/^}/s/ignore_changes = /replace_triggered_by = [terraform_data.first]\n    ignore_changes = /" terraform/proxmox/ci-guests.tf
  guest_refused "replace ${kind} ${vmid}" "${type}.ci will be replaced due to changes in replace_triggered_by" "${type}.ci"
  guests_build '{}'
  edit "/\"${type}\"/,/^}/d" terraform/proxmox/ci-guests.tf
  guest_refused "delete ${kind} ${vmid}" "${type}.ci will be destroyed" "${type}.ci"
  guests_build '{}'
  edit "s/\"${type}\" \"ci\"/\"${type}\" \"renamed\"/" terraform/proxmox/ci-guests.tf
  printf 'moved {\n  from = %s.ci\n  to   = %s.renamed\n}\n' "${type}" "${type}" | case_file
  guest_refused "move ${kind} ${vmid}" "${type}.ci has moved to ${type}.renamed" "${type}.renamed (moved from ${type}.ci)"
  guests_build '{}'
  edit "s/= ${vmid}\$/= 105/" terraform/proxmox/ci-guests.tf
  guest_refused "change VMID ${vmid} of a ${kind}" "${vmid} -> 105" "${type}.ci"
done
guests_build '{}'
edit 's/PVEAuditor/PVEAdmin/' terraform/proxmox/ci-guests.tf
guest_refused "replace the ACL on 107" "proxmox_virtual_environment_acl.ci must be replaced" "proxmox_virtual_environment_acl.ci"
build '{}'
direct init -input=false -lockfile=readonly
direct state rm proxmox_virtual_environment_container.ci proxmox_virtual_environment_vm.ci proxmox_virtual_environment_acl.ci
before="$(serial)"

echo "== Plan, apply and stale plans"
prepare() { # vars json: a build up to the approval; sets digest
  build "$1"
  ok none registry
  ok writer state-check
  ok writer plan
  [[ "$(value changes)" == yes ]] || fail "plan has no changes"
  digest="$(value plan_sha256)"
}
prepare '{"revision": "a"}'
ok writer apply "${digest}"
[[ "$(serial)" -gt "${before}" ]] || fail "apply did not write the state"
ok reader inventory
[[ "$(value serial)" == "$(serial)" ]] || fail "inventory is older than the apply"
pass "plan, apply and inventory refresh"
prepare '{"revision": "b"}'
in_runner -- sh -c 'printf x >> terraform/proxmox/tfplan'
refused "plan file changed after approval" "was approved" writer apply "${digest}"
prepare '{"revision": "b"}'
direct apply -input=false -auto-approve "-var-file=${home}/tmp/case.tfvars.json"
refused "stale plan" "Saved plan is stale" writer apply "${digest}"

echo "== Interrupted applies"
prepare '{"revision": "c", "fail": true}'
before="$(serial)"
refused "failed apply" "exit code 1" writer apply "${digest}"
[[ "$(serial)" -gt "${before}" ]] || fail "the partial result is not in pg"
ok none rescue
[[ "$(value errored)" == none ]] || fail "unexpected errored.tfstate"
prepare '{"revision": "c"}'
[[ "$(value add)" == 1 ]] || fail "the next build did not continue from the partial result"
ok writer apply "${digest}"
helper writer plan
[[ "$(value changes)" == no ]] || fail "changes remain after continuing"
pass "next build continues from the partial result"

# start_apply: apply in the background and wait until "second" holds it.
start_apply() {
  step=$((step + 1))
  apply_step="${step}"
  PGPASSWORD="${writer_password}" in_runner -e PGPASSWORD -- python3 scripts/jenkins/peer-terraform.py apply "${digest}" \
    >"${logs}/${step}.out" 2>"${logs}/${step}.err" &
  apply_pid=$!
  local attempt
  for attempt in $(seq 60); do
    grep -q 'terraform_data.second.*Provisioning' "${logs}/${apply_step}.err" && break
    sleep 0.5
  done
  grep -q 'terraform_data.second.*Provisioning' "${logs}/${apply_step}.err" || fail "apply did not start"
  # What any user of the machine can see while the apply runs.
  docker exec "${runner}" sh -c 'for f in /proc/[0-9]*/cmdline; do tr "\0" " " < "$f" 2>/dev/null; echo; done' >>"${logs}/arguments.txt"
}
# signal <signal> <pattern>: to the matching processes of the agent user.
signal() {
  in_runner -i -- python3 - "$1" "$2" <<'PY'
import os, pathlib, signal, sys
hits = 0
for entry in pathlib.Path("/proc").iterdir():
    if entry.name.isdigit() and int(entry.name) != os.getpid() and entry.stat().st_uid == os.getuid():
        arguments = (entry / "cmdline").read_bytes().split(b"\0")
        if any(argument.decode(errors="replace").endswith(sys.argv[2]) for argument in arguments[:2]):
            os.kill(int(entry.name), getattr(signal, "SIG" + sys.argv[1]))
            hits += 1
sys.exit(0 if hits else f"no process matches {sys.argv[2]}")
PY
}
prepare '{"revision": "d", "hold_seconds": 20}'
start_apply
# Hold Terraform where it is, as if it were still finishing, and abort the helper.
signal STOP terraform
signal TERM peer-terraform.py
wait "${apply_pid}" && fail "aborted apply passed"
refused "abort while Terraform still runs" "still running" none rescue
in_runner -- test -f terraform/proxmox/tfplan || fail "the refused rescue removed files"
signal TERM terraform
signal CONT terraform
for attempt in $(seq 60); do
  helper none rescue
  [[ "${rc}" -eq 0 ]] && break
  sleep 1
done
[[ "${rc}" -eq 0 && "$(value errored)" == none ]] || fail "Terraform did not end after the abort"
prepare '{"revision": "d"}'
ok writer apply "${digest}"
pass "next build continues after an aborted apply"

echo "== pg lost during an apply"
prepare '{"revision": "e", "hold_seconds": 20}'
before="$(serial)"
start_apply
docker stop -t 1 "${pg}" >/dev/null
wait "${apply_pid}" && fail "apply passed without pg"
in_runner -- test -f terraform/proxmox/errored.tfstate || { step="${apply_step}"; fail "no errored.tfstate"; }
ok none rescue
saved="${home}/errored-state/errored-${step}.tfstate"
[[ "$(value errored)" == saved ]] || fail "errored.tfstate was not saved"
grep -qF "${saved}" "${logs}/${step}.err" || fail "the log does not name ${saved}"
[[ "$(in_runner -- stat -c %a "${home}/errored-state" "${saved}" | tr '\n' ' ')" == "700 600 " ]] || fail "the saved state is not private"
in_runner -- test ! -e terraform/proxmox/errored.tfstate || fail "errored.tfstate is still in the workspace"
pass "errored.tfstate saved"
docker start "${pg}" >/dev/null
wait_pg
# The documented recovery.
build '{"revision": "e"}'
ok writer state-check
direct state push "${saved}"
[[ "$(serial)" -gt "${before}" ]] || fail "the recovered state is not newer"
saved_serial="$(in_runner -- python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["serial"])' "${saved}")"
ok writer state-check
# `state push` itself adds one to the serial of the pushed file.
grep -q "serial $((saved_serial + 1))\.$" "${logs}/${step}.err" || fail "state-check does not show the saved serial ${saved_serial} plus one"
ok writer plan
[[ "$(value changes)" == no ]] || fail "changes remain after the recovery"
pass "recovery with state push"

echo "== Secrets"
prepare '{"revision": "f"}'
in_runner -- sh -c 'find terraform/proxmox/.terraform -type f ! -path "*/providers/*" -exec cat {} +' >"${logs}/backend-metadata.txt"
in_runner -- python3 -c 'import sys, zipfile
with zipfile.ZipFile("terraform/proxmox/tfplan") as archive:
    for name in archive.namelist():
        sys.stdout.buffer.write(archive.read(name))' >"${work}/plan-content"
[[ -s "${logs}/backend-metadata.txt" && -s "${logs}/arguments.txt" && -s "${work}/plan-content" ]] || fail "nothing to scan"
for secret in "${writer_password}" "${reader_password}"; do
  if grep -rqF -- "${secret}" "${logs}" "${work}/plan-content"; then fail "a pg password leaked"; fi
done
if grep -rqF -- "${marker_value}" "${logs}"; then fail "a sensitive state value reached a log"; fi
pass "no password in logs, arguments, plan or .terraform; no state value in logs"

echo "All ${passed} cases passed"
