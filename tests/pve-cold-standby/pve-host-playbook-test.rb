#!/usr/bin/env ruby
# Offline structural checks for the PVE host playbooks and read-only audit tasks.

require "minitest/autorun"
require "yaml"

ROOT = File.expand_path("../..", __dir__)
ANSIBLE = File.join(ROOT, "ansible")
PLAYBOOKS = File.join(ANSIBLE, "playbooks")
ROLE = File.join(ANSIBLE, "roles", "pve-host-config")

class PveHostPlaybookTest < Minitest::Test
  def yaml(path)
    YAML.safe_load(File.read(path), aliases: true)
  end

  def test_configure_playbook_has_deploy_role_and_verify_play
    plays = yaml(File.join(PLAYBOOKS, "configure-pve-hosts.yml"))

    assert_equal 2, plays.length
    assert_includes plays.first.fetch("roles"), "pve-host-config"
    assert_includes plays.last.fetch("tags"), "verify"
    verify_import = plays.last.fetch("tasks").first.fetch("ansible.builtin.import_role")
    assert_equal "pve-host-config", verify_import.fetch("name")
    assert_equal "verify", verify_import.fetch("tasks_from")
    verify_tasks = yaml(File.join(ROLE, "tasks", "verify.yml"))
    assert_equal 4, verify_tasks.length
    assert verify_tasks.any? { |task| task.fetch("name").include?("Assert deployed manual link contents") }
  end

  def test_drift_playbook_imports_only_the_read_only_role_tasks
    plays = yaml(File.join(PLAYBOOKS, "check-pve-host-drift.yml"))

    assert_equal 1, plays.length
    assert_equal "proxmox_cluster", plays.first.fetch("hosts")
    imported = plays.first.fetch("tasks").first.fetch("ansible.builtin.import_role")
    assert_equal "pve-host-config", imported.fetch("name")
    assert_equal "drift", imported.fetch("tasks_from")
  end

  def test_drift_tasks_use_only_read_only_modules_and_commands
    tasks = yaml(File.join(ROLE, "tasks", "drift.yml"))
    allowed_modules = %w[
      ansible.builtin.command
      ansible.builtin.debug
      ansible.builtin.fail
      ansible.builtin.find
      ansible.builtin.set_fact
      ansible.builtin.slurp
      ansible.builtin.stat
    ]
    allowed_commands = %w[ip ovs-vsctl pveversion uname systemctl proxmox-boot-tool findmnt]

    tasks.each do |task|
      module_names = task.keys.grep(/^ansible\.builtin\./)
      assert_equal 1, module_names.length, "expected one module in #{task.fetch('name')}"
      assert_includes allowed_modules, module_names.first

      next unless module_names.first == "ansible.builtin.command"

      command = task.fetch(module_names.first)
      command_name = command.split.first
      assert_includes allowed_commands, command_name, "unexpected read-only command in #{task.fetch('name')}"
    end
  end

  def test_drift_reads_detailed_interface_metadata_for_physical_mac_matching
    tasks = yaml(File.join(ROLE, "tasks", "drift.yml"))
    task = tasks.find { |entry| entry.fetch("name") == "Read PVE network interface facts" }

    assert_equal "ip -d -j link show", task.fetch("ansible.builtin.command")
  end

  def test_boot_fact_parser_receives_status_result_and_return_code
    tasks = yaml(File.join(ROLE, "tasks", "drift.yml"))
    task = tasks.find { |entry| entry.fetch("name") == "Build observed PVE host state" }
    boot_facts = task.fetch("ansible.builtin.set_fact").fetch("pve_host_drift_observed").fetch("boot_facts")

    assert_includes boot_facts, "pve_host_boot_tool_status"
    refute_includes boot_facts, "pve_host_boot_tool_status.stdout"
  end

  def test_native_link_files_are_read_and_checked_without_writes
    tasks = yaml(File.join(ROLE, "tasks", "drift.yml"))
    task = tasks.find { |entry| entry.fetch("name") == "Read native pinning link files" }

    refute_nil task
    assert_equal "ansible.builtin.slurp", task.keys.grep(/^ansible\.builtin\./).first
    assert_match(/pve_host_pinning\.method\s*==\s*['\"]native['\"]/, task.fetch("when"))
  end

  def test_configuration_tasks_assert_mac_facts_and_guard_mutation_behind_manual_link_method
    tasks = yaml(File.join(ROLE, "tasks", "main.yml"))
    mac_assertion = tasks.find { |task| task.fetch("name").include?("Assert configured MACs") }
    template_tasks = tasks.select { |task| task.key?("ansible.builtin.template") }

    refute_nil mac_assertion
    assert_includes mac_assertion.fetch("ansible.builtin.assert").fetch("that").first, "pve_host_has_nic_mac"
    assert_equal "Update initramfs for PVE NIC link changes", template_tasks.first.fetch("notify")
    refute_empty template_tasks
    template_tasks.each do |task|
      assert_match(/pve_host_pinning\.method\s*==\s*['\"]manual-link['\"]/, task.fetch("when"))
    end
  end

  def test_link_changes_update_initramfs_without_rebooting
    handlers = yaml(File.join(ROLE, "handlers", "main.yml"))

    assert_equal 1, handlers.length
    command = handlers.first.fetch("ansible.builtin.command").fetch("argv")
    assert_equal %w[update-initramfs -u], command
    refute_includes command, "reboot"
  end

  def test_kernel_discovery_includes_linked_kernel_images
    tasks = yaml(File.join(ROLE, "tasks", "drift.yml"))
    task = tasks.find { |entry| entry.fetch("name").include?("Find installed PVE kernel images") }

    assert_equal true, task.fetch("ansible.builtin.find").fetch("follow")
  end
end
