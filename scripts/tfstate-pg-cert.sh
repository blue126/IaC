#!/bin/bash
# Generate the pinned self-signed certificate of the Terraform state backend
# (architecture AD-16). Writes the public certificate into the tfstate-pg role
# and prints the private key once, for `ansible-vault encrypt_string` into
# vault_tfstate_pg_tls_key. Run only to create or replace the certificate.
set -euo pipefail

name="${1:-tfstate.willfan.me}"
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cert="${repo_root}/ansible/roles/tfstate-pg/files/server.crt"
workdir="$(mktemp -d)"
trap 'rm -rf "${workdir}"' EXIT

openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -days 3650 -subj "/CN=${name}" \
  -addext "subjectAltName=DNS:${name}" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -keyout "${workdir}/server.key" -out "${cert}" 2>/dev/null

echo "Certificate written to ${cert}" >&2
echo "Private key (store in Vault, then discard):" >&2
cat "${workdir}/server.key"
