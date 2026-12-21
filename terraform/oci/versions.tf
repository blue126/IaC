terraform {
  # removed blocks (see compute.tf) need Terraform 1.7.
  required_version = ">= 1.7.0"

  # State lives in the pg backend on the gateway (architecture AD-4/AD-16),
  # database tfstate_oci; the Mac is its only writer. Run Terraform for this
  # root only through scripts/tf-oci.sh, which supplies the connection and
  # checks ci/tfstate-writers.yml first. After each apply run
  # scripts/backup-oci-state.sh.
  backend "pg" {}

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "8.3.0"
    }
  }
}

# After the move to pg no local state may exist: a stray terraform.tfstate
# means someone ran against the local backend and would diverge (AD-4).
# The condition reads a variable so `terraform validate`, where variables are
# unknown, skips it.
output "state_host_guard" {
  value = "pg-tfstate-oci"

  precondition {
    condition     = var.tenancy_ocid == null ? false : !fileexists("${path.root}/terraform.tfstate")
    error_message = "terraform/oci/terraform.tfstate exists, but this root's state is in the pg backend. Move the file aside and run through scripts/tf-oci.sh."
  }
}
