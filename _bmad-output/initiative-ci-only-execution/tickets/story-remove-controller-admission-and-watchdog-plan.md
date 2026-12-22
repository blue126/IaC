---
title: 'Remove the controller admission, watchdog and signed recovery gate'
type: 'refactor'
ticket: '5'
created: '2026-12-21'
status: 'built'
baseline_revision: 'afd795ea016e4e68f49a3a045934b6d14729aed5'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: [quick]
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The 2026-11-06 decision removed admission and watchdog; CT110 dropped its side in story 2, but CT107-side roles, scripts and tests remain, and the `jenkins` role still gates CasC writes on watchdog readiness, signed restore evidence and `/opt/jenkins-recovery` helpers that do not exist on CT107.

**Approach:** Delete the two roles, the scripts only they deploy, and the tests only for them; make the `jenkins` role's write path require an AD-9 authorization id and backup id only.

## Boundaries & Constraints

**Always:** Keep `scripts/jenkins/control.py` and `toolchain.py` (CT110's `jenkins-agent` role uses them) and their tests. Keep `config.yml`'s no-op convergence (unchanged CasC, override and pinned plugins skip the write path without any gate). Kept tests are not weakened.

**Never:** No change to `Jenkinsfile`, `Jenkinsfile-peer`, `ci/agent-jobs.yml`, `upgrade-jenkins.yml` or the role's upgrade/bootstrap tasks. No live writes; only a read-only `--check --diff`. AD-11 text stays.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Unchanged controller | CasC, override, plugins match | write path skipped, no gate vars needed | none |
| Change, no authorization | any of them differs; authorized false or ids empty | fails before any write, message names AD-9 authorization and verified backup | assert |
| Change, authorized | authorized true, authorization id and backup id set | write path runs; no watchdog/restore/helper requirement | none |

</frozen-after-approval>

## Code Map

Delete:
- `ansible/roles/jenkins-plan-gateway/`, `ansible/roles/jenkins-watchdog/`.
- `scripts/jenkins/controller-admission.py`, `watchdog.py`, `validate-materials.py`, `controller-maintenance.py`, `peer-preflight.py` (only the gateway role deploys it; no pipeline calls it).
- `tests/ci/jenkins-source-preflight-test.py`, `tests/ci/jenkins-controller-state-test.py` (only admission/preflight/maintenance/watchdog).

Edit:
- `ansible/roles/jenkins/tasks/config.yml`: drop "Inspect deployed recovery helper bytes" and "Require fresh gate when deployed recovery helper bytes differ"; rename the include task to "Apply controller configuration only with AD-9 authorization"; add `check_mode: false` to the read-only "Read installed core" command (L18) so `--check` with CasC on does not fail at the BOM compare.
- `ansible/roles/jenkins/tasks/config-write.yml`: first assert becomes `jenkins_controller_change_authorized | bool`, and each of `jenkins_controller_change_authorization_id`, `jenkins_controller_backup_id` `is string` and `| trim | length > 0`, fail_msg naming AD-9 authorization and a verified backup; delete the `/opt/jenkins-recovery` directory, copy and "Verify actual signed backup and recovery evidence" tasks. Rest unchanged.
- `ansible/roles/jenkins/defaults/main.yml`: drop `jenkins_controller_evidence_path`, `jenkins_controller_gate_policy_path`, `jenkins_controller_watchdog_ready`, `jenkins_controller_restore_tested_backup_ready`, `jenkins_controller_watchdog_bundle_sha256`, `jenkins_controller_restore_test_evidence_id`; add `jenkins_controller_backup_id: ""`; reword the gate comment. `tasks/main.yml` L2 comment: "AD-9 authorized gate".
- `ansible/inventory/host_vars/jenkins.yml` L5-6 comment: CasC stays off until the first controller restart has an AD-9 verified backup (drop watchdog).
- `ansible/tests/jenkins-peer-fixture.yml`: drop both roles (delete the file if nothing remains; then drop its callers).
- `tests/ci/jenkins-peer-test.py`: drop `maintenance`, `watchdog`, `preflight` loads; in `SignatureTests.setUp` drop the `maintenance.private_file` patch (L34-35); in `test_signature_and_expiry` replace the `'controller-maintenance'` purpose (L48) with another mismatched purpose; keep it, `test_world_readable_signing_key_rejected` and `test_complete_toolchain_hashes`; rewrite `test_clients_reject_http_redirects...` to exercise `control.NoRedirect` directly, keeping the "server sees only the first request" assert; delete the other maintenance/watchdog/preflight tests (gate, restore resources, backup links, allocation conflicts, PR agent target, network loss).
- `tests/ci/jenkins-peer-repair-test.py`: keep `ControlTests` and its fixture; delete `AdmissionTests`, `RetiredProfileTests`, `WatchdogTests`, `ConfigurationTests`, `EvidenceTests` and the admission/maintenance/watchdog/materials loads and patches.
- `tests/ci/jenkins-role-fixture-test.py`: delete the TLS gateway, gateway-trust and watchdog-binding tests; rewrite `test_converged_controller_rerun...`: unchanged → the write branch did not run (assert its task results are skipped, not just named); each drift (CasC bytes/mode, `10-casc.conf` bytes, plugin bytes, casc dir mode) refuses separately for authorized false, missing/blank authorization id, and missing/blank backup id, exiting non-zero with the AD-9 message and leaving the drifted file bytes and mode untouched; all three set → the fixture CasC file is rewritten. No helper files.
- `scripts/ci/validate-repository.sh` L148-154 and `tests/ci/repo-validation-test.sh` L483-489: drop the two deleted suites; `MOCK_FAIL_MATCH` → `jenkins-peer-repair-test.py`.
- `docs/reference/jenkins-peer-agent-delivery.md`: one dated line saying admission, watchdog, maintenance and preflight were removed on 2026-12-21; tables stay as history.

## Tasks & Acceptance

**Execution:**
- [ ] Deletions above -- remove dead components.
- [ ] `ansible/roles/jenkins/**`, host_vars -- AD-9 gate per Code Map.
- [ ] Tests and CI lists per Code Map -- keep coverage of kept code.
- [ ] Docs line.

**Acceptance Criteria:**
- Given the repo, when grepping (outside `_bmad-output`, `docs/planning`, `docs/learningnotes`) for `jenkins-plan-gateway|jenkins-watchdog|controller-admission|watchdog.py|validate-materials|controller-maintenance|peer-preflight|jenkins-recovery|watchdog_ready|restore_test`, then only the docs history line matches.
- Given the I/O matrix, when the rewritten role fixture test runs, then each row holds.

## Implementation Notes

- 2026-12-22: `peer-preflight.py` was first kept because PR #406 used it for LXC 121; #413 then reverted that design and returned the script to CT110 only, which already exists. After rebasing on main it is deleted as the Code Map planned. Its CLI and allocation tests go with it; the redirect test now exercises `control.NoRedirect` directly (codex plan review, finding on NoRedirect coverage). Rebase also took main's third identity (`iac-validate`) into the gate fixture.
- Webhook-Router disposition (story criterion 4): admission's only router check was `route-evidence` (build number, source SHA and binding, pipeline script digest, no workspace, no shell/secret binding, SUCCESS), signed for `controller-maintenance`'s executor-zero handoff. Both are removed; the handoff design retired with the 2026-11-06 decision. The router's job entry (`node: null`, its pipeline file) stays checked by `tests/ci/jenkins-agent-jobs-test.py`; nothing kept consumed the receipt.
- `ansible/tests/jenkins-peer-fixture.yml` deleted: it only syntax-checked the two removed roles and had no caller.
- Gate fixture test `test_controller_write_path_needs_ad9_authorization_and_backup_id` covers all three matrix rows: unchanged → include skipped and the AD-9 assert never runs; five drifts × seven refusals (authorized false; each id empty, blank, non-string) fail with the AD-9 message and leave the drifted bytes and mode untouched; all three set → the drifted CasC file is rewritten. It ran and passed.
- Verification (macOS): jenkins-peer 6, peer-repair 1, toolchain-unpack 5, role-fixture 6, agent-jobs 26, peer-pipeline 33, changed-files 10 tests OK; `repo-validation-test.sh` OK; syntax-check of deploy-jenkins, deploy-jenkins-agent, upgrade-jenkins OK; ansible-lint 32 files 0 failures.
- Live dry run 2026-12-22 from the Mac: `ansible-playbook playbooks/deploy-jenkins.yml --check --diff --limit jenkins` against CT107 → ok=12 changed=0 failed=0 skipped=23 (CT107 has `jenkins_manage_casc: false`, so this proves only the disabled branch).
## Plan Change Log

- 2026-12-21 pre-approval PAL review (codex, gpt-6.2-astra, rc 0): added the peer-test keep/fix details, NoRedirect coverage, per-condition gate tests with no-write proof, string/blank-id checks, `check_mode: false` on the core query, per-property router disposition in the story Notes, and per-suite verification commands. All nine findings verified against the source.

## Review Triage Log

Pass 1 (2026-12-22, lens `quick` via PAL clink: codex, requested model gpt-6.2-astra, return_code 0, no truncation, 632k input tokens): 5 findings — high 0, medium 1, low 2, false 2, maybe-false 0.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | Deleting `jenkins-source-preflight-test.py` dropped the only test of `peer-preflight.main()` (bare-host NetBox query, /24 and /32 refusals, malformed/paginated IPAM, signed report), though the script is kept | medium | patch | Real: the kept tests call only `get()`/`validate()`. Moved the test verbatim into `jenkins-peer-test.py` `PreflightCliTests` (own key and `private_file` patch for `control` and `preflight`); passes. |
| 2 | AC1's grep list includes `peer-preflight`, which now still matches | false | reject | The fix is to edit this plan's AC; the deviation and its reason (PR #406, CT121) are recorded in Implementation Notes. |
| 3 | Gate fixture never relies on role defaults for omitted ids, and only half the AD-9 message is asserted | low | patch | Fixture now loads the three gate inputs from `defaults/main.yml`; added refusals with nothing set and with only `authorized: true`; asserts the "id of a verified backup" part too. |
| 4 | `check_mode: false` on the core query has no test | low | patch | Fixture now runs the unchanged convergence once with `--check` and asserts success and a skipped write include. |
| 5 | Router disposition and dry-run result are in the plan, not the story Notes | false | reject | The build workflow forbids writing the ticket file; both are recorded in Implementation Notes and will go into the PR description. |
## Design Notes

Webhook-Router (decision 2026-11-06 L18): admission's only router check is `route-evidence`, a signed receipt (no workspace, no shell/secret binding, SUCCESS) consumed solely by `controller-maintenance` for the executor-zero handoff. Both go; the router's node-less definition stays checked by `tests/ci/jenkins-agent-jobs-test.py`, and R4's scheduling and cleanup evidence is gathered at the executor-zero step. Write the per-property disposition into the story's Notes (build number, source SHA and script digest, no workspace, no shell/secret binding, SUCCESS): each was only ever checked by admission `route-evidence` (`controller-admission.py` L296-307) for `controller-maintenance` L98-104, and retires with the executor-zero handoff design; nothing kept depends on it.

`jenkins_manage_casc` is false for CT107, so today's `deploy-jenkins.yml` never reaches `config.yml`; the `--check --diff` proves the rest of the playbook is unaffected.

## Verification

**Commands:**
- Each kept suite run separately: `python3 tests/ci/jenkins-peer-test.py`, `jenkins-peer-repair-test.py`, `jenkins-toolchain-unpack-test.py`, `jenkins-role-fixture-test.py`, `jenkins-agent-jobs-test.py`, `jenkins-peer-pipeline-test.py` -- pass (Linux-only cases NOT RUN on macOS).
- `bash tests/ci/repo-validation-test.sh` -- pass.
- `ansible-lint` and `--syntax-check` on `deploy-jenkins.yml`, `deploy-jenkins-agent.yml` -- pass.
- Mac: `ansible-playbook playbooks/deploy-jenkins.yml --check --diff` against CT107 with its real `jenkins_manage_casc: false` -- no failure; this proves only the disabled branch, the fixture covers the CasC branch. Result in the story's Notes via the PR.
