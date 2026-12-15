# terraform/oci mock-provider tests

These tests cover the public `terraform/oci` root (the OCI Hub instance, its ingress rules and boot-volume backup). They use only the mock provider (oracle/oci pinned at 8.3.0): no backend, no credentials, no state, no apply. The OCI Hub service, workspace and HAPI tests moved with their code to the private remotecc repository (`IaC/tests/oci-hub/`).

PR validation runs them whenever `terraform/oci/*`, this directory or the validator changes; locally use the same entry:

```bash
scripts/ci/validate-terraform.sh terraform/oci
```

`prepare-oci-terraform.py` copies every `.tf` of `terraform/oci` except `versions.tf` and `provider.tf` (no tfvars), every `*.tftest.hcl` here and `restored-hub/` into a temporary root, writes a backend-free `versions.tf` and a synthetic SSH public key; the validator runs `terraform init -backend=false` and `terraform test` there and deletes the root afterwards.

- `ingress.tftest.hcl`: direct sources, compatibility with the old GA sources, rejection of ambiguous sources and overly wide ranges, and the isolation switch `oci_hub_isolated`, which removes only the two WireGuard ingress rules and keeps the NSG. Whether removing a stateful rule cuts an established WireGuard session is not provable by a mock test or a plan; confirm it with a live peer in a restore drill.
- `hub-instance.tftest.hcl`: `compute.tf` and `oci-hub-backup.tf`. One weekly backup schedule with retention of at most 28 days (2419200 s), `preserve_boot_volume = true`, and an alarm rule matching only boot-volume backup end events whose `data.additionalDetails.status` is `operationFailed`, sent to the mail topic. With `restored-hub/` it builds the state after a boot-volume swap (instance booted from the restored volume, policy still attached to the old one) and asserts the plan does not reset `source_details` to the image and moves the policy assignment to the restored volume. The mock provider does not run the provider's own plan, so "no instance replacement" still rests on a read-only real plan before apply.
