# The proxmox-vm module's optional vTPM. Only the mock provider is used: no
# Proxmox API, credentials or state.
mock_provider "proxmox" {
  mock_data "proxmox_virtual_environment_vms" {
    defaults = {
      vms = [{
        name      = "ubuntu-24.04-template"
        node_name = "pve0"
        status    = "stopped"
        tags      = []
        template  = true
        vm_id     = 9000
      }]
    }
  }
}

variables {
  vm_name     = "synthetic-vm"
  target_node = "pve0"
}

run "no_tpm_by_default" {
  command = plan

  assert {
    condition     = length(proxmox_virtual_environment_vm.vm.tpm_state) == 0
    error_message = "A VM that does not set tpm_state must not get a TPM."
  }
}

run "template_vm_gets_tpm_on_the_named_datastore" {
  command = plan

  variables {
    tpm_state = { datastore_id = "synthetic-pool" }
  }

  assert {
    condition     = length(proxmox_virtual_environment_vm.vm.tpm_state) == 1
    error_message = "tpm_state must add exactly one TPM."
  }
  assert {
    condition     = proxmox_virtual_environment_vm.vm.tpm_state[0].datastore_id == "synthetic-pool"
    error_message = "The TPM state disk must be on the named datastore."
  }
  assert {
    condition     = proxmox_virtual_environment_vm.vm.tpm_state[0].version == "v2.0"
    error_message = "The TPM must be v2.0."
  }
}

run "image_vm_gets_the_same_tpm" {
  command = plan

  variables {
    image_url       = "https://example.invalid/synthetic.img"
    image_file_name = "synthetic.img"
    image_checksum  = "0000000000000000000000000000000000000000000000000000000000000000"
    tpm_state       = { datastore_id = "synthetic-pool" }
  }

  assert {
    condition = (
      length(proxmox_virtual_environment_vm.vm.tpm_state) == 1 &&
      proxmox_virtual_environment_vm.vm.tpm_state[0].datastore_id == "synthetic-pool" &&
      proxmox_virtual_environment_vm.vm.tpm_state[0].version == "v2.0"
    )
    error_message = "A cloud-image VM must get the same v2.0 TPM on the named datastore."
  }
}

run "missing_datastore_is_rejected" {
  command = plan

  variables {
    tpm_state = {}
  }

  expect_failures = [var.tpm_state]
}

run "null_datastore_is_rejected" {
  command = plan

  variables {
    tpm_state = { datastore_id = null }
  }

  expect_failures = [var.tpm_state]
}

run "blank_datastore_is_rejected" {
  command = plan

  variables {
    tpm_state = { datastore_id = " " }
  }

  expect_failures = [var.tpm_state]
}
