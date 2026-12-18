---
title: 'Remove the CT110 runner chain and run Jenkinsfile-peer as a standard agent pipeline'
type: 'refactor'
ticket: '2'
created: '2026-12-16'
status: 'built'
baseline_revision: '5aaf4e8153fe17b99950d9d7db3683ebec33fd94'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-ci-only-execution/tickets/story-ct110-standard-agent-flow.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** CT110 still carries the root runner chain (runner, admission client, job entry, job network, isolation probe, transaction) and `Jenkinsfile-peer` only drives `runner-client.py`. Decision 2026-11-06 #20 replaces this with a standard agent pipeline, and `ci/agent-jobs.yml` still lists HCP credentials.

**Approach:** Delete the agent-side runner chain and its tests. Rewrite the agent role and unit so the two identities run pipeline stages directly. Rewrite `Jenkinsfile-peer` as the standard flow under `lock('iac-global')` with markers and two approvals, kept disabled and failing closed while `terraform/proxmox` uses a local backend. Tighten the job-list contract and add a pipeline contract test.

## Boundaries & Constraints

**Always:** Two identities only, `iac-deploy` and `iac-apps`. The peer job stays `enabled: false`. The Terraform stage refuses before `terraform init` while `terraform/proxmox/versions.tf` declares `backend "local"`. Every `lock(...)` in any Jenkinsfile names the literal `iac-global`. Kept tests keep their assertions. Comments in English.

**Decision (2026-12-16, user):** The pipeline proves it is the file at the resolved SHA by comparing the `Jenkinsfile-peer` blob at `env.GIT_COMMIT` (the commit Jenkins loaded the script from, set because lightweight checkout is off) with the one at the resolved SHA; a missing `GIT_COMMIT` or any difference stops the build. No new plugin or script approval. A staged run must prove `GIT_COMMIT` is set before the job is enabled.

**Never:** Change `terraform/proxmox` backend, guard, or resource arguments (`jenkins-agent.tf` gets a comment change only; no import block). Change `Jenkinsfile` or Webhook-Router behavior. Touch the controller-side roles `jenkins`, `jenkins-plan-gateway`, `jenkins-watchdog` or the scripts `controller-admission.py`, `controller-maintenance.py`, `watchdog.py`, `validate-materials.py`, `peer-preflight.py`. Add nftables, marker hardening, a Mac update gate, or BOM plugin pins (story 3). Deploy, apply, or write to Jenkins.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Other identity busy | `iac-apps` marker present when `iac-deploy` starts | refuse before any credential binding | `error`, no own marker written |
| Marker dir unreadable | `test -r` fails on either identity's marker dir | treated as present | `error` |
| Local backend | `versions.tf` has `backend "local"` | Terraform stage stops before `init` with a message naming the shared backend | `error`, cleanup runs, marker cleared |
| Pipeline drift | running `Jenkinsfile-peer` differs from the file at the resolved `origin/main` SHA | stop before credentials | `error` |
| Cleanup unproven | a plan/tfvars file, `TMPDIR` entry, or a terraform/ansible process of this UID remains | marker stays, build fails | `error` |
| HCP credential in job list | `credentials_by_stage` lists `hcp-*` | CI fails | test failure |
| Wrong lock name | any Jenkinsfile with `lock('other')` | CI fails | test failure |

</frozen-after-approval>

## Code Map

Delete:
- `scripts/jenkins/{job-runner,runner-client,job-entry,job-network,isolation-probe,collect-handoff-evidence,transaction}.py`
- `ansible/roles/jenkins-agent/templates/{jenkins-job-runner.service,jenkins-job-runner.socket,jenkins-control.slice}.j2`
- `tests/ci/{jenkins-runner-boundary-test,jenkins-inventory-scope-test,jenkins-proc-root-test}.py` (only runner-chain code)

Edit:
- `ansible/roles/jenkins-agent/tasks/runtime.yml`: keep apt prerequisites (drop `nftables` only if unused: keep it, story 3 needs it), toolchain staging and install (`control.py`, `toolchain.py`, lock, BOM), groups, accounts, ID asserts, agent.jar, private dirs, secret dirs and connection secrets, unit template. Remove the TLS materials validation, the runner script copies, admission TLS/root identity, public keys, runner.json/trust.json, the activation policy assert, and the runner units task. Add a marker dir `/var/lib/jenkins-agent-markers` (root, 0755) with one subdir per identity (owner = identity, 0755). Replace notify target with a new handler.
- `ansible/roles/jenkins-agent/tasks/main.yml`: keep the authorization, configuration, secret, OS and uid_map asserts and account-conflict check. Remove the runner inspection, the `/var/lib/jenkins-agent-control` registry, the incomplete/pending/quarantine fence and the rescue. Include `runtime.yml`, then enable and start `jenkins-agent@<id>` when `jenkins_agent_activate`.
- `ansible/roles/jenkins-agent/handlers/main.yml`: `Restart Jenkins agents` restarts both services only when `jenkins_agent_activate` (story 3 adds the drain gate).
- `ansible/roles/jenkins-agent/defaults/main.yml`: drop `jenkins_agent_runner_config`, `jenkins_agent_wrapper_trust`, `jenkins_agent_client_certificates`, `jenkins_agent_root_certificates`, `jenkins_agent_public_keys`; add `jenkins_agent_marker_dir: /var/lib/jenkins-agent-markers`.
- `ansible/roles/jenkins-agent/templates/jenkins-agent.service.j2`: drop runner `After/Requires/BindsTo`, all `ConditionPathExists`, `IPAddressDeny/Allow`; `-Xmx256m`, `MemoryMax=1536M`; `ReadWritePaths` adds `{{ jenkins_agent_marker_dir }}/%i`. Keep the other hardening.
- `ansible/playbooks/deploy-jenkins-agent.yml` Verify: keep accounts, private dirs, service active/staged checks and agent.jar; drop runner unit/socket/readiness checks; add a check that both marker subdirs exist (owner/mode checks belong to story 3).
- `ansible/tests/jenkins-agent/verify-boundaries.sh`: drop the `quarantine.json` check (L20); `MemoryMax` (L11) follows the new unit value.
- `Jenkinsfile-peer`: rewrite (see Design Notes).
- `ci/agent-jobs.yml`: `IaC-Homelab-Pipeline` gets `lightweight_checkout: false`, `credentials_by_stage: {terraform: [proxmox-deploy], ansible: [ansible-vault-password, ansible-deploy-ssh]}`; drop `profile` from every job (admission concept). Other fields unchanged.
- `tests/ci/jenkins-agent-jobs-test.py`: parse nested lists under `credentials_by_stage`; fail on an `hcp-` credential, an `enabled` that is not a bare `true`/`false` (a quoted string fails), `enabled: true` on any job bound to `iac-deploy` or `iac-apps`, a `profile` key (delete the old profile assertions, ~L101, L132-140), and a missing `lightweight_checkout: false` on a job whose pipeline is `Jenkinsfile-peer`; keep node and pipeline checks (`node: null` stays legal); drop `PROFILES`. Negative cases on synthetic copies.
- New `tests/ci/jenkins-peer-pipeline-test.py`: text checks on `Jenkinsfile-peer` for each Design Notes rule and the I/O rows, plus the lock check over every `Jenkinsfile*` in the repo: any `lock(` call must name the literal `iac-global` (quote style or `resource:` form free; a variable fails), and `Jenkinsfile-peer` must call it; credential IDs bound in `Jenkinsfile-peer` equal the job's `credentials_by_stage`. Run it unconditionally in `scripts/ci/validate-repository.sh` next to L185; update `tests/ci/repo-validation-test.sh` mocks.
- `tests/ci/jenkins-peer-test.py`: drop the `job-runner` load (L24), `test_admission_binds_uid_scope_source_and_disabled_profile`, the three runner tests in `RunnerTests` (move its five kept tests to a new class); in `ClientLayoutTests` (L108-152) remove `job-runner`/`transaction` from the copy list (L111), their loads (L121), `trust.json` (L140) and the runner/transaction calls (L143-147), keeping only the preflight request (assert 1 request).
- `tests/ci/jenkins-peer-repair-test.py`: drop loads of job-runner, transaction, isolation-probe, job-entry; in `Fixture.setUp` drop `entry` from the L39 module list and the L40 `runner.REMOTING_READY` patch, KEEP the L41 `watchdog.REMOTING_READY` patch (watchdog tests would otherwise touch the real `/run`); before deleting `RunnerTests`, move its `control` tests (~L100-116) to a kept class; delete `RunnerTests`, `TransactionTests`, `IsolationTests`, the two runner/entry tests in `RetiredProfileTests`; in `test_execution_timeout...` drop the runner asserts; keep admission, watchdog, configuration and evidence tests; drop `FixtureContext` if unused.
- `tests/ci/jenkins-role-fixture-test.py`: drop the `transaction` load and `test_transaction_preapproval...`; adapt `test_actual_verify_tasks...` and `test_activation_and_existing_runtime...` to the new playbook and role (no runner units); in the TLS test drop the agent part and give the gateway part (L174-187) its own fixture instead of the deleted agent task and data; drop `test_role_rescue...` (rescue removed). Keep `validate-ansible.sh:70`.
- `scripts/ci/validate-repository.sh` L147-154 and `tests/ci/repo-validation-test.sh` L476-482: remove `jenkins-runner-boundary-test.py`; point `MOCK_FAIL_MATCH` at a kept suite.
- `terraform/proxmox/jenkins-agent.tf`: header comment only.

Leave alone: `watchdog.py` L309 and `jenkins-watchdog.service.j2` slice reference (controller story); watchdog tests asserting the runner restart.

## Tasks & Acceptance

**Execution:**
- [ ] Delete the runner-chain scripts, unit templates and three runner-only tests.
- [ ] `ansible/roles/jenkins-agent/*`, `deploy-jenkins-agent.yml`, `verify-boundaries.sh` -- strip runner, admission TLS and fences; add marker dirs; rewrite the unit -- ticket AC 1, 2.
- [ ] `Jenkinsfile-peer` -- standard flow -- ticket AC 3, 4.
- [ ] `ci/agent-jobs.yml`, `tests/ci/jenkins-agent-jobs-test.py` -- ticket AC 5.
- [ ] `tests/ci/jenkins-peer-pipeline-test.py` + CI wiring -- ticket AC 3, 4, 6 and the I/O matrix.
- [ ] Adapt mixed tests, CI lists, `jenkins-agent.tf` comment, doc notes -- ticket AC 7.

**Acceptance Criteria:**
- Given repo-validation, when run on Linux CI, then it passes with the kept suites unchanged in assertions.

## Implementation Notes

## Plan Change Log

## Review Triage Log

Pass 1 (quick lens, 2026-12-16): 5 findings — high 1, medium 3, low 1, false 0, maybe-false 0. All routed to patch.

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `secretFiles` check only looks at `${WORKSPACE}@tmp` while every `withCredentials` runs inside `dir(...)` | medium | patch | credentials-binding writes to the temp dir beside the step's current FilePath, i.e. `terraform/proxmox@tmp` and `ansible@tmp`; the check never sees them |
| 2+3 | process check exempts by `JENKINS_SERVER_COOKIE`, which durable-task derives from the workspace path and does not set on the wrapper/heartbeat | high | patch | same cookie for every step at the workspace root, so leftovers pass; the wrapper and heartbeat carry the placeholder cookie, so cleanup flags itself and the marker never clears. One root cause: identifying the step by cookie |
| 4 | inventory state copy `terraform/proxmox/terraform.tfstate` not removed in cleanup | low | patch | `scripts/refresh-terraform-state.sh` `copy_to` writes it into the workspace; one-line removal and check |
| 5 | job-list parser silently skips unrecognised lines under `credentials_by_stage` (inline map, scalar, quoted key, odd indent) | medium | patch | the HCP check never sees those credentials; fix is to refuse unrecognised lines |

## Design Notes

`Jenkinsfile-peer` (declarative; `agent { label 'iac-deploy' }` at top level):
- `options`: `skipDefaultCheckout(true)`, `disableConcurrentBuilds()`, `disableResume()`, `disableRestartFromStage()`, keep the existing `buildDiscarder(logRotator(numToKeepStr: '10'))`, `timestamps()`, `ansiColor('xterm')`; no top-level `timeout`.
- One stage: `steps { script { lock('iac-global') { try { ... } finally { cleanup } } } }`.
- Environment for every `sh`: `PATH=/opt/jenkins-toolchain/bin:/usr/bin:/bin`, `TF_CLI_CONFIG_FILE=/opt/jenkins-toolchain/terraform.rc`, `TF_IN_AUTOMATION=1`, `CHECKPOINT_DISABLE=1`, `ANSIBLE_COLLECTIONS_PATH=/opt/jenkins-toolchain/collections` (same wiring the deleted `transaction.py` L187 used).
- Inside the lock, in order:
  1. Marker check: both `$MARKERS/iac-deploy` and `$MARKERS/iac-apps` readable and traversable and without `in-progress`; then write own marker (with build URL). Only this build's marker is ever removed.
  2. Source: in an emptied workspace `git init`, `git fetch --no-tags https://github.com/blue126/IaC.git refs/heads/main`, `SHA=$(git rev-parse FETCH_HEAD)`, `git checkout --detach "$SHA"`.
  3. Drift check (frozen decision): `git fetch` the `GIT_COMMIT` object, then `git diff --quiet "$GIT_COMMIT" "$SHA" -- Jenkinsfile-peer`; else stop.
  4. Job list check: `ci/agent-jobs.yml` at SHA records `lightweight_checkout: false` for this job.
  5. Local-backend refusal: `grep -q 'backend "local"' terraform/proxmox/versions.tf` → `error` before any credential binding or `init`.
  6. In `dir('terraform/proxmox')`: `withCredentials` (`proxmox-deploy`, file → `TF_VARS`) `terraform init -input=false -lockfile=readonly` and `terraform plan -input=false -lock-timeout=5m -var-file="$TF_VARS" -out=tfplan`; block closes.
  7. `timeout(time: 60, unit: 'MINUTES') { input message: ..., submitter: 'iac-approvers' }`.
  8. In `dir('terraform/proxmox')`: `withCredentials` apply (a saved plan needs no var-file) `terraform apply -input=false -lock-timeout=5m tfplan`; block closes.
  9. `./scripts/refresh-terraform-state.sh proxmox` (unchanged; switching it off SSH belongs to the pg story).
  10. Second `timeout(time: 60, unit: 'MINUTES') { input message: ..., submitter: 'iac-approvers' }`.
  11. In `dir('ansible')`: `withCredentials` (`ansible-vault-password` string, the existing controller credential type, written to a 0600 file under `$TMPDIR` used as `ANSIBLE_VAULT_PASSWORD_FILE` and removed when the block ends; `ansible-deploy-ssh` key → `ANSIBLE_PRIVATE_KEY_FILE`), with `ANSIBLE_SSH_ARGS` set to the `ansible.cfg` args minus `ControlMaster`/`ControlPersist` so no SSH master outlives the step: `ansible-playbook -i inventory/groups.yml -i inventory/terraform.yml -i inventory/oci/hosts.yml playbooks/deploy-n8n.yml`, then the same with `--tags verify`.
- `finally` (cleanup proof): remove `tfplan`, `*.auto.tfvars`, vault/key files; empty `$TMPDIR` including hidden files; `${WORKSPACE}@tmp/secretFiles` empty; no process of this UID remains other than the agent JVM and the cleanup step's own process tree. Only then remove the own marker; otherwise keep it and `error`.

## Verification

**Commands:**
- `python3 tests/ci/jenkins-peer-pipeline-test.py` -- expected: pass
- `python3 tests/ci/jenkins-agent-jobs-test.py` -- expected: pass
- `for t in tests/ci/jenkins-{peer,peer-repair,role-fixture,controller-state,toolchain-unpack,source-preflight}-test.py; do python3 "$t"; done` -- expected: pass
- `bash tests/ci/repo-validation-test.sh` -- expected: pass
- `cd ansible && ansible-playbook playbooks/deploy-jenkins-agent.yml --syntax-check && ansible-lint roles/jenkins-agent playbooks/deploy-jenkins-agent.yml` -- expected: pass
- `terraform fmt -check terraform/proxmox` -- expected: pass
