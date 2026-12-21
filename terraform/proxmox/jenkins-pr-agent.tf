# Jenkins PR validation agent
# LXC with the iac-validate, iac-review and iac-docbot agent identities; runs
# PR code without deployment credentials (AD-1 control-plane, like CT110).
# Layer one of its egress is this host-side guest firewall, which root inside
# the container cannot change; layer two is the per-UID nftables of the role.

module "jenkins_pr_agent" {
  source = "../modules/proxmox-lxc"
  count  = var.jenkins_pr_agent_enabled ? 1 : 0

  lxc_name       = "jenkins-pr-agent"
  target_node    = "pve0"
  vmid           = 121
  ostemplate     = "local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst"
  cores          = 2
  memory         = 2048
  swap           = 1024
  rootfs_storage = "vmdata"
  rootfs_size    = "16G"
  network_bridge = "vmbr1"
  ip_address     = "192.168.1.121/24"
  gateway        = "192.168.1.1"
  unprivileged   = true
  # Rootless Podman for the iac-validate identity; no keyctl, no fuse.
  features = ["nesting=1"]
  ostype   = "debian"

  sshkeys = var.sshkeys
}

resource "proxmox_virtual_environment_firewall_options" "jenkins_pr_agent" {
  count = var.jenkins_pr_agent_enabled ? 1 : 0

  node_name    = "pve0"
  container_id = module.jenkins_pr_agent[0].lxc_id

  enabled = true
  # Root in the container can change its address and MAC; these drop spoofed packets.
  ipfilter      = true
  macfilter     = true
  dhcp          = false
  ndp           = false
  radv          = false
  input_policy  = "DROP"
  output_policy = "REJECT"
}

resource "proxmox_virtual_environment_firewall_ipset" "jenkins_pr_agent_private" {
  count = var.jenkins_pr_agent_enabled ? 1 : 0

  node_name    = "pve0"
  container_id = module.jenkins_pr_agent[0].lxc_id
  name         = "private"
  comment      = "Private ranges refused after the allow rules"

  dynamic "cidr" {
    for_each = var.jenkins_pr_agent_private_networks
    content {
      name = cidr.value
    }
  }
}

resource "proxmox_virtual_environment_firewall_ipset" "jenkins_pr_agent_gitea" {
  count = var.jenkins_pr_agent_enabled ? 1 : 0

  node_name    = "pve0"
  container_id = module.jenkins_pr_agent[0].lxc_id
  name         = "gitea"
  comment      = "Gitea HTTP"

  cidr {
    name = var.gitea_address
  }
}

resource "proxmox_virtual_environment_firewall_ipset" "jenkins_pr_agent_admin" {
  count = var.jenkins_pr_agent_enabled ? 1 : 0

  node_name    = "pve0"
  container_id = module.jenkins_pr_agent[0].lxc_id
  name         = "admin"
  comment      = "Ansible SSH sources"

  dynamic "cidr" {
    for_each = var.pr_agent_admin_sources
    content {
      name = cidr.value
    }
  }
}

# First match wins: the LAN allows come before the private refusal, public
# TCP 443 after it; output_policy rejects everything else.
resource "proxmox_virtual_environment_firewall_rules" "jenkins_pr_agent" {
  count = var.jenkins_pr_agent_enabled ? 1 : 0

  node_name    = "pve0"
  container_id = module.jenkins_pr_agent[0].lxc_id

  rule {
    type    = "out"
    action  = "ACCEPT"
    dest    = "192.168.1.1"
    proto   = "udp"
    dport   = "53"
    comment = "DNS"
  }
  rule {
    type    = "out"
    action  = "ACCEPT"
    dest    = "192.168.1.1"
    proto   = "tcp"
    dport   = "53"
    comment = "DNS"
  }
  rule {
    type    = "out"
    action  = "ACCEPT"
    dest    = "192.168.1.107"
    proto   = "tcp"
    dport   = "8080"
    comment = "Jenkins controller"
  }
  rule {
    type    = "out"
    action  = "ACCEPT"
    dest    = "+${proxmox_virtual_environment_firewall_ipset.jenkins_pr_agent_gitea[0].name}"
    proto   = "tcp"
    dport   = "3000"
    comment = "Gitea HTTP"
  }
  rule {
    type    = "out"
    action  = "REJECT"
    dest    = "+${proxmox_virtual_environment_firewall_ipset.jenkins_pr_agent_private[0].name}"
    comment = "Every other private destination"
  }
  rule {
    type    = "out"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "443"
    comment = "Public HTTPS"
  }
  rule {
    type    = "in"
    action  = "ACCEPT"
    source  = "+${proxmox_virtual_environment_firewall_ipset.jenkins_pr_agent_admin[0].name}"
    proto   = "tcp"
    dport   = "22"
    comment = "Ansible SSH"
  }
}

output "jenkins_pr_agent_ip" {
  value = var.jenkins_pr_agent_enabled ? module.jenkins_pr_agent[0].lxc_ip : null
}

resource "ansible_host" "jenkins_pr_agent" {
  count = var.jenkins_pr_agent_enabled ? 1 : 0

  name   = "jenkins-pr-agent"
  groups = ["pve_lxc", "jenkins_pr_agent"]
  variables = {
    ansible_host = "192.168.1.121"
  }
}
