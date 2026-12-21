mock_provider "proxmox" {}
mock_provider "ansible" {}

variables {
  sshkeys = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAISyntheticTestKeyOnlyNotARealKey000000 synthetic"]
}

run "default_plan_touches_nothing" {
  command = plan
  assert {
    condition = (length(module.jenkins_pr_agent) == 0 && length(proxmox_virtual_environment_firewall_options.jenkins_pr_agent) == 0 &&
      length(proxmox_virtual_environment_firewall_rules.jenkins_pr_agent) == 0 && length(ansible_host.jenkins_pr_agent) == 0 &&
    length(proxmox_virtual_environment_cluster_firewall.datacenter) == 0)
    error_message = "With both switches at their defaults a Jenkins plan of main must not create the LXC or touch the datacenter firewall."
  }
}

run "cluster_firewall_accepts_everything" {
  command = plan
  variables {
    cluster_firewall_enabled = true
  }
  assert {
    condition = (proxmox_virtual_environment_cluster_firewall.datacenter[0].enabled &&
      proxmox_virtual_environment_cluster_firewall.datacenter[0].input_policy == "ACCEPT" &&
      proxmox_virtual_environment_cluster_firewall.datacenter[0].output_policy == "ACCEPT" &&
    proxmox_virtual_environment_cluster_firewall.datacenter[0].forward_policy == "ACCEPT")
    error_message = "The datacenter switch must keep accept-all policies so no other host or guest is filtered."
  }
  assert {
    condition     = length(module.jenkins_pr_agent) == 0
    error_message = "The datacenter switch and the LXC are separate steps."
  }
}

run "guest_firewall_layer_one" {
  command = plan
  variables {
    jenkins_pr_agent_enabled = true
  }

  assert {
    condition = (proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].enabled &&
      proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].ipfilter &&
      proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].macfilter &&
      !proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].dhcp &&
      !proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].ndp &&
      !proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].radv &&
      proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].input_policy == "DROP" &&
    proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].output_policy == "REJECT")
    error_message = "Guest options must enable the firewall with ipfilter and macfilter, no DHCP/NDP/RA, DROP in and REJECT out."
  }

  assert {
    condition     = proxmox_virtual_environment_firewall_options.jenkins_pr_agent[0].container_id == 121 && proxmox_virtual_environment_firewall_rules.jenkins_pr_agent[0].container_id == 121
    error_message = "The guest firewall must belong to CT 121."
  }

  # Order: DNS, controller, Gitea, then the private refusal, then public 443.
  assert {
    condition = (
      [for rule in proxmox_virtual_environment_firewall_rules.jenkins_pr_agent[0].rule : join(" ", [rule.type, rule.action, coalesce(rule.dest, "-"), coalesce(rule.source, "-"), coalesce(rule.proto, "-"), coalesce(rule.dport, "-")])]
      == [
        "out ACCEPT 192.168.1.1 - udp 53",
        "out ACCEPT 192.168.1.1 - tcp 53",
        "out ACCEPT 192.168.1.107 - tcp 8080",
        "out ACCEPT +gitea - tcp 3000",
        "out REJECT +private - - -",
        "out ACCEPT - - tcp 443",
        "in ACCEPT - +admin tcp 22",
      ]
    )
    error_message = "Layer-one rules must allow only DNS, the controller and Gitea on the LAN, refuse other private ranges, then allow public TCP 443."
  }

  assert {
    condition = (toset([for cidr in proxmox_virtual_environment_firewall_ipset.jenkins_pr_agent_private[0].cidr : cidr.name]) == toset([
      "10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "fe80::/10",
    ]))
    error_message = "The private set must match CT110's private_v4 and private_v6."
  }

  assert {
    condition     = [for cidr in proxmox_virtual_environment_firewall_ipset.jenkins_pr_agent_gitea[0].cidr : cidr.name] == ["192.168.1.119"]
    error_message = "Gitea defaults to LXC 119."
  }

  assert {
    condition     = ansible_host.jenkins_pr_agent[0].groups == toset(["pve_lxc", "jenkins_pr_agent"]) || ansible_host.jenkins_pr_agent[0].groups == tolist(["pve_lxc", "jenkins_pr_agent"])
    error_message = "The LXC must not join the jenkins_agent group of CT110."
  }

  assert {
    condition     = length(proxmox_virtual_environment_cluster_firewall.datacenter) == 0
    error_message = "Creating the LXC must not also switch the datacenter firewall."
  }
}
