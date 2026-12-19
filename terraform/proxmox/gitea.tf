# Gitea
# Own LXC, moved off the Jenkins controller CT107.
# VMID and IP are explicit: /cluster/nextid returns 108, which is taken on PBS.

module "gitea" {
  source = "../modules/proxmox-lxc"

  lxc_name       = "gitea"
  target_node    = "pve0"
  vmid           = 119
  ostemplate     = "local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst"
  cores          = 1
  memory         = 1024
  swap           = 512
  rootfs_storage = "vmdata"
  rootfs_size    = "8G"
  network_bridge = "vmbr1"
  ip_address     = "192.168.1.119/24"
  gateway        = "192.168.1.1"
  unprivileged   = true
  features       = ["nesting=1"]
  ostype         = "debian"

  sshkeys = var.sshkeys
}

output "gitea_ip" {
  value = module.gitea.lxc_ip
}

resource "ansible_host" "gitea" {
  name   = "gitea"
  groups = ["pve_lxc", "gitea"]
  variables = {
    ansible_host = "192.168.1.119"
  }
}
