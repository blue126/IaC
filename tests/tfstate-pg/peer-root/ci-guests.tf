# Protected guests that already exist, used by run-peer-check.sh only in the
# cases that change them. The script pushes them into its throwaway state and a
# local stub answers their reads, so an unchanged checkout plans no change.
resource "proxmox_virtual_environment_container" "ci" {
  node_name     = "pve0"
  vm_id         = 107
  start_on_boot = true

  lifecycle {
    ignore_changes = [operating_system, initialization, disk, console, timeout_start]
  }
}

resource "proxmox_virtual_environment_vm" "ci" {
  node_name = "pve0"
  vm_id     = 110
  on_boot   = true

  lifecycle {
    ignore_changes = [operating_system, memory]
  }
}

resource "proxmox_virtual_environment_acl" "ci" {
  path    = "/vms/107"
  role_id = "PVEAuditor"
  user_id = "ha@pve"
}
