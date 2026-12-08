terraform {
  # removed blocks (see compute.tf) need Terraform 1.7.
  required_version = ">= 1.7.0"

  cloud {
    organization = "homelab-roseville"

    workspaces {
      name = "iac-oci"
    }
  }

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "8.3.0"
    }
  }
}
