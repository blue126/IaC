#!/bin/bash
# Copy the terraform/oci state after an apply (architecture AD-16): pull it from
# the pg backend through scripts/tf-oci.sh, keep one copy per serial in
# terraform/oci/backups/ (gitignored) and one on the Jenkins controller (CT 107),
# which the PVE backups of CT 107 cover, and print serial, lineage and SHA-256
# for the AD-9 log. Run it on the Mac, the root's writer.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUPS="$SCRIPT_DIR/../terraform/oci/backups"
REMOTE="${OCI_STATE_BACKUP_SSH:-root@192.168.1.107}"
REMOTE_DIR=/var/lib/jenkins/terraform-state/iac-oci

install -d -m 0700 "$BACKUPS"
tmp="$(mktemp "$BACKUPS/.pull.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
"$SCRIPT_DIR/tf-oci.sh" state pull > "$tmp"
read -r serial lineage < <(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["serial"], d["lineage"])' "$tmp")
name="terraform.tfstate.serial-$serial"

install -m 0600 "$tmp" "$BACKUPS/$name"
echo "Local copy: terraform/oci/backups/$name"

ssh -o BatchMode=yes "$REMOTE" "install -d -m 0750 -o jenkins -g jenkins $REMOTE_DIR && umask 077 && cat > $REMOTE_DIR/$name.tmp && chown jenkins:jenkins $REMOTE_DIR/$name.tmp && mv $REMOTE_DIR/$name.tmp $REMOTE_DIR/$name" < "$BACKUPS/$name"
echo "Remote copy: $REMOTE:$REMOTE_DIR/$name"
echo "serial=$serial lineage=$lineage sha256=$(shasum -a 256 "$BACKUPS/$name" | cut -d' ' -f1)"
