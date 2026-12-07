# Weekly backups of the OCI Hub boot volume (AD-32).
# Weekly with 4-week retention holds 4 backups, and briefly 5 while the oldest
# expires as the newest is made. That fills the 5 Always Free volume backups,
# so keep no manual backup alongside it.
# Backups are made by OCI itself; the executor holds no OCI credentials (AD-15).
resource "oci_core_volume_backup_policy" "oci_hub_weekly" {
  compartment_id = var.tenancy_ocid
  display_name   = "oci-hub-weekly"

  schedules {
    backup_type       = "INCREMENTAL"
    period            = "ONE_WEEK"
    retention_seconds = 2419200 # 4 weeks
    offset_type       = "STRUCTURED"
    day_of_week       = "MONDAY"
    hour_of_day       = 16 # 16:00 UTC is 02:00-03:00 Tuesday in Sydney
    time_zone         = "UTC"
  }
}

# Bound to the instance's current boot volume. Replacing the boot volume during
# a restore leaves this assignment on the old volume until the next apply, which
# replaces the assignment onto the new one; the restore must run that apply.
resource "oci_core_volume_backup_policy_assignment" "oci_hub_boot_volume" {
  asset_id  = oci_core_instance.oracle_cloud_ubuntu2404.boot_volume_id
  policy_id = oci_core_volume_backup_policy.oci_hub_weekly.id
}
