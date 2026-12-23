---
title: 'Gitea address consistency contract test'
type: 'chore'
ticket: ''
created: '2026-12-23'
status: 'built'
baseline_revision: 'ec393d89ae74339359ddae1a8f6f673c70d3b99d'
route: 'oneshot'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The Gitea LAN address `192.168.1.119` is a literal in about 18 places across Jenkinsfiles, Ansible templates, defaults and playbooks (the non-blocking PR #433 review finding `jenkins-yaml-j2-hardcoded-gitea-ip`), with nothing tying them to the one declaration in `terraform/proxmox/gitea.tf`; a future move could leave some behind unnoticed.

**Approach:** Option A chosen by the user: keep every literal (Jenkinsfile source URLs and CT110 egress allowlists are deliberately literal security contracts), declare `terraform/proxmox/gitea.tf` the single source, and add an always-run offline contract test that pins every consumer to it, in the style of `tests/ci/t7910-engine-contract-test.py`. No consumer file changes, no rendered-output change, no deployment.

</frozen-after-approval>

## Tasks & Acceptance

**Execution:**
- [x] `tests/ci/gitea-address-consistency-test.py` -- new unittest: read the IP from `gitea.tf` (`ip_address` without prefix length must equal `ansible_host`); assert an explicit registry of consumer files contains it exactly the registered number of times; scan tracked files under `ansible/ ci/ scripts/ terraform/ homeassistant/` and root `Jenkinsfile*` so that every file containing the IP is registered; `ci/agent-jobs.yml` is excluded as historical evidence. Failure messages list every file to update.
- [x] `scripts/ci/validate-repository.sh` -- run it in the always-run block (a change to `gitea.tf` alone must be checked).
- [x] `tests/ci/repo-validation-test.sh` -- assert the validator executes it and propagates its failure, like the peer-pipeline suite.

**Acceptance Criteria:**
- Given origin/main, when the test runs, then it passes and the validator suite passes.
- Given `gitea.tf` changed to another IP only, when the test runs, then it fails naming every unchanged consumer.
- Given a partially updated consumer, or a new file in scope containing the IP, when the test runs, then it fails naming that file.

## Implementation Notes

Oneshot: about 100 lines in three files, test-only, mirrors `tests/ci/t7910-engine-contract-test.py`.

- Dropped the planned port-shape scan (`IP:3000|2222`, `{ip:…, port: 3000}`): port 3000 is also used by caddy, homepage, mcp-gateway and bookorbit (10 false positives on main), and even `IP:3000/<org>/<repo>` matches bookorbit's `127.0.0.1:3000/api/v1/health`. Drift is still caught by exact counts: once `gitea.tf` changes, every unchanged or partially changed consumer fails. A new file that hard-codes a wrong Gitea IP is not caught; accepted.
- Occurrences are bounded: no digit or dot before, no digit or dot-digit after, so `192.168.1.119` does not match inside `192.168.1.1190` or `192.168.1.119.5`, but a trailing sentence dot still counts.
- Verified: test OK on `ec393d8`; `tests/ci/repo-validation-test.sh` exit 0 with the checkout `.venv` (system Python fails its own pip step under PEP 668, unrelated); in a scratch worktree, changing `gitea.tf` to `.120` listed all 8 consumers, a `Jenkinsfile-oink-doc-publisher` drifted to `.120` and an unregistered `ansible/new.yml` each failed.

## Verification

**Commands:**
- `python3 tests/ci/gitea-address-consistency-test.py` -- expected: OK
- `tests/ci/repo-validation-test.sh` -- expected: exit 0
- mutate `gitea.tf` IP in a scratch copy and rerun -- expected: failure listing consumers

## Review Triage Log

Quick lens (native `general` subagent; the `code-reviewer` agent's pinned model `openai/gpt-5.3-codex` was unavailable): 2 findings — 1 low patched, 1 low rejected.

- low, patched — right-hand boundary `(?!\d)` let `192.168.1.119.5` count and disagreed with the notes; changed to `(?!\.?\d)`, notes aligned, test OK on main.
- low, rejected — `tests/` is outside the scan. Those files are assertions on rendered output, not consumers; after a move each fails on its own (peer-pipeline asserts the `Jenkinsfile-peer` literal, egress compares defaults with the nft fixtures, the role-fixture stub rejects probes to the new address, failing verify). Registering them with counts would make every test edit touch this registry for only a clearer message.
