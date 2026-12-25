variable "vm_name" {
  description = "The name of the VM"
  type        = string
}

variable "target_node" {
  description = "The Proxmox node to deploy to"
  type        = string
}

variable "template_name" {
  description = "The template to clone from (ignored when image_url is set)"
  type        = string
  default     = "ubuntu-24.04-template"
}

variable "image_url" {
  description = "Pinned URL of a cloud image to import as the system disk; null clones template_name instead"
  type        = string
  default     = null
}

variable "image_file_name" {
  description = "Filename for the downloaded cloud image (required with image_url)"
  type        = string
  default     = null
}

variable "image_checksum" {
  description = "Checksum of the cloud image (required with image_url)"
  type        = string
  default     = null
}

variable "image_checksum_algorithm" {
  description = "Checksum algorithm used for the cloud image"
  type        = string
  default     = "sha256"
}

variable "image_datastore" {
  description = "Datastore used to cache the downloaded cloud image"
  type        = string
  default     = "local"
}

variable "full_clone" {
  description = "Whether to perform a full clone"
  type        = bool
  default     = true
}

variable "cores" {
  description = "Number of CPU cores"
  type        = number
  default     = 2
}

variable "cpu_type" {
  description = "CPU type for the VM (e.g., host, kvm64, x86-64-v2-AES)"
  type        = string
  default     = "host"
}

variable "memory" {
  description = "Amount of memory in MB"
  type        = number
  default     = 2048
}

variable "storage_pool" {
  description = "Storage pool for disks"
  type        = string
  default     = "local-zfs"
}

variable "disk_size" {
  description = "Size of the root disk"
  type        = string
  default     = "50G"
}

variable "disk_discard" {
  description = "Discard behavior for the VM system disk"
  type        = string
  default     = "on"

  validation {
    condition     = contains(["on", "ignore"], var.disk_discard)
    error_message = "disk_discard must be on or ignore."
  }
}

variable "network_bridge" {
  description = "Network bridge to attach to"
  type        = string
  default     = "vmbr1"
}

variable "network_vlan_id" {
  description = "VLAN tag for the network device; null leaves the port untagged"
  type        = number
  default     = null
}

variable "ciuser" {
  description = "Cloud-Init User"
  type        = string
  default     = "ubuntu"
}

variable "sshkeys" {
  description = "SSH Public Keys"
  type        = list(string)
  default     = []
}

variable "bootstrap_password" {
  description = "Initial Cloud-Init password; Ansible disables SSH password login after key verification"
  type        = string
  sensitive   = true
  default     = null
}

variable "agent" {
  description = "Enable QEMU Guest Agent"
  type        = number
  default     = 1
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

variable "vmid" {
  description = "Proxmox VM ID"
  type        = number
  default     = 0
}

variable "ip_address" {
  description = "Static IP Address (format: ip=x.x.x.x/24,gw=x.x.x.x)"
  type        = string
  default     = null
}

variable "bios" {
  description = "BIOS type (seabios or ovmf)"
  type        = string
  default     = "ovmf"
}

variable "machine" {
  description = "Machine type (i440fx or q35)"
  type        = string
  default     = "q35"
}

variable "cicustom" {
  description = "Cloud-Init custom snippet"
  type        = string
  default     = "user=local:snippets/cloud-init-ubuntu.yml"
}

variable "efidisk_storage" {
  description = "Storage pool for EFI disk (defaults to storage_pool if null)"
  type        = string
  default     = null
}

variable "efi_pre_enrolled_keys" {
  description = "Whether the EFI disk enrolls Microsoft Secure Boot keys"
  type        = bool
  default     = true
}

variable "tpm_state" {
  description = "Adds a vTPM (always v2.0) whose state disk is on datastore_id; null adds none. On an existing VM any change restarts it, and removing it destroys the TPM state and everything sealed to it"
  type = object({
    # Optional only so that the validation below reports a missing value.
    datastore_id = optional(string)
  })
  default = null

  validation {
    condition     = var.tpm_state == null ? true : try(trimspace(var.tpm_state.datastore_id) != "", false)
    error_message = "tpm_state requires datastore_id; the provider would otherwise silently use local-lvm."
  }
}

variable "network_mac_address" {
  description = "Fixed MAC address for the VirtIO network device, or null to auto-generate"
  type        = string
  default     = null
}

variable "network_firewall" {
  description = "Whether to enable the Proxmox firewall on the primary network device"
  type        = bool
  default     = false
}

variable "nameserver" {
  description = "DNS Nameserver"
  type        = string
  default     = "192.168.1.1"
}

variable "gateway" {
  description = "Network Gateway"
  type        = string
  default     = "192.168.1.1"
}

variable "cloudinit_slot" {
  description = "Slot for Cloud-Init drive (e.g., scsi1, ide2)"
  type        = string
  default     = "scsi1"
}

variable "onboot" {
  description = "Whether to start the VM on boot"
  type        = bool
  default     = true
}

variable "protection" {
  description = "Whether Proxmox protects the VM from deletion"
  type        = bool
  default     = false
}

variable "vga_type" {
  description = "VGA type (serial0 for serial console, std for standard VGA)"
  type        = string
  default     = "serial0"
}

variable "tags" {
  description = "Tags for the VM"
  type        = list(string)
  default     = []
}

variable "balloon_memory" {
  description = "Balloon device minimum memory in MB. null = same as memory (monitoring only, no shrinking). 0 = disabled."
  type        = number
  default     = null
}

variable "initial_started" {
  description = "Create-time power state; later power operations remain outside Terraform"
  type        = bool
  default     = true
}

variable "hook_script_file_id" {
  description = "Optional pre-start boundary hook; null preserves existing consumers"
  type        = string
  default     = null
}

variable "vendor_data_file_id" {
  description = "Optional vendor bootstrap; generated user data continues to supply hostname and administrator keys"
  type        = string
  default     = null
}
