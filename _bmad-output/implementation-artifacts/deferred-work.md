# Deferred work

- source_spec: `_bmad-output/initiative-ci-only-execution/plan-t7910-engine-iac.md`
  summary: Switch the HA T7910 power flow to the deployed rewrite (`scripts/t7910-power/` on HA, branch `wt/t_ebbc878f`) after rebasing it on main, porting the engine behavior added after 2026-10-10 and verifying it with the real-HA harness.
  evidence: The live flow still runs `homeassistant/scripts/t7910_engine.py`, now tracked in the repository; the rewrite is deployed on HA but unused, and its branch predates the 2026-11 engine changes (PBS onboot grace, verify deadline, PBS VMID 249).

- source_spec: `_bmad-output/initiative-ci-only-execution/plan-t7910-engine-iac.md`
  summary: Quote-escape every helper state that `shell_command.t7910_advance` in `homeassistant/packages/t7910-power.yaml` interpolates (today only `t7910_failure` strips single quotes), so a stray quote cannot shift or break the engine's argv.
  evidence: PR #323 Claude review flagged it as shell injection; HA renders templated shell_commands with shlex.split and execs them without a shell, so there is no command execution, but an unbalanced quote makes shlex fail or re-splits arguments. Pre-existing in the verbatim import; the plan forbids behavior changes.
- source_spec: `_bmad-output/initiative-ci-only-execution/plan-t7910-engine-iac.md`
  summary: Make `do_power_off()` in `homeassistant/scripts/t7910_engine.py` stop treating a socket state of `unavailable`/`unknown` as off, so a transient integration outage cannot end the cycle with the host still powered and a "socket off" status.
  evidence: PR #323 Claude review (non-blocking); the code path finishes the cycle without requesting switch_turn_off. Pre-existing engine behavior, kept verbatim by this PR.
- source_plan: `_bmad-output/initiative-ci-only-execution/tickets/story-ct110-egress-and-update-gate-plan.md`
  summary: The git plugin on CT107 is 5.10.1 while ci/toolchain-bom.yml plugin_upgrade.lock pins 5.8.1; reconcile the controller BOM in the controller story.
  evidence: read-only ssh to CT107 on 2026-12-16 (MANIFEST Plugin-Version of /var/lib/jenkins/plugins/git.jpi) versus ci/toolchain-bom.yml plugin_upgrade.lock entry for git.
- source_plan: `_bmad-output/initiative-ci-only-execution/tickets/story-ct110-egress-and-update-gate-plan.md`
  summary: Decide whether CT110 egress must also refuse LAN hosts reached on global IPv6 addresses or via hairpin NAT on TCP 443, which the private-range sets do not cover.
  evidence: Review of story 3; unverified (maybe-false): depends on whether the LAN has a global IPv6 prefix or hairpin NAT. If yes, both identities can reach LAN services on 443.
- source_plan: `_bmad-output/initiative-ci-only-execution/tickets/story-ct110-egress-and-update-gate-plan.md`
  summary: Before enabling the Terraform stage on CT110, declare SSH egress for `iac-deploy` to the Proxmox node addresses the bpg provider's `ssh {}` blocks use.
  evidence: terraform/proxmox/provider.tf has ssh blocks (username root) for every proxmox provider; the story 3 egress list only declares 8006, so disk-import style operations would be refused.
- source_plan: `_bmad-output/initiative-ci-only-execution/tickets/story-ct110-egress-and-update-gate-plan.md`
  summary: Before CT110 runs Terraform, declare egress for `iac-deploy` to the pg state backend on TCP 5432, by its stable internal DNS name and LAN-only.
  evidence: Architecture session 2026-12-17 (AD-16 draft, not yet committed) chose the official pg backend for terraform/proxmox and terraform/oci; the story 3 egress list has no 5432 target.
- source_plan: `_bmad-output/initiative-ci-only-execution/tickets/story-ct110-egress-and-update-gate-plan.md`
  summary: Reconcile ci/toolchain-bom.yml plugin_upgrade.lock with the plugins upgraded on CT107 for Lockable Resources (caffeine-api, credentials, matrix-project, junit, checks-api, echarts-api, jackson3-api, prism-api; new jackson-annotations2-api, woodstox-core-api), so the guarded upgrade playbook does not downgrade them.
  evidence: Lockable Resources 1582 install on 2026-12-17; Jenkins refused to load it until these minimum versions were present. Backups of the replaced .jpi files are in /root/plugin-backup-20261217 on CT107.
- source_plan: `_bmad-output/initiative-ci-only-execution/tickets/story-gitea-lxc-and-deploy-retarget-plan.md`
  summary: Decide whether the Gitea LXC (and other LAN-only LXCs such as CT107 and CT110) should stay in `pve_lxc`, which `ansible/inventory/groups.yml` nests under `tailscale`, so `install-tailscale.yml` would enrol it in the tailnet.
  evidence: Review of story 4; `terraform/proxmox/gitea.tf` uses groups `pve_lxc`, `gitea` like `jenkins-agent.tf`. The design keeps Gitea LAN-only and unprivileged LXCs lack `/dev/net/tun`; only the `tailscale` role in `deploy-gitea.yml` was removed. Pre-existing pattern, not introduced here.
- source_spec: `Jenkinsfile` (PR #385 tfplan guard review)
  summary: Make the controller `Jenkinsfile` Check Changes stage diff against `GIT_PREVIOUS_SUCCESSFUL_COMMIT` (falling back to `HEAD~1` when unset) instead of `HEAD~1..HEAD`, so a push of several commits classifies every Terraform/playbook change and a failed build's playbooks are re-selected by the next build.
  evidence: IaC-Homelab-Pipeline only classifies the last commit of a push; Replay/Restart/Rebuild all check out the latest main, so #268's `deploy-gitea.yml` (Ansible exit 4) could not be re-run from Jenkins and was run from the Mac. Keep the change small: `Jenkinsfile-peer` is planned to replace this pipeline.
- source_spec: `Jenkinsfile` (PR #385 tfplan guard review)
  summary: Decide whether the controller `Jenkinsfile` should hold `lock('iac-global')` like `Jenkinsfile-peer`, which is the "lock exclusion with IaC deploys" evidence `ci/agent-jobs.yml` still owes for n8n-rental.
  evidence: The repository `Jenkinsfile` has neither `lock('iac-global')` nor `disableResume()`; only `Jenkinsfile-peer` does. Cost: an approval wait inside the lock would block n8n-rental for up to the 30-minute build timeout. `disableResume` adds little after the #385 guard.
- source_spec: `Jenkinsfile` (PR #385 tfplan guard review)
  summary: If the Jenkins controller ever gains accounts other than the owner, restrict the Replay permission to administrators, because Replay can edit the script and remove the in-script restart/replay apply guard.
  evidence: PR #385 guards against accidental restart/replay applies only from inside the pipeline script; the Jenkins controller is single-user today, so no change is needed now.
- retired: ccaf1e536bba
  reason: completed
  issue: 388
- retired: 5b36fb4b8b03
  reason: completed
  issue: 398
- retired: a45b5e31dde3
  reason: completed
  issue: 398
- source_spec: `_bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md`
  summary: Once OpenBao is in production, move the homelab passwords the owner looks up in Notion into it, use its web UI for lookup, then remove the password columns from Notion.
  evidence: The owner uses the Notion "Device and Service" table mainly to look up passwords, stored there in plaintext under the accepted risk in docs/reference/doc-accuracy-contract/security-boundary.md. On 2026-12-20 the owner chose to keep them in Notion until OpenBao is ready, without an interim password manager, and to remove the automated sync (the table is maintained by hand). Notion keeps page history, so rotate the moved passwords after clearing the columns.
- retired: 27b9c8614462
  reason: not_planned
  issue: 118
- retired: 48986d14a04d
  reason: completed
  issue: 407
- retired: 3e5e4fb6ef89
  reason: completed
  issue: 407
- retired: 47343d35fd49
  reason: completed
  issue: 407
- retired: 10d574aedcd2
  reason: not_planned
  issue: 407
- retired: 453022a7a8da
  reason: not_planned
  issue: 407
- retired: 9edeaed3bc69
  reason: not_planned
  issue: 407
- retired: c828e598eb2e
  reason: not_planned
  issue: 407
- source_plan: `_bmad-output/plan-jenkins-casc-takeover.md`
  summary: Make config-write.yml stage plugin jars and restart Jenkins in one unit, so a failure after the download cannot leave new jars that load at an unrelated restart.
  evidence: get_url replaces plugins/<id>.jpi in place and the restart comes only from the Restart Jenkins handler, which does not run when a later task fails (no force_handlers, no block/rescue).
