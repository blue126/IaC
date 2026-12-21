# Datacenter firewall switch (cluster-wide, shared by pve0 and pve1).
# Accept-all policies and no cluster rules: only guests whose own firewall
# options say enabled are filtered (today only the PR validation LXC).
# AD-1 control-plane: enabled by the operator, never by a Jenkins apply.

resource "proxmox_virtual_environment_cluster_firewall" "datacenter" {
  count = var.cluster_firewall_enabled ? 1 : 0

  enabled        = true
  ebtables       = true
  input_policy   = "ACCEPT"
  output_policy  = "ACCEPT"
  forward_policy = "ACCEPT"
}
