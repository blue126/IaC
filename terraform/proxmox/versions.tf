terraform {
  # State lives on the Jenkins controller (CT 107); HCP Terraform was suspended
  # on 2026-12-09. Only Jenkins runs this root; disableConcurrentBuilds() and
  # Terraform's file lock serialize writes. See the guard output below.
  backend "local" {
    path = "/var/lib/jenkins/terraform-state/iac-proxmox-lab/terraform.tfstate"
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

# A checkout without the state file (for example the Mac) would plan against
# an empty state and try to recreate every guest. Fail the plan instead.
# The condition reads a variable so `terraform validate`, where variables are
# unknown, skips it.
output "state_host_guard" {
  value = "jenkins-ct107"

  precondition {
    condition     = var.pm_api_url == null ? false : fileexists("/var/lib/jenkins/terraform-state/iac-proxmox-lab/terraform.tfstate")
    error_message = "terraform/proxmox runs only on the Jenkins controller (CT 107), where its state lives. Use scripts/refresh-terraform-state.sh to read a copy elsewhere."
  }
}
