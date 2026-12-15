---
title: 'Remove the read-only plan path and the iac-plan identity'
type: 'chore'
ticket: '1'
created: '2026-12-15'
status: 'built'
baseline_revision: '42d6c6b8d4029485e41066ebb7eca34fa59f380f'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 1
context:
  - '{project-root}/_bmad-output/initiative-ci-only-execution/tickets/story-remove-read-only-plan-path.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The never-enabled read-only plan job, the `iac-plan` identity and the HCP plan-snapshot/source-projection code still live in the repo. HCP is suspended (2026-12-09), so the path cannot run, and decision 2026-11-06 items 16/19 drop it.

**Approach:** Delete the plan-only files. Strip the `plan` profile, `iac-plan` and plan-snapshot hooks from the surviving runner/admission/watchdog code, Ansible roles and playbooks. Shrink every identity set to `iac-deploy` + `iac-apps`. Delete or rewrite only plan-specific tests.

## Boundaries & Constraints

**Always:** Every identity set is exactly `{iac-deploy, iac-apps}`. Admission, job-entry and runner explicitly refuse a mapped job whose profile name is outside the surviving set, and an unmapped job, with `Refused` (never `KeyError`); none exists today, so this check is added, not relaxed. A disabled retired profile left in a deployed policy must not stop admission from starting. Non-plan test cases keep their assertions. Code comments stay in English.

**Never:**
- Change behavior of `Jenkinsfile`, `Jenkinsfile-peer`, Webhook-Router, or the deploy/apps-publish/apps-validation profiles.
- Remove runner, admission, watchdog or isolation-probe as a whole.
- Rename the `jenkins-plan-gateway` role.
- Touch the encrypted vault, or deploy, apply or write to Jenkins.
- Relax any check to make a test pass.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Unknown job | request for a job not in the fixed map (e.g. deleted IaC-ReadOnly-Plan) | refused | `Refused` |
| Plan profile on a mapped job | enabled profile named `plan` with a valid surviving identity | refused before isolation/secrets | `Refused` |
| Disabled retired profile | policy still lists a disabled `plan` profile | admission starts; that job is refused | `Refused` on use |
| Third identity | client/node list with `iac-plan` | refused by count/set checks | assert/`Refused` |
| Deploy request | profile `deploy` on iac-deploy | unchanged behavior | unchanged |

</frozen-after-approval>

## Code Map

Delete: `Jenkinsfile-plan`; `scripts/jenkins/{plan-snapshot,plan-task,plan-gateway,proxmox-projection,update-projection-policy}.py`; `ci/proxmox-plan-policy.json`; `ci/agent-provider-schema.json` (plan-only users); `ansible/roles/jenkins-plan-gateway/templates/jenkins-plan-gateway.service.j2`; `tests/ci/jenkins-peer-provider-test.py` (entirely plan, in no CI list).

Edit:
- `scripts/jenkins/controller-admission.py`:
  - add an explicit profile-name allowlist: in `__init__` (~L89) only for enabled profiles (same loop as the existing checks) `{router, deploy, apps-publish, apps-validation}`; in `admit` (~L152) and in the `approval` op (L347, so it raises `Refused`, not `KeyError`) `{deploy, apps-publish, apps-validation}`; else `Refused('unknown execution profile')`. `router` stays usable for `route-evidence` only;
  - drop `iac-plan` in L93;
  - drop the `plan_operators` check at L106 and its only input: the Groovy `manual` lookup and `manual_user` field (L63-64). Keep the `InputSubmittedAction` approver collection;
  - L155 becomes `{'apps-validation'}`;
  - drop the plan branch at L172-184 (keep `source_archive.rename`);
  - drop `import tarfile` if it becomes unused;
  - drop `projection_directory` (L256-262);
  - in `remove_run_files`, drop only `'-snapshot.json'` from the L266 suffix list and the `-projection` block at L268-271; KEEP the `.tar` and `-source.tar` cleanup (deploy/apps runs need it);
  - drop the `finalize` op (L338-342);
  - drop `'plan'` in L347.

  Webhook-Router `route-evidence` (L315-327, guard L314) stays.
- `scripts/jenkins/job-runner.py`:
  - after signature verification (~L34-40), refuse an admission whose job is not in the profile map, and a profile name outside `{deploy, apps-publish, apps-validation}`, with `Refused` (no `KeyError` from indexing first);
  - L31 `IDENTITIES`;
  - L43-44 iac-plan rule;
  - `prepare_plan_ca` (L178-183) and its call at L299;
  - L388-392 finalize block.
- `scripts/jenkins/job-entry.py`: drop `'plan'` from `fixed` at L28; check the bound profile against `fixed` BEFORE the isolation probe and the secrets wait (L15-26), raising `Refused`.
- `scripts/jenkins/isolation-probe.py`: drop the plan block (L68-79); at L82 remove only `iac-plan` from the set, keeping both refusal conditions (unknown user and remoting canary).
- `scripts/jenkins/runner-client.py`: identity set at L30.
- `scripts/jenkins/watchdog.py`: identity lists at L25, 170, 229, 303, 305, 316 and 323.
- `scripts/jenkins/controller-maintenance.py`:
  - L27: drop `IaC-ReadOnly-Plan` from `EXPECTED_JOBS`;
  - L117: drop the iac-plan arm;
  - L448: Groovy node list;
  - keep `normal_plan` (L119). It means the deploy pipeline's normal plan in the handoff evidence.
- `scripts/jenkins/collect-handoff-evidence.py`: L10 `JOBS`.
- `scripts/jenkins/validate-materials.py`:
  - gateway kind (L59-64): exactly one policy, `[admission]=data['policies']`, keeping both the absolute-path check (L63) and the TLS check (L64); refuse any binding under the retired `/etc/jenkins-plan-gateway/` directory. Do NOT restrict bindings to admission's TLS paths: `jenkins_plan_gateway_secret_files` also carries admission's signing key, input digest key and Jenkins API credential;
  - L52: two client identities, refusal text says two;
  - L58: no `broker-ca.pem`.
- `ci/agent-jobs.yml`: drop the L8-18 entry.
- `ansible/roles/jenkins-plan-gateway/`:
  - in `tasks/main.yml`, drop gateway-only tasks: L33-40, L42-54, L56-62, L82-89, L126-132;
  - drop L6-7 from the L2-9 assert;
  - L20: `policies` becomes `[jenkins_admission_policy | combine({'ca': ...server_ca})]` (one item);
  - L31 dirs: drop `/etc/jenkins-plan-gateway` and `/var/lib/jenkins-plan-gateway`, keep `/opt/jenkins-plan-gateway`;
  - L80 copy loop becomes `[control.py, controller-admission.py, peer-preflight.py]`: `control.py` moves here from the deleted L33-40 (admission imports it). Drop `toolchain.py` only after checking that neither `controller-admission.py` nor `peer-preflight.py` imports or loads it (at baseline `peer-preflight.py` does not; admission loads it only in the deleted plan branch);
  - in `defaults/main.yml`, drop L4-8;
  - keep the admission template.
- `ansible/roles/jenkins/`:
  - `defaults/main.yml`: drop the iac-plan node (L26-30);
  - `tasks/config.yml:6` and `tasks/config-write.yml:59`: two-name lists.
- `ansible/roles/jenkins-agent/`:
  - `defaults/main.yml`: L11 `jenkins_agent_plan_secret`, L15-16 instance;
  - `tasks/main.yml`: L18-24 list, count and wording; L158;
  - `tasks/runtime.yml`: drop `plan-task.py` at L30; L109-113 count; L269 list;
  - `templates/jenkins-job-runner.service.j2`: L5 and L23.
- `ansible/inventory/host_vars/jenkins-agent.yml:4`: drop `jenkins_agent_plan_secret`.
- `ansible/playbooks/deploy-jenkins.yml`: L66 and L91-93.
- `ansible/playbooks/deploy-jenkins-agent.yml`: L20, L34-37, L43, L63; delete the iac-plan boundary task at L150-160.
- `ansible/tests/jenkins-agent/verify-boundaries.sh`: L5 and L12.
- Tests:
  - `tests/ci/jenkins-peer-test.py`:
    - drop the `projection`/`gateway`/`snapshot` loads;
    - `SignatureTests`: delete the snapshot tests and rewrite the admission test to use deploy;
    - delete `ProjectionTests` and `BrokerTests`;
    - `ClientLayoutTests`: drop `plan-snapshot`;
    - drop `--project-native`.
  - `tests/ci/jenkins-peer-repair-test.py`:
    - `execute_fixture`: drop the plan branches;
    - delete `test_plan_ca_staging...` (~L91-111) and `test_plan_command_uses_root_projected_broker_ca...` (L125-143, loads `plan-task`);
    - KEEP `mutation=='plan'` at L515 (deploy `approved.tfplan` tamper case);
    - cleanup tests (~L235-261 and the archive-retention test ~L320-330): use deploy; remove only snapshot/projection setup and expectations; keep proving active archives survive collection, completion removes `.tar`/`-source.tar`, and expiry reclaims the run;
    - concurrent-reservation test (~L162-184) and unit-state cleanup test: switch the profile to `deploy`, keeping the one-winner and unit-state assertions;
    - runner resume/quarantine call counts (~L235, L660-661): two identities;
    - drop the plan half of the failed-sign test, keeping its final unrelated-files-survive assertion;
    - add: a mapped `plan` profile with a valid surviving identity is refused by admission, runner and job-entry with `Refused`;
    - Watchdog: two names, call count 2;
    - evidence: node map.
  - `tests/ci/jenkins-role-fixture-test.py`:
    - identity lists at L78, 104, 163 and 232; the mock `id` script default at L72; the systemctl unit list at L151; the iac-plan node in `variables` at L272;
    - drop the iac-plan-only assertion at L83 and the `shell=next(...)` lookup at L76 (its task is deleted); in the staged/active test (L87) end the slice at the task that now follows the deleted one; keep forbidden-group checks for both identities;
    - first-activation fixture (~L232-241): expect four service calls, not five;
    - agent-kind fixture (L163-176): remove only the broker CA data and its two mutations; keep client identity, key, role and filename cases;
    - gateway-kind fixture (L177-185) and the role TLS test (L187-196): send one admission policy; keep the client-cert-as-server rejection, separate server/client trust, and relative-path rejection; add a stray-binding rejection case using a neutral file name under `/etc/jenkins-plan-gateway/` (e.g. `retired.pem`, never `broker-ca`), plus a positive case for another controller binding (e.g. `/etc/jenkins-control/signing.key`).
  - `tests/ci/jenkins-controller-state-test.py:60`: node list.
- `docs/reference/jenkins-peer-agent-delivery.md`: L22, 23, 27, 30, 61, 79, 87, 89 and 96; L26 says two staged entries and four jobs; L3 notes that the broker/projection Read path described there was removed on 2026-12-15.
- New `tests/ci/jenkins-agent-jobs-test.py` (story requirement 1, And): for every job in `ci/agent-jobs.yml`, a `pipeline` must be an existing repo file, a non-null `node` must be a node name in `ansible/roles/jenkins/defaults/main.yml` `jenkins_casc_nodes` and equal `unix_user`, and a `profile` must be one of `deploy`, `apps-publish`, `apps-validation`; include negative cases on synthetic copies (missing pipeline, unknown node, unknown profile). Run it unconditionally in `scripts/ci/validate-repository.sh` next to the t7910 contract tests (~L178-184), with a status echo line; update `tests/ci/repo-validation-test.sh` if its mocks enumerate those commands.

Leave alone:
- `transaction.py`;
- `docs/learningnotes/2026-08-30-*` (historical);
- `ansible/tests/jenkins-peer-fixture.yml` (role name unchanged);
- CI scripts (they use globs or lists with no deleted file).

## Tasks & Acceptance

**Execution:**
- [ ] Delete the plan-only files listed above. They are the plan path's code, policy and test.
- [ ] `scripts/jenkins/*.py` (Code Map) -- strip the plan profile, iac-plan and snapshot hooks -- surviving control code stops referencing deleted modules.
- [ ] `ci/agent-jobs.yml`, `ansible/roles/{jenkins,jenkins-agent,jenkins-plan-gateway}`, host_vars, both playbooks, `verify-boundaries.sh` -- two identities, no plan gateway service -- AC 1-4.
- [ ] `tests/ci/jenkins-{peer,peer-repair,role-fixture,controller-state}-test.py` -- delete plan-only cases and adapt mixed ones; add the refusal tests -- I/O matrix.
- [ ] `docs/reference/jenkins-peer-agent-delivery.md` -- drop plan rows and fix counts.

**Acceptance Criteria:**
1. Given the repo, when checking every path on the Delete list, then none is tracked.
5. Given `ci/agent-jobs.yml`, when a job references a missing pipeline file, an unknown node or an unknown profile, then repo-validation fails; the current file passes.
2. Given the repo, when grepping for `iac-plan|IaC-ReadOnly-Plan|plan-snapshot|plan-task|proxmox-projection|plan-gateway\.py|plan_operators|agent-provider-schema|prepare_plan_ca|broker-ca|jenkins_agent_plan_secret`, then only `_bmad-output/`, `docs/learningnotes/` and the role directory name (`jenkins-plan-gateway`) match.
3. Given the I/O matrix, when the new refusal tests run, then each case raises `Refused`, and a third identity is refused by the existing count/set checks.
4. Given the change, when repo-validation runs on Linux CI, then it passes; on macOS the per-test failure set is a subset of the baseline's.

## Implementation Notes

- Implemented by a fresh subagent from this plan; 39 files, +184/-5764 against the baseline.
- Outside the Code Map: `tests/ci/jenkins-runner-boundary-test.py` per-identity stop count 3 -> 2; doc `--project-native` command (L89) removed.
- The refusal tests use neutral names (`iac-retired`, `Retired-Plan-Job`) so AC2's grep stays clean; they exercise the same checks.
- Correction after the hand-back: the gateway binding rule first refused every binding outside admission's four TLS paths. `jenkins_plan_gateway_secret_files` also delivers admission's signing key, input digest key and Jenkins API credential (role task "Deploy Vault-backed controller service bindings"), so the next deploy would have failed. Narrowed it to refuse bindings under the retired `/etc/jenkins-plan-gateway/`, and added a positive case for another controller binding.
- Matrix audit: `RetiredProfileTests` (5 tests: unknown job, plan profile at admission/approval/runner/job-entry, disabled retired profile at startup) ran and passed; third identity covered by the startup test and the agent-kind fixture.
- macOS results: failing tests at HEAD are a subset of the baseline's (Linux-only `/proc`, `SO_PEERCRED`, `/usr/bin/python3` 3.9, a socket timeout). The gateway role TLS test passed in a scratch copy using the venv interpreter.

## Plan Change Log

- Iteration 1 (2026-12-15), from quick review: the story's requirement 1 "And" (CI fails when a job list entry references a missing pipeline, node or profile) had no task or AC; the Code Map's gateway binding rule was the deploy-breaking strict form; the doc's L26/L3 stayed stale; a stray-binding fixture reintroduced `broker-ca`, breaking AC2. Amended: the new agent-jobs contract test and AC 5, the corrected binding rule, doc L26/L3/L89, neutral fixture names. Known-bad states avoided: AC2 grep hit in tests; refusing admission's own secret bindings; a story criterion silently dropped. KEEP: everything else in `story-remove-read-only-plan-path-keep-iter1.patch` (beside this plan; `git apply` it first as the starting point): the deletions, admission/runner/job-entry refusal ordering and allowlists, `RetiredProfileTests`, identity reductions, role edits (`control.py` in the admission copy loop, `toolchain.py` dropped), test adaptations including `jenkins-runner-boundary-test.py`, and the doc edits. Then apply only the amendments above.

## Review Triage Log

Pass 1 (quick lens): high 0, medium 2, low 2, false 0, maybe-false 0.
| Finding | Verdict | Route | Evidence |
|---|---|---|---|
| AC2: `broker-ca` in role-fixture stray-binding cases (L184, L197) | low | bad_plan (moot by loopback; folded into plan) | grep confirms two hits; added by my post-hand-back fix |
| Story R1 "And": no CI check that job-list entries reference existing pipeline/node/profile | medium | bad_plan | no consumer of `ci/agent-jobs.yml` in tests/scripts/.github at baseline or HEAD; plan omitted it |
| Doc L26 "三个 staged 入口 / 五 job", L3 broker Read path not marked removed | low | bad_plan (moot; folded into plan) | L26 read; jobs now 4 per `EXPECTED_JOBS` |
| Code Map binding rule contradicts code | medium | bad_plan | Code Map stated the strict rule that would refuse admission's signing/digest/API bindings |

Pass 2 (quick lens, after loopback 1): high 0, medium 0, low 3, false 0, maybe-false 0.
| Finding | Verdict | Route | Evidence |
|---|---|---|---|
| `collect-handoff-evidence.py:14` refusal text says five jobs, `JOBS` has four | low | patch | L10/L14 read |
| agent-jobs test: node-bound job with no `profile` key passes | low | patch | check guarded by `"profile" in job` (L80) |
| agent-jobs test: absolute or `..` pipeline path outside the repo passes | low | patch | `(root / pipeline).is_file()` at L72; pathlib absolute join replaces root |

## Design Notes

Plan review 2026-12-15 (PAL clink, agy, gemini-4-carbon-medium, rc 0, 383 s; first attempt timed out at 900 s): 2 high, 4 medium, 2 low, all verified against the code and folded into the Code Map. High: `control.py` is only copied by the gateway task; admission/runner had no profile-name allowlist.

Plan review round 2 (PAL clink, codex, gpt-6.2-astra high, rc 0, 151 s, inputs staged in the run's inputs/default; first call had empty inputs and did not review): 2 high, 7 medium, 4 low, verified and folded in. High: isolation-probe L82 keeps both checks; the startup allowlist applies only to enabled profiles so a disabled retired profile in the deployed policy cannot stop admission.


The role keeps the name `jenkins-plan-gateway`, even though it now deploys only admission. A rename touches the fixture, test paths and live unit paths (`/opt/jenkins-plan-gateway/`), so it belongs with the later runner/admission removal story.

## Verification

**Commands:**
- With `<main>/.venv`, run every `tests/ci/*-test.py` at the baseline revision and at HEAD, recording each suite's exit status and failing test names -- expected: HEAD's failing test names are a subset of the baseline's (plan-only tests removed), all others OK.
- `bash tests/ci/repo-validation-test.sh` -- expected: PASS.
- `cd ansible && ansible-playbook playbooks/deploy-jenkins.yml playbooks/deploy-jenkins-agent.yml --syntax-check` and `ansible-lint playbooks roles` -- expected: clean.
- Push branch; GitHub repo-validation green (Linux).
