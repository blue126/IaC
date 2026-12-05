# pve2 permissions used by the Home Assistant T7910 engine
# (homeassistant/scripts/t7910_engine.py): read node status and shut the host
# down, and read, start and stop the PBS VM.
#
# The ha@pve user and its ha@pve!homeassistant token stay unmanaged: the token
# secret cannot be imported and lives only in HA's secrets.yaml.
#
# HA is granted exactly one guest: the PBS VM. The guest ACL path is built from
# proxmox_virtual_environment_vm.pbs, so a renumber through Terraform moves the
# grant (tests/ci/t7910-engine-contract-test.py rejects literal or all-guest
# paths). Other running guests are stopped by the pve2 host shutdown itself.
#
# Post-apply (manual, on root@pve2): the grants on 231, 232, 233 and 250 were
# created by hand before this file and are intentionally not imported. Remove
# them, then confirm `pveum acl list` shows HA_GuestPowerAudit only on the PBS VM:
#   for vmid in 231 232 233 250; do
#     pveum acl delete "/vms/${vmid}" --roles HA_GuestPowerAudit --users ha@pve
#     pveum acl delete "/vms/${vmid}" --roles HA_GuestPowerAudit --tokens 'ha@pve!homeassistant'
#   done

locals {
  pve2_ha_user          = "ha@pve"
  pve2_ha_token         = "ha@pve!homeassistant"
  pve2_ha_pbs_acl_path  = "/vms/${proxmox_virtual_environment_vm.pbs.vm_id}"
  pve2_ha_node_acl_path = "/nodes/pve2"
}

import {
  to = proxmox_virtual_environment_role.ha_node_power_audit
  id = "HA_NodePowerAudit"
}

resource "proxmox_virtual_environment_role" "ha_node_power_audit" {
  provider = proxmox.pve2

  role_id    = "HA_NodePowerAudit"
  privileges = ["Sys.Audit", "Sys.PowerMgmt"]
}

import {
  to = proxmox_virtual_environment_role.ha_guest_power_audit
  id = "HA_GuestPowerAudit"
}

resource "proxmox_virtual_environment_role" "ha_guest_power_audit" {
  provider = proxmox.pve2

  role_id    = "HA_GuestPowerAudit"
  privileges = ["VM.Audit", "VM.PowerMgmt"]
}

import {
  to = proxmox_virtual_environment_acl.ha_node_user
  id = "${local.pve2_ha_node_acl_path}?${local.pve2_ha_user}?HA_NodePowerAudit"
}

resource "proxmox_virtual_environment_acl" "ha_node_user" {
  provider = proxmox.pve2

  path      = local.pve2_ha_node_acl_path
  user_id   = local.pve2_ha_user
  role_id   = proxmox_virtual_environment_role.ha_node_power_audit.role_id
  propagate = true
}

import {
  to = proxmox_virtual_environment_acl.ha_node_token
  id = "${local.pve2_ha_node_acl_path}?${local.pve2_ha_token}?HA_NodePowerAudit"
}

resource "proxmox_virtual_environment_acl" "ha_node_token" {
  provider = proxmox.pve2

  path      = local.pve2_ha_node_acl_path
  token_id  = local.pve2_ha_token
  role_id   = proxmox_virtual_environment_role.ha_node_power_audit.role_id
  propagate = true
}

import {
  to = proxmox_virtual_environment_acl.ha_pbs_user
  id = "${local.pve2_ha_pbs_acl_path}?${local.pve2_ha_user}?HA_GuestPowerAudit"
}

resource "proxmox_virtual_environment_acl" "ha_pbs_user" {
  provider = proxmox.pve2

  path      = local.pve2_ha_pbs_acl_path
  user_id   = local.pve2_ha_user
  role_id   = proxmox_virtual_environment_role.ha_guest_power_audit.role_id
  propagate = true
}

import {
  to = proxmox_virtual_environment_acl.ha_pbs_token
  id = "${local.pve2_ha_pbs_acl_path}?${local.pve2_ha_token}?HA_GuestPowerAudit"
}

resource "proxmox_virtual_environment_acl" "ha_pbs_token" {
  provider = proxmox.pve2

  path      = local.pve2_ha_pbs_acl_path
  token_id  = local.pve2_ha_token
  role_id   = proxmox_virtual_environment_role.ha_guest_power_audit.role_id
  propagate = true
}
