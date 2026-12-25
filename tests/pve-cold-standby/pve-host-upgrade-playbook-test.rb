#!/usr/bin/env ruby
# frozen_string_literal: true

require 'minitest/autorun'
require 'yaml'

class PveHostUpgradePlaybookTest < Minitest::Test
  ROOT = File.expand_path('../..', __dir__)
  PLAYBOOK = File.join(ROOT, 'ansible/playbooks/upgrade-pve-hosts.yml')
  ROLE = File.join(ROOT, 'ansible/roles/pve-host-upgrade/tasks')

  def read_yaml(path)
    YAML.safe_load(File.read(path), aliases: true)
  end

  def test_all_upgrade_yaml_files_parse_and_templates_are_balanced
    files = Dir.glob(File.join(ROOT, 'ansible/roles/pve-host-upgrade/**/*.yml')) +
            [PLAYBOOK, *%w[pve0 pve1 pve2].map do |host|
              File.join(ROOT, "ansible/inventory/host_vars/#{host}.yml")
            end]

    files.each do |path|
      source = File.read(path)
      YAML.safe_load(source, aliases: true)
      assert_equal source.scan('{{').length, source.scan('}}').length, path
    end
  end

  def test_upgrade_plays_are_explicitly_serial_and_ordered
    plays = read_yaml(PLAYBOOK)
    upgrade_plays = plays.select do |play|
      play.dig('vars', 'pve_host_upgrade_phase') == 'upgrade'
    end
    assert_equal %w[pve1 pve2 pve0], upgrade_plays.map { |play| play.fetch('hosts') }
    upgrade_plays.each do |play|
      assert_equal 1, play.fetch('serial')
      assert_equal true, play.fetch('any_errors_fatal')
    end
  end

  def test_each_host_has_a_following_verify_play
    plays = read_yaml(PLAYBOOK)
    verify_plays = plays.select do |play|
      play.dig('vars', 'pve_host_upgrade_phase') == 'verify'
    end

    assert_equal %w[pve1 pve2 pve0], verify_plays.map { |play| play.fetch('hosts') }
    verify_plays.each do |play|
      assert_equal 1, play.fetch('serial')
      assert_equal true, play.fetch('any_errors_fatal')
      assert_includes Array(play['tags']), 'verify'
    end
  end

  def test_preflight_assert_is_the_first_upgrade_gate_before_any_mutation
    upgrade_tasks = read_yaml(File.join(ROLE, 'upgrade.yml'))
    task_files = upgrade_tasks.map { |task| task.fetch('ansible.builtin.import_tasks') }
    assert_equal %w[preflight.yml backup.yml simulate.yml run-upgrade.yml reboot.yml], task_files

    preflight = read_yaml(File.join(ROLE, 'preflight.yml'))
    assertion = preflight.find do |task|
      Array(task.dig('ansible.builtin.assert', 'that')).include?('pve_host_upgrade_preflight.approved')
    end
    refute_nil assertion
    assert_includes Array(assertion.dig('ansible.builtin.assert', 'that')),
                    'pve_host_upgrade_preflight.approved'
    refute assertion.key?('ignore_errors')
    refute assertion.key?('failed_when')

    preflight_source = File.read(File.join(ROLE, 'preflight.yml'))
    %w[
      pve_host_upgrade_console_or_onsite_confirmed
      pve_host_upgrade_pve0_maintenance_confirmed
      pve_host_upgrade_pve2_backup_window_clear
    ].each do |confirmation|
      assert_includes preflight_source, "#{confirmation} | default(false)"
    end

    assert_equal 'preflight.yml', task_files.first
    assert_operator task_files.index('preflight.yml'), :<, task_files.index('backup.yml')
    assert_operator task_files.index('backup.yml'), :<, task_files.index('simulate.yml')
    assert_operator task_files.index('simulate.yml'), :<, task_files.index('run-upgrade.yml')
    assert_operator task_files.index('run-upgrade.yml'), :<, task_files.index('reboot.yml')
  end

  def test_upgrade_and_reboot_are_only_reached_after_preflight_and_plan_approval
    run_tasks = read_yaml(File.join(ROLE, 'run-upgrade.yml'))
    systemd_task = run_tasks.find do |task|
      command = task.dig('ansible.builtin.command', 'argv')&.first
      command == 'systemd-run' || command == '/usr/bin/systemd-run'
    end
    refute_nil systemd_task
    assert_includes systemd_task.fetch('when'), 'pve_host_upgrade_plan.safe'
    assert_includes systemd_task.fetch('when'), 'pve_host_upgrade_plan.has_changes'
    apt_argv = systemd_task.dig('ansible.builtin.command', 'argv')
    assert_includes apt_argv, 'Dpkg::Options::=--force-confdef'
    assert_includes apt_argv, 'Dpkg::Options::=--force-confold'
    assert_includes File.read(File.join(ROOT, 'docs/architecture/2026-12-17-pve-host-upgrade.md')),
                    '--force-confold'

    reboot_tasks = read_yaml(File.join(ROLE, 'reboot.yml'))
    reboot_task = reboot_tasks.find { |task| task.key?('ansible.builtin.reboot') }
    refute_nil reboot_task
    assert_includes reboot_task.fetch('when'), 'pve_host_upgrade_plan.has_changes'
    refute reboot_task.key?('ignore_errors')
  end

  def test_later_nodes_require_previous_host_verification_to_prevent_play_continuation
    preflight = read_yaml(File.join(ROLE, 'preflight.yml'))
    source = File.read(File.join(ROLE, 'preflight.yml'))
    verify = read_yaml(File.join(ROLE, 'verify.yml'))

    assert_includes source, "hostvars['pve1'].pve_host_upgrade_verified"
    assert_includes source, "hostvars['pve2'].pve_host_upgrade_verified"
    assert_includes source, "inventory_hostname == 'pve2'"
    assert_includes source, "inventory_hostname == 'pve0'"
    failure_messages = preflight.map do |task|
      task.dig('ansible.builtin.assert', 'fail_msg')
    end.compact
    assert failure_messages.any? { |message| message.include?('pve1 has not completed post-upgrade verification') }
    assert failure_messages.any? { |message| message.include?('earlier PVE hosts have not completed post-upgrade verification') }
    assert_equal true, verify.last.dig('ansible.builtin.set_fact', 'pve_host_upgrade_verified')
  end

  def test_verify_plays_force_fresh_facts_before_reusing_kernel_drift_check
    verify_plays = read_yaml(PLAYBOOK).select do |play|
      play.dig('vars', 'pve_host_upgrade_phase') == 'verify'
    end
    assert_equal [false], verify_plays.map { |play| play.fetch('gather_facts') }.uniq

    verify_tasks = read_yaml(File.join(ROLE, 'verify.yml'))
    assert verify_tasks.first.key?('ansible.builtin.setup'),
           'verify must explicitly refresh facts before any task uses post-reboot state'
    drift = verify_tasks.find { |task| task.dig('ansible.builtin.include_role', 'name') == 'pve-host-config' }
    refute_nil drift
    assert_operator verify_tasks.index(verify_tasks.first), :<, verify_tasks.index(drift)
  end

  def test_upgrade_simulation_uses_configured_protected_packages_without_logging_raw_output
    simulation = read_yaml(File.join(ROLE, 'simulate.yml'))
    task = simulation.find { |entry| entry.dig('ansible.builtin.command', 'argv')&.include?('dist-upgrade') }
    refute_nil task
    assert_equal true, task.fetch('no_log')
    defaults = read_yaml(File.join(ROOT, 'ansible/roles/pve-host-upgrade/defaults/main.yml'))
    assert_includes defaults.fetch('pve_host_upgrade_protected_packages'), 'proxmox-ve'
    assert_includes defaults.fetch('pve_host_upgrade_protected_packages'), 'pve-manager'
    refute task.to_s.include?('proxmox-ve')
    refute task.to_s.include?('pve-manager')
  end

  def test_verification_reuses_c3_drift_logic_and_keeps_pve2_quorum_exception
    verify = read_yaml(File.join(ROLE, 'verify.yml'))
    config_assertion = verify.find do |task|
      task.dig('ansible.builtin.assert', 'that')&.any? do |condition|
        condition.include?('pve_host_upgrade_bridge_config_errors')
      end
    end
    refute_nil config_assertion

    reuse = verify.find { |task| task.key?('ansible.builtin.include_role') }
    refute_nil reuse
    assert_equal 'pve-host-config', reuse.dig('ansible.builtin.include_role', 'name')
    assert_equal 'drift', reuse.dig('ansible.builtin.include_role', 'tasks_from')
    assert_operator verify.index(config_assertion), :<, verify.index(reuse)

    quorum = verify.find { |task| task.dig('ansible.builtin.command', 'argv')&.include?('pvecm') }
    refute_nil quorum
    assert_equal "inventory_hostname != 'pve2'", quorum.fetch('when')
    assert_includes quorum['until'].to_s, 'Quorate: Yes'
    assert_operator quorum.fetch('retries'), :>, 1

    vm_status = verify.find { |task| task.dig('ansible.builtin.command', 'argv')&.include?('qm') }
    assert_includes vm_status['until'].to_s, 'status: running'
    assert_operator vm_status.fetch('retries'), :>, 1

    tank_status = verify.find { |task| task.dig('ansible.builtin.command', 'argv')&.include?('tank') }
    assert_includes tank_status['until'].to_s, 'ONLINE'
    assert_operator tank_status.fetch('retries'), :>, 1
  end

  def test_backup_task_exposes_sanitized_failure_diagnostics
    backup = read_yaml(File.join(ROLE, 'backup.yml'))
    task = backup.find { |entry| entry.dig('ansible.builtin.script', 'cmd').to_s.include?('pve-upgrade-backup.py') }
    refute_nil task
    refute_equal true, task['no_log']
  end
end
