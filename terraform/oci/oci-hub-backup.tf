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
    hour_of_day       = 12 # 12:00 UTC is 22:00-23:00 Monday in Sydney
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

# Backup alert (AD-15): OCI itself emails the admin; nothing here needs the
# executor to hold OCI credentials. The subscription stays pending until the
# admin clicks the confirmation link in OCI's first email.
# The topic name is unique in the tenancy and cannot be changed in place.
resource "oci_ons_notification_topic" "oci_hub_backup_alerts" {
  compartment_id = var.tenancy_ocid
  name           = "oci-hub-backup-alerts"
  description    = "OCI Hub boot volume backup alerts (AD-32)"
}

resource "oci_ons_subscription" "oci_hub_backup_alerts_email" {
  compartment_id = var.tenancy_ocid
  topic_id       = oci_ons_notification_topic.oci_hub_backup_alerts.id
  protocol       = "EMAIL"
  endpoint       = "hello@willfan.me"
}

# Matches only boot volume backup end events whose status is operationFailed,
# scheduled and manual alike. The status path was read from a real event on
# 2026-12-08: data.additionalDetails.status, operationSucceed on success.
# It cannot alert when no backup is attempted at all: a detached policy, an
# assignment left on an old volume, and possibly the 5-backup limit.
# Events delivery is at least once, so an alert can arrive twice.
resource "oci_events_rule" "oci_hub_backup_end" {
  compartment_id = var.tenancy_ocid
  display_name   = "oci-hub-backup-end"
  description    = "Email the admin when a boot volume backup fails (AD-32)"
  is_enabled     = true
  condition = jsonencode({
    eventType = ["com.oraclecloud.blockvolumes.createbootvolumebackup.end"]
    data = {
      additionalDetails = {
        status = ["operationFailed"]
      }
    }
  })

  actions {
    actions {
      action_type = "ONS"
      is_enabled  = true
      topic_id    = oci_ons_notification_topic.oci_hub_backup_alerts.id
    }
  }
}
