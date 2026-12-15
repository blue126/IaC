#!/bin/bash
# Copy terraform/oci/terraform.tfstate after an apply: one copy per serial in
# terraform/oci/backups/ (gitignored) and one on the Jenkins controller (CT 107),
# which the PVE backups of CT 107 cover. Run it from the Mac checkout that holds
# the state.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE="$SCRIPT_DIR/../terraform/oci/terraform.tfstate"
REMOTE="${OCI_STATE_BACKUP_SSH:-root@192.168.1.107}"
REMOTE_DIR=/var/lib/jenkins/terraform-state/iac-oci

[ -f "$STATE" ] || { echo "Error: $STATE not found." >&2; exit 1; }
serial=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["serial"])' "$STATE")
name="terraform.tfstate.serial-$serial"

install -d -m 0700 "$(dirname "$STATE")/backups"
install -m 0600 "$STATE" "$(dirname "$STATE")/backups/$name"
echo "Local copy: terraform/oci/backups/$name"

ssh -o BatchMode=yes "$REMOTE" "install -d -m 0750 -o jenkins -g jenkins $REMOTE_DIR && umask 077 && cat > $REMOTE_DIR/$name.tmp && chown jenkins:jenkins $REMOTE_DIR/$name.tmp && mv $REMOTE_DIR/$name.tmp $REMOTE_DIR/$name" < "$STATE"
echo "Remote copy: $REMOTE:$REMOTE_DIR/$name"
