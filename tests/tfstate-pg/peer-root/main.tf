# Stand-in for terraform/proxmox in tests/tfstate-pg/run-peer-check.sh. It runs
# only against that script's temporary Postgres and creates no infrastructure:
# the Proxmox endpoint is a local stub, and guests are planned but never applied.
terraform {
  backend "pg" {}
  # Same versions and constraints as terraform/proxmox: the check reuses its
  # lock file with -lockfile=readonly.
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

provider "proxmox" {
  endpoint  = "https://127.0.0.1:8006/"
  api_token = "check@pve!check=00000000-0000-0000-0000-000000000000"
  insecure  = true
}

variable "revision" {
  type    = string
  default = "0"
}

variable "hold_seconds" {
  type    = number
  default = 0
}

variable "fail" {
  type    = bool
  default = false
}

variable "hosts" {
  type = map(string)
  default = {
    n8n   = "192.0.2.6"
    caddy = "192.0.2.7"
  }
}

# Must never appear in a log.
variable "marker_value" {
  type      = string
  sensitive = true
}

resource "ansible_host" "host" {
  for_each = var.hosts

  name   = each.key
  groups = ["peer_check"]
  variables = {
    ansible_host = each.value
    marker       = var.marker_value
  }
}

# The CI host's inventory entry, present in the state like in terraform/proxmox.
resource "ansible_host" "ci" {
  name   = "jenkins"
  groups = ["peer_check"]
  variables = {
    ansible_host = "192.168.1.107"
  }
}

# "first" succeeds before "second" waits or fails, so an apply can stop halfway.
resource "terraform_data" "first" {
  triggers_replace = var.revision
}

resource "terraform_data" "second" {
  triggers_replace = terraform_data.first.id

  provisioner "local-exec" {
    command = "sleep ${var.hold_seconds}; ${var.fail ? "exit 1" : "true"}"
  }
}
