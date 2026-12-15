terraform {
  # removed blocks (see compute.tf) need Terraform 1.7.
  required_version = ">= 1.7.0"

  # State is terraform/oci/terraform.tfstate on the Mac, the only place this
  # root runs; HCP Terraform was suspended on 2026-12-09. After each apply run
  # scripts/backup-oci-state.sh.
  backend "local" {}

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "8.3.0"
    }
  }
}

# A checkout without the state file (another worktree, CI) would plan against
# an empty state and try to create a second OCI Hub. Fail the plan instead.
# The condition reads a variable so `terraform validate`, where variables are
# unknown, skips it.
output "state_host_guard" {
  value = "mac-main-checkout"

  precondition {
    condition     = var.tenancy_ocid == null ? false : fileexists("${path.root}/terraform.tfstate")
    error_message = "terraform/oci has no terraform.tfstate here. Its state lives only in the main IaC checkout on the Mac; run Terraform there."
  }
}
