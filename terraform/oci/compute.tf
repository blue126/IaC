resource "oci_core_instance" "oracle_cloud_ubuntu2404" {
  availability_domain = "clRZ:AP-SYDNEY-1-AD-1"
  compartment_id      = var.tenancy_ocid
  display_name        = "oracle-cloud-ubuntu2404"
  shape               = "VM.Standard.A1.Flex"

  # Matches the running instance; it was resized outside Terraform after the import.
  shape_config {
    memory_in_gbs = 12
    ocpus         = 2
  }

  # Ignored by lifecycle below: edits to source_id (the image) or
  # boot_volume_size_in_gbs change nothing on the running instance.
  source_details {
    source_id               = "ocid1.image.oc1.ap-sydney-1.aaaaaaaay46dnss2xv46ueh6osq5q6u33h5bateig3az4e6eo24ru2vb4zea"
    source_type             = "image"
    boot_volume_size_in_gbs = 200
  }

  metadata = {
    ssh_authorized_keys = file(var.ssh_public_key)
  }

  # If prevent_destroy is ever bypassed, a destroy keeps the boot volume
  # instead of deleting it with the instance (it then costs storage until
  # someone deletes it).
  preserve_boot_volume = true

  create_vnic_details {
    assign_public_ip = true
    subnet_id        = "ocid1.subnet.oc1.ap-sydney-1.aaaaaaaal2432iozkhc324kjnrlxfmtoa5dz7v37m62xlkceb5lypbp3kbmq"
    nsg_ids          = [oci_core_network_security_group.unified_proxy.id]
  }

  # This instance is the OCI Hub (AD-32). A restore replaces its boot volume,
  # which changes source_details. Ignoring source_details is what keeps a later
  # apply from rebuilding the boot volume from the image or replacing the
  # instance, either of which would discard the restore. prevent_destroy refuses
  # plans that destroy this resource only while this block stays in the
  # configuration: rename it only with a moved block, and never remove it
  # without a removed block that sets destroy = false. The backup policy
  # assignment in oci-hub-backup.tf refers to this instance, so removing the
  # instance also needs a removed block for that assignment.
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [metadata, defined_tags, freeform_tags, create_vnic_details[0].defined_tags, source_details]
  }
}
