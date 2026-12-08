# Test-only config: the OCI Hub state just after a restore, before the next
# apply. The instance boots from the restored volume (source_type bootVolume)
# and the backup policy assignment is still on the old volume. Same resource
# addresses as terraform/oci, so hub-instance.tftest.hcl can plan the real
# root on this state. Applied only against the mock provider.
terraform {
  required_providers {
    oci = { source = "oracle/oci", version = "8.3.0" }
  }
}

variable "tenancy_ocid" {
  type = string
}

resource "oci_core_instance" "oracle_cloud_ubuntu2404" {
  availability_domain = "clRZ:AP-SYDNEY-1-AD-1"
  compartment_id      = var.tenancy_ocid
  shape               = "VM.Standard.A1.Flex"

  source_details {
    source_id   = "ocid1.bootvolume.oc1..restored"
    source_type = "bootVolume"
  }
}

resource "oci_core_volume_backup_policy" "oci_hub_weekly" {
  compartment_id = var.tenancy_ocid
  display_name   = "oci-hub-weekly"
}

resource "oci_core_volume_backup_policy_assignment" "oci_hub_boot_volume" {
  asset_id  = "ocid1.bootvolume.oc1..old"
  policy_id = oci_core_volume_backup_policy.oci_hub_weekly.id
}
