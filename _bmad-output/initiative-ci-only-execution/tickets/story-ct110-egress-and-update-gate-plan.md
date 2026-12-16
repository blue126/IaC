---
title: 'CT110 private-network egress, marker permissions, Mac update gate and pipeline plugin pins'
type: 'feature'
ticket: '3'
created: '2026-12-16'
status: 'built'
baseline_revision: '204d21acfff0b1a12d7711d73b6d2532aaf7535d'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-ci-only-execution/tickets/story-ct110-egress-and-update-gate.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** After story 2, CT110's two identities have no outbound limit, the marker directory is world-readable, `deploy-jenkins-agent.yml` restarts agents without draining, and the plugins `Jenkinsfile-peer` uses are not all pinned. CT110 must not take real credentials until these hold (AD-10).

**Approach:** Add a per-UID nftables egress table loaded before the agent services, with a CI contract test and an `nft -c` check, plus live probes in Verify. Restrict marker directories to the two identities. Add a pre-tasks gate in the playbook that refuses to touch an active CT110 without an operator maintenance confirmation, or while a marker or build process exists. Record the pipeline's plugin pins in the BOM without changing CT107 convergence.

## Boundaries & Constraints

**Always:** Rules use `table inet` and numeric UIDs. Each identity reaches only its declared private targets (IP, protocol, port); every other private range (IPv4 RFC1918, 100.64/10, 169.254/16; IPv6 `fc00::/7`, `fe80::/10`) is refused; public TCP 443 and DNS to the declared resolver are allowed; everything else from these UIDs is refused. Loopback stays open. Agent services require the table to be loaded. The gate runs before `common`.

**Decision (2026-12-16, user):** Plugin pins record the versions CT107 actually runs (read-only `ssh root@192.168.1.107`, MANIFEST `Plugin-Version` and `sha256sum` of each `.jpi`, 2026-12-16). Lockable Resources is not installed on CT107; its pin is the spine's verified `1582.v54e3b_a_8eda_3a_` with the SHA-256 from updates.jenkins.io, marked as not yet on the controller. When controller plugins are upgraded, the same change updates these pins.

**Never:** Allow SSH to OCI hosts. Change `Jenkinsfile-peer` behaviour or `ci/agent-jobs.yml`. Change the BOM sections the CT107 `jenkins` role reads (`managed_plugins`, `plugin_upgrade.*`) or ansible-core. Query or write the live controller. Deploy.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Declared target | `iac-deploy` → 192.168.1.107:8080 | allowed | — |
| Other identity's target | `iac-deploy` → 192.168.1.107:3000 (only `iac-apps`) | refused | reject |
| Undeclared private | either identity → 192.168.1.105:22, 10.x, `fd00::1` | refused | reject |
| Public HTTPS | either → public IP :443 | allowed | — |
| Other public port | either → public IP :22 | refused | reject |
| Table missing | nftables not loaded | agent services do not start | unit start fails |
| Update without confirmation | agent services active, `jenkins_agent_maintenance_confirmed` unset | play fails before `common` | assert |
| Busy agent | marker present or non-JVM process of an identity | play fails before `common` | assert |
| First install | services not installed | gate passes without confirmation | — |
| Pipeline plugin unpinned | a step plugin used by `Jenkinsfile-peer` lacks a pin | CI fails | test failure |

</frozen-after-approval>

## Code Map

- `ansible/roles/jenkins-agent/defaults/main.yml`: add `jenkins_agent_egress_targets` per identity (list of `{ip, proto, port}`) and `jenkins_agent_dns_resolvers: [192.168.1.1]`. Values, checked against inventory: `iac-deploy` → 192.168.1.107 tcp 8080, 192.168.1.50 tcp 8006 (pve0 API, `terraform/proxmox/pve-cluster.tf:5`), 192.168.1.52 tcp 8006 (pve2), 192.168.1.106 tcp 22 (VM106 n8n); `iac-apps` → 192.168.1.107 tcp 8080, 3000, 2222, 192.168.1.106 tcp 22. Resolver default is the LXC module's 192.168.1.1 (`terraform/modules/proxmox-lxc/variables.tf:147`).
- New `ansible/roles/jenkins-agent/templates/jenkins-agent-egress.nft.j2`: starts with `table inet jenkins_agent_egress` + `delete table inet jenkins_agent_egress` (idempotent replace, no `flush ruleset`), then the table. Numeric UIDs from the existing "Read provisioned peer Unix IDs" result.
- `ansible/roles/jenkins-agent/tasks/runtime.yml`, after accounts exist:
  - assert every `nameserver` in `/etc/resolv.conf` is in `jenkins_agent_dns_resolvers`;
  - template the rules to `/etc/nftables.d/jenkins-agent-egress.nft` (validate `nft -c -f %s`); `lineinfile` `include "/etc/nftables.d/*.nft"` into `/etc/nftables.conf`; enable `nftables.service`; load the file with `nft -f` in a task (not a handler) when it changed, so rules are in place before the agents start or restart.
  - accounts: `groups: jenkins-agent-markers` (replacing the empty list) with that group created first; marker top dir `root:jenkins-agent-markers 0750`, subdirs `<id>:jenkins-agent-markers 0750`.
- `ansible/roles/jenkins-agent/templates/jenkins-agent.service.j2`: `After=nftables.service`, `Requires=nftables.service`, `ExecStartPre=+/usr/sbin/nft list table inet jenkins_agent_egress` (`+` runs it with full privileges, outside `User=` and the address-family limit); `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6`.
- `ansible/playbooks/deploy-jenkins-agent.yml`:
  - `pre_tasks` in the deploy play (before `common`; facts are already gathered): if either `jenkins-agent@` unit exists (LoadState `loaded`), assert `jenkins_agent_maintenance_confirmed | bool` (controller quiet-down and a verified backup, AD-11). Whether or not units exist: no `in-progress` marker in either subdir (missing dirs pass), and no process of either UID other than that unit's `MainPID`. First install (no units, no accounts) passes.
  - Verify: marker dir owner/group/mode; `nft list table inet jenkins_agent_egress`; when services are active, per identity `runuser -u <id> -- timeout 5 bash -c 'exec 3<>/dev/tcp/IP/PORT'` succeeds for 192.168.1.107:8080 and fails for a listening port declared only for the other identity (`iac-deploy` → 192.168.1.107:3000, `iac-apps` → 192.168.1.50:8006), so a refusal is not a down host.
- `tests/ci/jenkins-role-fixture-test.py`: the actual-Verify fixture (~L53-94) needs mocks for the new `nft`/`runuser` commands and the marker dir data.
- New `tests/ci/jenkins-agent-egress-test.py` (run unconditionally in `scripts/ci/validate-repository.sh` beside the other jenkins contract tests; mocks in `tests/ci/repo-validation-test.sh`): render the template with jinja2 from role defaults and dummy UIDs; check the Matrix by parsing the rendered rules; check the unit requires nftables; check the gate sits in `pre_tasks`. On Linux it also runs `sudo -n nft -c -f` on the rendered file and fails when `nft` is missing under `REPO_VALIDATION_REQUIRE_ALL=1`; `.github/workflows/repo-validation.yml` installs `nftables` when Ansible or Python checks apply as well as for test suites.
- BOM: a record-only `jenkins.pipeline_plugins` section (nothing deploys it) holding pins only for plugins not already pinned; reuse existing `plugin_upgrade.lock` pins (mailer, credentials-binding, ssh-credentials, plain-credentials, git, workflow-cps, workflow-scm-step). Add to `tests/ci/jenkins-peer-pipeline-test.py`: each step `Jenkinsfile-peer` uses maps to a plugin id pinned (version + sha256) in either place. Values (id, version, sha256; url `https://updates.jenkins.io/download/plugins/<id>/<version>/<id>.hpi`):
  - ansicolor 536.v13fa_b_860c267 695c029c078e91dd423a4f0b98bd4e24a60469826088e7855ad022fc1a134e92
  - durable-task 651.v1f5e074fc83f 859a62a5cb220d2d17a7a5bf4bfcf8e83c8bd721269be32b62441f65434ddb77
  - pipeline-input-step 540.v14b_100d754dd 3476f0cfc8219f6c76aa291be233a3468503024ffedd770091fcc1101dd1f357
  - pipeline-model-definition 2.2277.v00573e73ddf1 14ee188730c4d4ba83259af61f585036d5c34ed0b9dba46d3012be980f3512c2
  - pipeline-stage-step 322.vecffa_99f371c e4ed6438ff6073156bc4269d362129b34099a0da7f2abb279b2e39e7dc0a75ca
  - timestamper 1.30 b4d6589e7a169f06b26bc7e15bc37ef2fb3986dc20b502cb91c2a9918eaf980b
  - workflow-basic-steps 1098.v808b_fd7f8cf4 93449eb494658d065d097e8c54f707c98c9ce3e54da2fb98281b0a0487154eaf
  - workflow-durable-task-step 1464.v2d3f5c68f84c 002a2bc349f365120474fefb8abdf0cf8edcf377751202fde7be65108287e721
  - workflow-job 1602.v2a_70b_80a_2396 75cc771d3473b219d8a2629c97e1ec244750f5f8133fdde7a34018115c6fd12a
  - lockable-resources 1582.v54e3b_a_8eda_3a_ 125f3ca7d126c7b3fa20a465b9ed00b942d7e4a836130bb540f24c44e405018a (`installed_on_controller: false`)
  - git 5.10.1 eb562836855eb8e4155a03154002467051d287ab068b2853cfc1c3b86b669a69 (CT107 runs 5.10.1; `plugin_upgrade.lock` still says 5.8.1, a pre-existing drift left to the controller story)
  Already in `plugin_upgrade.lock` and matching CT107: credentials-binding, ssh-credentials, plain-credentials, mailer, workflow-cps, workflow-scm-step. The pin check prefers `pipeline_plugins` over `plugin_upgrade.lock` for the same id.
- Leave alone: `managed_plugins`, `plugin_upgrade.*`, `ci/agent-toolchain.lock.json` and agent.jar (already verified at install), `verify-boundaries.sh`, story 2's plan file.

## Tasks & Acceptance

**Execution:**
- [x] Role defaults, rules template, runtime tasks, unit -- ticket AC 1, 3.
- [x] Playbook pre_tasks gate and Verify probes; role-fixture mocks -- ticket AC 2, 4.
- [x] Egress contract test with `nft -c`, CI wiring -- ticket AC 2.
- [x] BOM `pipeline_plugins` and the pin check in the peer pipeline test -- ticket AC 5.

**Acceptance Criteria:**
- Given a PR touching only `ansible/roles/jenkins-agent/`, when repo-validation runs on Linux CI, then the egress contract test and its `nft -c` check run and pass.

## Implementation Notes

- The update gate reads unit state with `systemd` (status only), markers with `stat`, accounts with `getent`, and processes with `pgrep -u <uid>`; the process check compares against each unit's `MainPID`, so a stopped unit with any leftover process also refuses.
- The DNS assert parses `/etc/resolv.conf` with `regex_findall(..., multiline=True)`; an inline `(?m)` with doubled backslashes inside a folded scalar matched nothing under ansible-core 2.20.
- The rules load with `nft -f` in a task on every run (idempotent, replaces only this table), `changed_when` tied to the template result; a handler would run after the agent start task. The unit has `After=nftables.service` and the privileged `nft list table` check but no `Requires=`, so an agent start never runs the stock `flush ruleset` of `/etc/nftables.conf`.
- The peer pipeline pin check reads `ci/toolchain-bom.yml` with a small indentation reader so the always-run contract stays stdlib-only; every call in `Jenkinsfile-peer` must be in `STEP_PLUGINS`, so a new step fails until it is mapped and pinned.
- Extra check (2026-12-16, disposable `debian:bookworm-slim` container, `--privileged`, removed afterwards): installed `nftables iproute2 socat procps`; rendered the template from the role defaults with UIDs 1001/1002; `nft -c -f` passed and `nft -f` loaded the table. Users `iac-deploy` (1001) and `iac-apps` (1002) were created; a veth pair into netns `srv` held 192.168.1.107, 192.168.1.50, 192.168.1.105 and 140.82.112.3 with socat listeners on 8080, 3000, 2222, 8006, 22 and 443. Probes with `runuser -u <id> -- timeout 5 bash -c 'exec 3<>/dev/tcp/IP/PORT'`, all as expected (12/12):
  - `iac-deploy`: 192.168.1.107:8080 allowed, 192.168.1.50:8006 allowed, 192.168.1.107:3000 refused, 192.168.1.105:22 refused, 140.82.112.3:443 allowed, 140.82.112.3:22 refused.
  - `iac-apps`: 192.168.1.107:8080 allowed, 192.168.1.107:3000 allowed, 192.168.1.50:8006 refused, 192.168.1.105:443 refused, 140.82.112.3:443 allowed, 140.82.112.3:22 refused.
  - root reached 192.168.1.107:3000 and 140.82.112.3:22, so the refusals came from the rules; reloading the file left exactly one table. The egress contract test also passed there as root with `REPO_VALIDATION_REQUIRE_ALL=1` (8/8 including `nft -c`) and failed with nftables removed.

## Plan Change Log

- 2026-12-17 CI wiring: `jenkins-agent-egress-test.py` runs unconditionally in `validate-repository.sh`, but its prerequisites (jinja2, PyYAML, `nft` on Linux) are strict only when Ansible or Python checks apply, the same condition under which the workflow now installs `nftables`. Otherwise it reports NOT RUN for a missing prerequisite instead of failing, because the always-run path (and the `repo-validation-test.sh` step) runs on the setup-python interpreter without jinja2/PyYAML. In the strict case `validate-repository.sh` installs `requirements.txt` when jinja2/PyYAML are missing, as `validate-ansible.sh` already does.

## Review Triage Log

Pass 1 (quick lens, 2026-12-17): 9 findings — high 1, medium 4, low 2, false 1, maybe-false 1. Patch 6, defer 2, reject 1.

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `nft -f` runs only when the template changed; an interrupted run leaves old rules live and Verify only checks the table exists | medium | patch | rerun skips the load; `nft -f` of the file is idempotent (delete + recreate the table), so run it every time |
| 2 | `Requires=nftables.service` makes the first agent start run `/etc/nftables.conf` (stock `flush ruleset`) and ties agent restarts to nftables restarts | high | patch | systemd starts a required unit; restart propagates through `Requires=`; keep ordering and the privileged `ExecStartPre` check only |
| 3 | refused probes accept any non-zero rc, so a down Gitea or pve0 passes | medium | patch | the same target is never probed as allowed for the other identity |
| 4 | `validate-repository.sh` prints `status=passed` when the egress test reported NOT RUN | low | patch | one-line status fix |
| 5 | LAN hosts reachable on global IPv6 or via hairpin NAT are open on 443 | maybe-false | defer | depends on whether the LAN has global IPv6 or hairpin NAT; unverified, would be medium |
| 6 | bpg provider `ssh {}` blocks need SSH to Proxmox nodes, not declared for `iac-deploy` | medium | defer | `terraform/proxmox/provider.tf:7-49`; the Terraform stage is disabled until the shared backend, and which node addresses bpg uses must be checked then |
| 7 | transitive Declarative/Lockable Resources plugins are not pinned | low | reject | the ticket pins plugins the pipeline uses; pinning the full dependency closure adds a resolver for little gain |
| 8 | the update gate (pre_tasks) has no behavioural test; Matrix rows Update without confirmation, Busy agent, First install are only string-checked | medium | patch | Matrix audit requires a covering test that runs |
| 9 | no evidence of the ticket Extra check | false | patch (record) | the implementer loaded the rules in a disposable Debian 12 container and ran 12 probes; the result was not written into the plan |

## Design Notes

Output chain: `meta skuid { <deploy-uid>, <apps-uid> } jump agent_egress` (packets without a socket, such as IPv6 neighbour discovery, never enter it). `agent_egress`: `oif lo accept` → `ct state established,related accept` → per-UID declared targets accept → per-UID DNS to resolvers (udp+tcp 53) accept → private v4/v6 sets `reject` → `tcp dport 443 accept` → `reject`. Public ports other than 443 are refused because decision #21 lists only HTTPS, DNS and OCI SSH as open. CT110 is an unprivileged LXC with `nesting=1` (`terraform/proxmox/jenkins-agent.tf:19-20`); root in its own netns can load nftables, to be proven by the ticket's Extra check.

## Verification

**Commands:**
- `python3 tests/ci/jenkins-agent-egress-test.py` -- expected: pass
- `python3 tests/ci/jenkins-role-fixture-test.py` and `python3 tests/ci/jenkins-peer-pipeline-test.py` -- expected: pass (role-fixture's two known Mac-only failures excepted)
- `bash tests/ci/repo-validation-test.sh` -- expected: pass
- `cd ansible && ansible-playbook playbooks/deploy-jenkins-agent.yml --syntax-check && ansible-lint -c ../.ansible-lint playbooks/deploy-jenkins-agent.yml roles/jenkins-agent` -- expected: pass
- In a disposable Debian 12 container or netns: load the rendered rules, create two users with the dummy UIDs, probe one allowed and one refused target each (ticket Extra check).
