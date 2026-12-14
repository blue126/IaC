# RemoteCC Infrastructure

Outward-facing RemoteCC VMs: employee workspaces, VM500 (HAPI control plane), the employee template and its bootstrap file, and remotecc-ops.

- State: local backend on the executor, `/srv/remotecc/employee-data/terraform/iac-remotecc/terraform.tfstate` (moved off HCP Terraform `iac-remotecc` in 2026-12 after HCP was suspended). Plans and state reads run on the executor only; a Mac checkout has no state.
- Driven by `wsctl` on the executor, not by Jenkins. The employee roster is runtime data on the executor (`oci-hub-workspaces.auto.tfvars.json`), not in Git.
- Internal homelab VMs stay in `../proxmox/`.
