variable "pm_api_url" {
  description = "Proxmox API URL"
  type        = string
}

variable "pm_api_token_id" {
  description = "Proxmox API Token ID"
  type        = string
  sensitive   = true
  default     = null
}

variable "pm_api_token_secret" {
  description = "Proxmox API Token Secret"
  type        = string
  sensitive   = true
  default     = null
}

# pve2 is a standalone node outside HomePVECluster, so it needs its own
# endpoint and its own token -- the cluster credentials above do not reach it.
variable "pm_api_url_pve2" {
  description = "Proxmox API URL for the standalone pve2 node"
  type        = string
}

variable "pm_api_token_id_pve2" {
  description = "Proxmox API Token ID for the standalone pve2 node"
  type        = string
  sensitive   = true
  nullable    = false

  validation {
    condition     = length(trimspace(var.pm_api_token_id_pve2)) > 0
    error_message = "Provide the standalone pve2 token ID through the approved Vault bridge before planning."
  }
}

variable "pm_api_token_secret_pve2" {
  description = "Proxmox API Token Secret for the standalone pve2 node"
  type        = string
  sensitive   = true
  nullable    = false

  validation {
    condition     = length(trimspace(var.pm_api_token_secret_pve2)) > 0
    error_message = "Provide the standalone pve2 token secret through the approved Vault bridge before planning."
  }
}

variable "target_node" {
  description = "Target Proxmox Node"
  type        = string
  default     = "pve0"
}

variable "storage_pool" {
  description = "Proxmox Storage Pool"
  type        = string
  default     = "vmdata"
}

variable "vm_name" {
  description = "Name of the VM to deploy"
  type        = string
  default     = "dev-vm-01"
}

variable "sshkeys" {
  description = "SSH Public Keys"
  type        = list(string)
}

variable "vmid" {
  description = "Proxmox VM ID (set to 0 to auto-assign)"
  type        = number
  default     = 0
}

variable "cores" {
  description = "Number of CPU cores"
  type        = number
  default     = 2
}

variable "memory" {
  description = "Memory in MB"
  type        = number
  default     = 4096
}

variable "disk_size" {
  description = "Disk size (e.g., 20G)"
  type        = string
  default     = "20G"
}

variable "ip_config" {
  description = "IP configuration string (e.g., ip=1.2.3.4/24,gw=1.2.3.1)"
  type        = string
  default     = "ip=dhcp"
}

variable "proxmox_ssh_password" {
  description = "SSH password for Proxmox cluster nodes (from Ansible Vault)"
  type        = string
  sensitive   = true
}

variable "netbox_provisioned_vms" {
  description = "List of VMs to provision, fetched from Netbox"
  type = list(object({
    name           = string
    target_node    = string
    template       = string
    cores          = number
    memory         = number
    disk_size      = string
    ip_address     = string
    vmid           = number
    cloudinit_slot = string
  }))
  default = []
}

# PR validation LXC (docs/planning/2026-12-19-jenkins-pr-validation-lxc.md).
# Both switches stay false on main until the operator's scoped apply (AD-1
# control-plane); a Jenkins plan of main therefore never creates or changes them.
variable "jenkins_pr_agent_enabled" {
  description = "Create the PR validation LXC 121 and its guest firewall"
  type        = bool
  default     = false
}

variable "cluster_firewall_enabled" {
  description = "Manage the datacenter firewall switch (accept-all policies; needed for guest firewalls)"
  type        = bool
  default     = false
}

variable "gitea_address" {
  description = "Gitea HTTP address the PR validation LXC may reach on TCP 3000"
  type        = string
  default     = "192.168.1.119"
}

variable "pr_agent_admin_sources" {
  description = "Sources allowed to SSH into the PR validation LXC (Ansible from the Mac)"
  type        = list(string)
  # Open question O7: narrow to the Mac's reserved address once it has one.
  default = ["192.168.1.0/24"]
}

variable "jenkins_pr_agent_private_networks" {
  description = "Private ranges the PR validation LXC may not reach beyond its allow rules"
  type        = list(string)
  default = [
    "10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
    "fc00::/7", "fe80::/10",
  ]
}
