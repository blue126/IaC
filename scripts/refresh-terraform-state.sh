#!/bin/bash
set -euo pipefail

# Copy each root's Terraform state to terraform/<root>/terraform.tfstate so the
# Ansible dynamic inventory (cloud.terraform.terraform_provider) can read it.
# HCP Terraform was suspended on 2026-12-09; states are local now:
#   proxmox  - on the Jenkins controller (CT 107). Read directly on CT 107,
#              otherwise copied over SSH (PROXMOX_STATE_SSH, default root@CT 107).
#   remotecc - on the executor; copied only when readable on this host.
#   oci      - already terraform/oci/terraform.tfstate on the Mac; nothing to do.
# Never `terraform state pull > terraform.tfstate` in a root whose backend uses
# that same file: the shell truncates it before Terraform reads it.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

ALL_WORKSPACES=(proxmox remotecc oci)
PROXMOX_STATE=/var/lib/jenkins/terraform-state/iac-proxmox-lab/terraform.tfstate
PROXMOX_STATE_SSH="${PROXMOX_STATE_SSH:-root@192.168.1.107}"
REMOTECC_STATE=/srv/remotecc/employee-data/terraform/iac-remotecc/terraform.tfstate

if [ $# -gt 0 ]; then
    WORKSPACES=("$@")
else
    WORKSPACES=("${ALL_WORKSPACES[@]}")
fi

echo "Project root: $PROJECT_ROOT"
echo "Workspaces to refresh: ${WORKSPACES[*]}"

# copy_to <dir> <command...>: write the command's output to <dir>/terraform.tfstate atomically.
copy_to() {
    local dir="$1"; shift
    local tmp="$dir/.terraform.tfstate.refresh.$$"
    (umask 077; "$@" > "$tmp")
    python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$tmp" || { rm -f "$tmp"; echo "Error: copied state is not JSON." >&2; exit 1; }
    mv "$tmp" "$dir/terraform.tfstate"
    echo "  ✓ ${dir}/terraform.tfstate"
}

for ws in "${WORKSPACES[@]}"; do
    dir="${PROJECT_ROOT}/terraform/${ws}"
    case "$ws" in
        esxi)
            printf 'Error: ESXi is retired; its archived state must not feed active inventory.\n' >&2
            exit 1 ;;
        proxmox)
            echo "→ Copying state for proxmox..."
            if [ -r "$PROXMOX_STATE" ]; then
                copy_to "$dir" cat "$PROXMOX_STATE"
            else
                copy_to "$dir" ssh -o BatchMode=yes "$PROXMOX_STATE_SSH" cat "$PROXMOX_STATE"
            fi ;;
        remotecc)
            if [ -r "$REMOTECC_STATE" ]; then
                echo "→ Copying state for remotecc..."
                copy_to "$dir" cat "$REMOTECC_STATE"
            else
                echo "⚠ Skipping remotecc: its state is on the executor."
            fi ;;
        oci)
            echo "→ oci: state is already ${dir}/terraform.tfstate" ;;
        *)
            echo "⚠ Skipping ${ws}: unknown root" ;;
    esac
done

echo "Done."
