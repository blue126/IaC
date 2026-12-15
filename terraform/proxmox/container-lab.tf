# VMID matches the last octet of the VM address (pve2 static range .231-.254).
# Re-import after a host-side renumber instead of letting a vm_id change
# plan a replacement.
import {
  to = proxmox_virtual_environment_vm.containerlab
  id = "pve2/234"
}

resource "proxmox_virtual_environment_vm" "containerlab" {
  provider = proxmox.pve2

  name      = "containerlab"
  node_name = "pve2"
  vm_id     = 234
  # Kept stopped (user decision, 2026-12-15); start it by hand when needed.
  started = false
  on_boot = false

  bios            = "ovmf"
  machine         = "q35"
  boot_order      = ["scsi0"]
  scsi_hardware   = "virtio-scsi-pci"
  keyboard_layout = "en-us"
  tablet_device   = true

  agent {
    enabled = true
    timeout = "5s"
    trim    = false
    type    = "virtio"
  }

  cpu {
    cores   = 12
    sockets = 1
    type    = "host"
  }

  memory {
    dedicated = 32768
    floating  = 32768
  }

  # Existing EFI volume: pve2-ssd:234/vm-234-disk-0.raw.
  efi_disk {
    datastore_id      = "pve2-ssd"
    file_format       = "raw"
    type              = "4m"
    pre_enrolled_keys = true
  }

  disk {
    datastore_id      = "pve2-ssd"
    path_in_datastore = "234/vm-234-disk-1.raw"
    file_format       = "raw"
    interface         = "scsi0"
    size              = 100
    aio               = "io_uring"
    backup            = true
    cache             = "none"
    discard           = "on"
    iothread          = false
    replicate         = true
    ssd               = false
  }

  # Preserve the original NoCloud seed as a regular CD-ROM; never regenerate it.
  cdrom {
    file_id   = "local:iso/containerlab-108-frozen-seed-20261026.iso"
    interface = "ide2"
  }

  operating_system {
    type = "other"
  }

  serial_device {
    device = "socket"
  }

  vga {
    type   = "serial0"
    memory = 16
  }

  network_device {
    bridge      = "vmbr0"
    model       = "virtio"
    mac_address = "BC:24:11:B3:C8:DE"
    firewall    = false
  }

  lifecycle {
    prevent_destroy = true

    # The provider reads legacy creation metadata even without a managed seed
    # disk (seen when this VM was adopted on bpg 0.70; not rechecked since).
    # The explicit CD-ROM owns the original NoCloud seed; never recreate it.
    ignore_changes = [initialization, efi_disk[0].pre_enrolled_keys]
  }
}

output "container_lab_ip" {
  value = "${ansible_host.container_lab.variables.ansible_host}/24"
}

resource "ansible_host" "container_lab" {
  depends_on = [proxmox_virtual_environment_vm.containerlab]

  name   = "container-lab"
  groups = ["pve_vms"]
  variables = {
    ansible_user = "ubuntu"
    ansible_host = "192.168.1.234"
  }
}

# Preserve the existing inventory resource through the service-name change.
moved {
  from = ansible_host.ubuntu_2604
  to   = ansible_host.container_lab
}
