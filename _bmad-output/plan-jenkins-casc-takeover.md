---
title: 'Let JCasC manage the Jenkins controller on CT107'
type: 'feature'
ticket: ''
created: '2026-12-22'
status: 'built'
baseline_revision: 'd862a9b9fcc7564a57ca64d683a15a98e5a11b92'
route: 'oneshot'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** CT107 has never run JCasC: `jenkins_manage_casc: false`, `configuration-as-code` is not installed, and the three CT110 agent nodes and the global settings were made by hand. The architecture (AD-4, credentials rule) says JCasC manages the controller. The user decided on 2026-12-22 to install the plugin now and let JCasC take over.

**Approach:** Make the role's JCasC output match what CT107 runs today, so the first JCasC apply changes nothing visible, then open the gate in `host_vars/jenkins.yml`. Production wins over the template where they differ (repository rule: drift is resolved toward production).

- Nodes: keep the live descriptions, `webSocket: true` (agents start with `-webSocket`; without it all three disconnect), `failIfWorkDirIsMissing: false`, no `workDirPath`. Controller `numExecutors` stays 2 (`bootstrap` mode, matches live).
- Declare the `iac-global` lockable resource in JCasC (AD-4; live has no declared resources, the lock is ephemeral today).
- Set `CASC_STRICT_SECRET_RESOLUTION=true` in the systemd override (architecture credentials rule). JCasC carries no `credentials:` section.
- Plugin install: the `community.general.jenkins_plugin` task cannot work on CT107 (anonymous API returns 403). Replace it with a pinned download from `updates.jenkins.io` checked against the BOM `sha256`, written as `<id>.jpi` owned by `jenkins`. Installs `configuration-as-code` 2158 and upgrades its dependencies `json-api` and `snakeyaml-api` to the BOM pins; the other four `managed_plugins` already match.
- Running it must not put CT107 on the tailnet (user decision: Jenkins stays off Tailscale). The config tasks must be runnable alone with `--tags jenkins_config,verify`, so the included `config-write.yml` must carry the tag too.
- Live rollout is separate and needs the user's authorization: quiet-down, vzdump backup of CT107, run with the AD-9 variables, verify the three agents reconnect and the webhook still rejects unsigned deliveries.

</frozen-after-approval>

## Implementation Notes

Oneshot: about 60 changed lines in the jenkins role, its host_vars, the deploy playbook's Verify play, the role fixture test and one planning note.

Live rollout 2026-12-22 (AD9-2026-12-22-jcasc-takeover-pr427, backup pbs:backup/ct/107/2026-12-22T10:59:20Z), three runs:

1. configuration-as-code 2158 failed to load: it needs nimbus-jose-jwt-api, which the BOM did not pin. Jenkins stayed up without JCasC. Pinned 10.10-12.vd4e6d651b_7f7 (update-center sha256 matches, no advisory, no dependencies of its own).
2. With the plugin loaded, JCasC refused `description` on `permanent` (DumbSlave) and Jenkins failed to start (about 1.5 minutes down). The attribute is `nodeDescription`.
3. Jenkins fully up at 11:06:09 UTC, no SEVERE; nodes unchanged (descriptions, webSocket true, failIfWorkDirIsMissing false); iac-global declared; CASC_STRICT_SECRET_RESOLUTION=true in the process environment; the three CT110 agents reconnected at 11:06:12. A check-mode rerun skips the write path.

Pre-existing, not changed here: github-plugin-configuration.xml has no hook secret (unchanged since 2026-03-03), so unsigned and wrongly signed ping deliveries return 200, not the 400 the architecture requires.

## Verification

**Commands:**
- `python3 tests/ci/jenkins-role-fixture-test.py` -- expected: only the two known macOS-only failures (Python 3.9/LibreSSL ed25519, `staff` group), no new ones
- `ansible-playbook playbooks/deploy-jenkins.yml --syntax-check` and `ansible-lint` on the role -- expected: clean
- `tests/ci/repo-validation-test.sh` -- expected: PASS
- Render `jenkins.yaml.j2` with the host_vars and compare each node with `nodes/*/config.xml` on CT107 -- expected: same name, description, remoteFS, executors, mode, label, webSocket, workDir settings
- `ansible-playbook playbooks/deploy-jenkins.yml --check --diff --tags jenkins_config,verify -l jenkins` -- expected: stops at the AD-9 gate without writing; no tailscale task runs

## Review Triage Log

Quick lens, pass 1: 0 high, 2 medium, 2 low, 3 false/rejected.

- medium, patch -- check-mode exemption on "Assert managed Jenkins plugins match the BOM" hid drift of files the dry run would not replace. Now exempts only items whose download reported `changed`.
- medium, defer -- plugin jars are replaced while Jenkins runs and the restart comes from the handler, so a failure later in config-write.yml leaves new jars that load at the next restart. Same order as the old `jenkins_plugin` task; the live run is supervised and backed by a vzdump. Recorded in deferred-work.md.
- low, patch -- BOM comment stated the plugin was installed before the rollout. Reworded to describe the mechanism.
- low, patch -- no test pinned the new download task. Added `test_managed_plugins_install_from_pinned_checked_files` (URL, `.jpi` dest, `sha256:` checksum, `webSocket: true`, `iac-global`, no `credentials:`).
- low, rejected -- `upgrade-verify.yml` asserts `not jenkins_manage_casc`. That path is the finished 2.541.1 -> 2.568.3 upgrade; `upgrade-validate-source.yml` refuses any source core other than 2.541.1, so it cannot run against CT107 again.
- false -- Verify play shell checks skip in check mode: expected, they run in the live Verify; `iac-global` and the strict-resolution variable are checked by hand in the rollout.
- false -- dated planning notes (2026-12-18, 2026-12-19) say `jenkins_manage_casc` is false: they are history as of their date.
- Reviewer could not confirm the live match; the check-mode diff against CT107 shows node fields equal to `nodes/*/config.xml`, and live `json-api`/`snakeyaml-api` are older than the pins (upgrade, not downgrade).
