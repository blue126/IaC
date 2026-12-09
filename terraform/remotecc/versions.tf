terraform {
  required_version = ">= 1.10"

  cloud {
    organization = "homelab-roseville"

    workspaces {
      name = "iac-remotecc"
    }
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
