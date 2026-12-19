---
title: 'Define Gitea LXC 119 and retarget deploy-gitea off CT107'
type: 'feature'
ticket: '4'
created: '2026-12-19'
status: 'built'
baseline_revision: '2bb042b865b89787ee71a167946ce3f23894004b'
route: 'oneshot'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-ci-only-execution/tickets/story-gitea-lxc-and-deploy-retarget.md'
  - '{project-root}/docs/planning/2026-12-19-gitea-off-ct107.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Gitea still runs on the Jenkins controller CT107, and the `gitea` role defaults to `1.23.7` while the live Gitea is `28.2.0`, so any `deploy-gitea.yml` run (including one the controller pipeline selects on its own) downgrades it. There is no Terraform definition or inventory group for a standalone Gitea host.

**Approach:** In one commit, declare LXC 119 (`192.168.1.119`, group `gitea`) in `terraform/proxmox/gitea.tf` following `jenkins-agent.tf`, add `host_vars/gitea.yml`, pin `gitea_version` to `28.2.0`, retarget both plays of `deploy-gitea.yml` to `hosts: gitea` without the `tailscale` role, add a verify-play check that `/api/v1/version` equals `gitea_version`, update `docs/architecture/gitea-role.md`, and record G3 as decided in design §10. Code only: no apply, no playbook run against real hosts, no Gitea/Jenkins/PVE change; Draft PR; ask the user before merging.

</frozen-after-approval>

## Implementation Notes

Oneshot: about 90 changed lines in six files, all mechanical against the design's §3.2–§3.3.

- Implementation predates this plan: commit `b982d106e90393c6eadd6c73b441c5e44b20bf09` on `claude/gitea-off-ct107-pr1` (Draft PR #381), written directly from the design; this plan records it as ticket 4 and reviews it. The ticket files are folded into the same single commit.
- VMID 119 is explicit; `/cluster/nextid` returns 108, which collides with a PBS group of another machine.
- The verify play loads `../roles/gitea/defaults/main.yml` through `vars_files` so the expected version comes from the same place the role installs from. Play `vars_files` outrank inventory vars, noted in the play comment.
- Controller pipeline (`Jenkinsfile`, `git diff HEAD~1 HEAD`): merging selects `terraform plan` (adds `module.gitea`, `ansible_host.gitea`) behind the Apply approval and `deploy-gitea.yml` behind the Ansible approval. Neither runs without a human click; noted in the PR body.
- Review patches (check_mode, comments, doc example) amended into the same single commit.
- Local `validate-repository.sh origin/main HEAD` passes in a clean worktree; the uv venv lacks pip (shimmed the `pip install` call only) and two `jenkins-role-fixture-test.py` cases fail identically on `origin/main`.

## Review Triage Log

Pass 1 (quick): high 0, medium 1, low 3, false 0, maybe-false 0.

- medium, patch: verify-play `uri` to `/api/v1/version` is skipped under `--check` (uri has no check-mode support), so the assert on `gitea_api_version.json` fails and breaks the `--check --diff` dry run the design requires (§8 steps 2 and 5). Added `check_mode: false` to the read-only GET, as other playbooks do.
- low, patch: F11 comment in `deploy-gitea.yml` still said role defaults are unavailable in the verify play although it now loads them. Comment rewritten.
- low, patch: `gitea-role.md` verify example lacked `vars_files` and had a module-less task. Example now mirrors the playbook.
- low, rejected: `vars_files` outranks inventory, so overriding `gitea_version` in inventory would make verify compare against the defaults value. No inventory override exists, the play comment says to change the version in role defaults, and a fix keeping role-default precedence (include_role tricks or a separate fact) is not a simple correction.
- low, defer: `ansible_host.gitea` is in `pve_lxc`, nested under `tailscale` in `groups.yml`, so `install-tailscale.yml` would include it. Same pattern as CT107 and CT110, not introduced here; entry added to `_bmad-output/implementation-artifacts/deferred-work.md`.

## Verification

**Commands:**
- `terraform -chdir=terraform/proxmox init -backend=false && terraform -chdir=terraform/proxmox validate` -- expected: valid
- `terraform fmt -check -recursive terraform/` -- expected: no tracked file listed
- `cd ansible && ansible-playbook playbooks/deploy-gitea.yml --syntax-check --vault-password-file <main checkout>/ansible/.vault_pass` -- expected: success
- `scripts/ci/validate-repository.sh origin/main HEAD` -- expected: `repo_validation_status=passed`
