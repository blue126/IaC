terraform {
  required_version = ">= 1.10"

  # State lives on the executor (remotecc-ops); HCP Terraform was suspended on
  # 2026-12-09. Only the executor runs this root; wsctl's run lock serializes writes.
  backend "local" {
    path = "/srv/remotecc/employee-data/terraform/iac-remotecc/terraform.tfstate"
  }
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.118.1"
    }
    ansible = {
      source  = "ansible/ansible"
      version = "~> 1.3.0"
    }
  }
}
