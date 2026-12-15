# Mock-provider tests for compute.tf and oci-hub-backup.tf (AD-32). They read
# no credentials or state and never apply against OCI. Mock providers skip the
# provider's own planning, so they cannot show "no replace"; the read-only
# real plan stays the gate for that.
mock_provider "oci" {}

variables {
  tenancy_ocid     = "ocid1.tenancy.oc1..synthetic"
  user_ocid        = "ocid1.user.oc1..synthetic"
  fingerprint      = "00:00:00:00:00:00:00:00:00:00:00:00:00:00:00:00"
  private_key_path = "/nonexistent/synthetic-oci-api-key.pem"
  region           = "ap-sydney-1"
  ssh_public_key   = "synthetic-ssh-key.pub"
}

run "backup_policy_stays_within_five_backups" {
  command = plan
  assert {
    condition     = length(oci_core_volume_backup_policy.oci_hub_weekly.schedules) == 1
    error_message = "The Hub backup policy must have exactly one schedule; another one would pass the 5 Always Free backups."
  }
  assert {
    condition     = alltrue([for schedule in oci_core_volume_backup_policy.oci_hub_weekly.schedules : schedule.period == "ONE_WEEK"])
    error_message = "The Hub backup schedule must stay weekly."
  }
  assert {
    condition     = alltrue([for schedule in oci_core_volume_backup_policy.oci_hub_weekly.schedules : schedule.retention_seconds <= 2419200])
    error_message = "The Hub backups must be kept at most 28 days (2419200 s)."
  }
}

run "instance_keeps_its_boot_volume_on_destroy" {
  command = plan
  assert {
    condition     = oci_core_instance.oracle_cloud_ubuntu2404.preserve_boot_volume == true
    error_message = "preserve_boot_volume must stay true, so a destroy that bypasses prevent_destroy keeps the boot volume."
  }
}

# The rule matches only failed backups (status read from a real event, 2026-12-08).
run "backup_failure_alert_reaches_the_email_topic" {
  command = plan
  # A plan-time topic id, so the topic references can be compared.
  override_resource {
    target          = oci_ons_notification_topic.oci_hub_backup_alerts
    override_during = plan
    values = {
      id = "ocid1.onstopic.oc1..alerts"
    }
  }
  assert {
    condition     = oci_ons_subscription.oci_hub_backup_alerts_email.protocol == "EMAIL" && oci_ons_subscription.oci_hub_backup_alerts_email.endpoint == "hello@willfan.me"
    error_message = "Backup alerts must go to the admin email subscription."
  }
  assert {
    condition     = oci_ons_subscription.oci_hub_backup_alerts_email.topic_id == "ocid1.onstopic.oc1..alerts"
    error_message = "The email subscription must be on the backup alert topic."
  }
  assert {
    condition     = one(one(oci_events_rule.oci_hub_backup_end.actions).actions).topic_id == "ocid1.onstopic.oc1..alerts"
    error_message = "The alert rule must send to the backup alert topic."
  }
  assert {
    condition     = contains(jsondecode(oci_events_rule.oci_hub_backup_end.condition).eventType, "com.oraclecloud.blockvolumes.createbootvolumebackup.end")
    error_message = "The alert rule must match boot volume backup end events."
  }
  assert {
    condition     = jsondecode(oci_events_rule.oci_hub_backup_end.condition).data.additionalDetails.status == ["operationFailed"]
    error_message = "The alert rule must match only failed backups (data.additionalDetails.status, read from a real event)."
  }
  assert {
    condition     = oci_events_rule.oci_hub_backup_end.is_enabled && one(one(oci_events_rule.oci_hub_backup_end.actions).actions).action_type == "ONS"
    error_message = "The alert rule must be enabled and send to the Notifications topic."
  }
}

# State just after a restore: the instance boots from the restored volume and
# the assignment is still on the old one.
run "restored_state" {
  state_key = "hub"
  module {
    source = "./restored-hub"
  }
  override_resource {
    target = oci_core_instance.oracle_cloud_ubuntu2404
    values = {
      boot_volume_id = "ocid1.bootvolume.oc1..restored"
    }
  }
}

run "plan_after_restore" {
  command   = plan
  state_key = "hub"
  assert {
    condition     = oci_core_instance.oracle_cloud_ubuntu2404.source_details[0].source_type == "bootVolume"
    error_message = "A plan after a restore must not move the boot volume back to the image."
  }
  assert {
    condition     = oci_core_instance.oracle_cloud_ubuntu2404.source_details[0].source_id == "ocid1.bootvolume.oc1..restored"
    error_message = "A plan after a restore must keep the restored boot volume."
  }
  assert {
    condition     = oci_core_volume_backup_policy_assignment.oci_hub_boot_volume.asset_id == "ocid1.bootvolume.oc1..restored"
    error_message = "The backup policy assignment must follow the instance's current (restored) boot volume."
  }
}
