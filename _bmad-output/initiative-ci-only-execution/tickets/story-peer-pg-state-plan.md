---
title: 'Jenkinsfile-peer plans, applies and refreshes inventory on the pg state'
type: 'feature'
ticket: '6'
created: '2026-12-25'
status: 'built'
baseline_revision: 'efe177fb541436696f6a6b27e2ff0330e4a48b44'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-ci-only-execution/tickets/story-peer-pg-state.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `Jenkinsfile-peer` stops on a local backend, checks nothing about the state it would write, and refreshes inventory over SSH from CT107. It cannot take over `terraform/proxmox` safely.

**Approach:** Put the state, plan and inventory checks in one stdlib-only Python helper that the pipeline calls, so CI unit tests and the Docker check on the Mac exercise the code Jenkins runs. The pipeline keeps the credential bindings, approvals, lock and marker.

## Boundaries & Constraints

**Always:** Every requirement of ticket 6 holds. Anything missing, unreadable or unknown refuses. The pg password reaches Terraform only through `PGPASSWORD`; the connection string uses `sslmode=verify-full` with the committed `server.crt`. Raw plan JSON and state never reach the log.

**Never:** Change `terraform/proxmox`, `ci/tfstate-writers.yml`, `Jenkinsfile`, `scripts/refresh-terraform-state.sh`, `scripts/tf-oci.sh` or `ansible/inventory/terraform.yml`. Enable the job, contact the gateway or CT110, use real state or credentials. Select playbooks (ticket 8). Add a serial record, a plan manifest with expiry, a snapshot digest or a timed wait after an abort (user decision, 2026-12-25).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Repository today | registry `local`, CT107 writer | refused before any binding | names the failing field |
| Local state file | `terraform.tfstate` in the root | refused before any binding | names the file |
| Empty pg state | `state pull` returns serial 0, empty lineage, exit 0 | refused before the Proxmox credential | says state is empty |
| Lineage wrong | differs from the registry | same | prints both values |
| No change | plan exit 0 | no approval, no apply; inventory refreshed | — |
| Changes present | plan exit 2 (`-detailed-exitcode`), host check passed | plan digest recorded, approval requested | — |
| Plan error | any other exit code | build fails | never treated as no change |
| Host in plan | create, update, replace, delete, move, import or forget touching VMID 107/110 or their inventory hosts, by before or after values | refused before approval | lists addresses, cites AD-1 |
| Cannot judge | guest `vm_id` unknown or null, resource type the helper does not know, unparsable JSON, deferred changes | refused before approval | lists addresses |
| Plan changed or stale | digest differs, or the state moved since the plan | no apply | digest check, or Terraform's own stale-plan refusal |
| Apply fails | partial result in pg | no Ansible; the next build plans from pg | build fails |
| Build aborted during apply | `terraform` still running at cleanup | nothing deleted, marker stays | build fails |
| pg lost during apply | `errored.tfstate` left | moved to the private directory, 0600; marker stays | log gives path and recovery steps |
| Bad snapshot | empty, invalid, no hosts, wrong lineage | fails before the deploy approval | names the reason |

</frozen-after-approval>

## Code Map

- `Jenkinsfile-peer` -- the `Backend` to `Ansible Deploy` stages (steps 5–11) and the `finally` cleanup change. Markers, Source, Pipeline drift, Job list, process proof and lock stay.
- `tests/ci/jenkins-peer-pipeline-test.py` -- `peer_problems()` pins literal Terraform commands and maps credentials by `dir()`; `STEP_PLUGINS` must map any new step.
- `tests/ci/jenkins-agent-jobs-test.py` -- `test_parsers_read_the_repository_files` and several replacements pin `terraform: [proxmox-deploy]`.
- `ci/agent-jobs.yml` -- `credentials_by_stage` of `IaC-Homelab-Pipeline`.
- `scripts/tf-oci.sh` -- reference for the stdlib registry reader, `PG_SKIP_*` and the lineage check; not for the password, which it puts in `PG_CONN_STR`.
- `ansible/roles/tfstate-pg/{templates,files/server.crt}` -- schema, roles and grants to reuse in the Docker check.
- `cloud.terraform` inventory plugin -- runs `terraform show -json <state_file>` in `project_path`; it accepts absolute paths and any filename.
- `scripts/ci/validate-repository.sh:186`, `scripts/ci/classify-pr.sh:135` -- where always-run contracts and governance-sensitive paths are listed.
- `/var/lib/jenkins-agent/iac-deploy` -- writable by the agent service; pipeline cleanup covers only `tmp` and the workspace.

## Tasks & Acceptance

**Execution:**
- [x] `scripts/jenkins/peer-terraform.py` -- add the helper (subcommands in Design Notes) -- one tested implementation of every check
- [x] `Jenkinsfile-peer` -- call the helper; bind the writer alone for the state check, writer plus Proxmox for plan and for apply, reader for inventory; skip approval and apply when nothing changed; show SHA, plan digest, serial and counts, then snapshot serial and host count; rescue `errored.tfstate` first in `finally` and keep the marker if one existed or the rescue failed; extend cleanup and its proof to plan JSON, snapshot and backend metadata
- [x] `ci/agent-jobs.yml` -- list `tfstate-pg-proxmox-writer` under `terraform` and `tfstate-pg-reader` under a new `inventory` stage; job stays disabled
- [x] `tests/ci/jenkins-peer-terraform-test.py` -- unit-test every matrix row with a fake `terraform` on `PATH`, including rename, module move, VMID change, an ACL or import on `/vms/107`, and an inventory host whose name or address alone matches; assert every resource type in `terraform/proxmox` and its modules is known
- [x] `tests/ci/jenkins-peer-pipeline-test.py`, `tests/ci/jenkins-agent-jobs-test.py` -- update the contract, map credentials by stage, add negative cases for order, skipped checks, extra or missing bindings, marker retention, a helper exit code that is ignored, approval or apply not gated on `changes`, Ansible reachable after a failed apply, and `rescue` missing or after the deletions
- [x] `scripts/ci/validate-repository.sh`, `scripts/ci/classify-pr.sh` -- run the new test always; mark `scripts/jenkins/*` governance-sensitive
- [x] `tests/tfstate-pg/run-peer-check.sh` plus a fixture root -- the Mac Docker check: temporary Postgres 18.7 with a throwaway certificate and the role's SQL, Terraform 1.16.0 on Linux; the fixture has a registry entry with the same fields as `terraform/oci` but the values of requirement 1 and `backend "pg" {}`; not part of CI
- [x] `docs/architecture/cicd-architecture.md` -- describe the peer flow on pg and the recovery from `errored.tfstate`

**Acceptance Criteria:**
- Given the repository as merged, when the peer pipeline would run, then it stops at the registry check with no credential bound.
- Given the Docker check, when it runs on the Mac, then plan, apply, interrupted apply and continue, an aborted apply, a stale plan, inventory refresh, every refusal of requirements 1, 2 and 5, and a pg loss that leaves `errored.tfstate` all behave as specified, and no password appears in logs, arguments, plan or `.terraform`.
- Given the diff, when compared with `origin/main`, then no file under **Never** changed.

## Implementation Notes

- 2026-12-25, `tests/tfstate-pg/run-peer-check.sh` on the Mac: all 65 cases `PASS` (Postgres 18.7, Terraform 1.16.0, Python 3.11, linux/arm64, about 8 minutes). The containers sit on an internal Docker network. The committed lock file has no hash for linux/arm64, so the script extends its own copy.
- Plan JSON is never written to disk: the helper keeps it in memory. Cleanup and its proof still cover any `tfplan*`, any `*.tfstate` and `terraform/proxmox/.terraform`; the snapshot lies under `$RUN_ROOT`, inside the TMPDIR proof.
- `rescue` runs only once the source is checked out (`sourceReady`). Before that the helper does not exist and no Terraform can have started, so a failed fetch still cleans up and releases the marker as before.
- Stricter than the matrix: the `pg` backend block must be empty (an inline `conn_str` would bypass `verify-full`), `*.tf.json` in the root is refused, and plans with provider actions, `complete` or `applyable` not true are refused.
- Update, replace, delete, move and VMID change of container 107 and VM 110, and replacement of the ACL on `/vms/107`, run against real Terraform plan JSON: the script pushes these resources into its throwaway state and a local stub answers their reads. Each case also checks that Terraform planned the action it names. Guest replacement is triggered with `replace_triggered_by`.
- Import of a guest (VM or container) is covered only by unit tests; the Docker check imports an ACL from the stub.
- With Terraform 1.16.0 on pg, `state push` stores the pushed serial plus one, so the recovery steps and the check expect the saved serial plus one, not an equal serial.
- An ACL on `/` or `/vms` is not refused: the design matches `/vms/<id>` only.
- Not checked: Groovy syntax and sandbox approval of `Jenkinsfile-peer`, because no Jenkins or Groovy is available on the Mac.

## Plan Change Log

## Review Triage Log

### Pass 1 (2026-12-25, quick): high 0, medium 3, low 2, false 0, maybe-false 0

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `test_checks_out_of_order_fail` swaps with `@`, which already occurs in the pipeline | medium | patch | `Jenkinsfile-peer` cleanup uses `${WORKSPACE}@tmp`, so the case fails for another reason and would pass without the order check |
| 2 | Docker check never has a CI guest in the state | medium | patch | only VM and container creation is planned; update, replace, delete and move of a guest run on hand-written JSON only, but the acceptance criterion asks for every refusal of requirement 5 |
| 3 | Recovery step 5 asks for a manual plan without the Proxmox variables | medium | patch | the helper refuses without `TF_VARS`; let the next build's plan and approval do this check |
| 4 | `scripts/jenkins/*` as governance-sensitive is untested | low | patch | `repo-validation-test.sh` has cases for the neighbouring patterns only |
| 5 | AD-4 still says an approval stays valid within its expiry after a lock failure | low | patch | the build fails and the approval is never transferable; sentence corrected |

## Design Notes

Helper subcommands: `registry`, `state-check`, `plan`, `apply`, `inventory`, `rescue`.

- Contract with Groovy: exit 0 means the step passed (`plan` maps Terraform's 0 and 2 to exit 0 with `changes=no` or `yes`); any other exit code fails the build, and no call uses `returnStatus`. Only `rescue` is caught, because `finally` must go on. Results are `key=value` lines on stdout; reasons go to stderr. `plan` prints `changes`, `plan_sha256`, `serial`, `add`, `change`, `destroy`; `inventory` prints `serial`, `hosts`; `rescue` prints `errored=none|saved`. A missing or unexpected value stops the build.
- `apply` takes the digest Groovy kept from `plan` and refuses a different file.
- Host check, for every resource with an action, move, import or forget, on before and after values: guests by `vm_id`; `ansible_host` by name (`jenkins`, `jenkins-agent`) or address (192.168.1.107, 192.168.1.110), either one is enough; ACLs by `/vms/<id>` in `path`; imports also by `id`. Only these identifying fields are tested for unknown values; other computed attributes are normally unknown and do not matter. Types that cannot name a guest and pass: `terraform_data`, `proxmox_virtual_environment_file`, `proxmox_virtual_environment_download_file`, `proxmox_virtual_environment_role`. Any other type is refused. A guest without an explicit VMID is refused on purpose; the message says to set one.
- `rescue` refuses if any `terraform` process of this UID still runs. Otherwise it moves `errored.tfstate`, if present, to `/var/lib/jenkins-agent/iac-deploy/errored-state/` (0700, file 0600, build number in the name).
- Order in the outer `finally`: `rescue`; the existing deletions and proof, only if `rescue` succeeded; marker removal, only if the proof passed and `rescue` printed `errored=none`. In every other case the marker stays and the build fails. A killed agent never reaches `finally`: the file stays in the workspace and the marker protects it, so the recovery steps cover both places.
- Inventory: the snapshot and a generated `terraform.yml` with absolute paths go under `$RUN_ROOT`, outside the workspace. Ansible gets that file instead of `inventory/terraform.yml`.
- Probed on 2026-12-25 with Terraform 1.16.0 and Postgres 18.7: `PGUSER`/`PGPASSWORD` with a password-free `PG_CONN_STR` work, the password is not stored in the plan or `.terraform`, and an empty database makes `state pull` succeed with serial 0.

## Verification

**Commands:**
- `python3 tests/ci/jenkins-peer-terraform-test.py` -- expected: all pass
- `python3 tests/ci/jenkins-peer-pipeline-test.py && python3 tests/ci/jenkins-agent-jobs-test.py` -- expected: all pass
- `scripts/ci/validate-repository.sh` with the PR base and head -- expected: pass
- `tests/tfstate-pg/run-peer-check.sh` on the Mac -- expected: every case `PASS`; result recorded in Implementation Notes
