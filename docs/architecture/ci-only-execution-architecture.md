---
name: "IaC CI-Only Execution"
type: architecture-spine
purpose: build-substrate
altitude: initiative
paradigm: "Policy-gated pipeline control plane with CI-exclusive mutation"
scope: "Gitea-triggered Jenkins execution of terraform/proxmox, terraform/oci, and non-employee Ansible playbooks"
status: final
created: "2026-08-30"
updated: "2026-12-25"
binds:
  - terraform/proxmox
  - terraform/oci
  - ansible
  - Jenkins pipelines
sources:
  - Jenkinsfile
  - _bmad-output/initiative-ci-only-execution/research-self-hosted-terraform-state-backend/research-self-hosted-terraform-state-backend.md
  - Jenkinsfile-peer
  - Jenkinsfile-webhook-router
  - docs/architecture/cicd-architecture.md
  - AGENTS.md
  - https://plugins.jenkins.io/gitea/
  - https://plugins.jenkins.io/generic-webhook-trigger/
  - https://plugins.jenkins.io/remote-file/
  - https://plugins.jenkins.io/lockable-resources/
  - https://www.jenkins.io/doc/book/pipeline/syntax/
  - https://resend.com/docs/send-with-smtp
  - https://docs.oracle.com/en-us/iaas/Content/General/Concepts/addressranges.htm
  - https://developer.hashicorp.com/terraform/cloud-docs/api-docs/ip-ranges
  - https://www.jenkins.io/doc/book/using/using-credentials/
  - https://www.jenkins.io/security/advisories/
  - https://developer.hashicorp.com/terraform/cloud-docs/api-docs/state-versions
  - https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/
  - docs/planning/2026-12-18-iac-gitea-primary-migration.md
  - https://developer.hashicorp.com/terraform/cli/cloud
companions: []
---

# Architecture Spine — IaC CI-Only Execution

## Design Paradigm

**Policy-gated pipeline control plane with CI-exclusive mutation.** Pull request and `main` are the two code-change lanes, and maintenance is a restricted auxiliary lane. Gitea is the code authority; GitHub is its read-only mirror. The Jenkins controller (CT107) and its peer agent (CT110) are separate Proxmox LXCs. After handoff Jenkins is the only normal execution plane for this spine's scope. Pipelines are standard Jenkins: stages run directly on the agent, with no root runner, admission service, or watchdog between them. Terraform executes on the agent; each root's state has exactly one writer, in a local file until the shared `pg` backend on the N100 takes it over (AD-4, AD-16). RemoteCC keeps its own execution plane and is outside this spine.

```mermaid
flowchart LR
    Dev[Developer] -->|branch and pull request| Gitea[Gitea authoritative repository]
    Gitea -->|pr lane on iac-validate, no deployment credential| Checks[Validation checks]
    Checks -->|merge to main| Hook[LAN push webhook]
    Hook -->|token, main only| Verify{Token valid?}
    Verify -->|yes| Main[Main lane on deploy identity]
    Main --> Lock[Acquire global lock]
    Lock --> Plan[Plan, digest, and preview]
    Plan --> Approval{Approve exact plan}
    Approval --> Apply[Terraform apply]
    Apply --> Inventory[Refresh and resolve inventory]
    Inventory --> Approval2{Approve exact Ansible scope}
    Approval2 --> Deploy[Ansible deploy and verify]
    Deploy --> Unlock[Prove cleanup, release lock]
    Apply <--> State[Root state: one writer, local file then pg on N100]
    Operator --> Maintenance[Restricted maintenance lane]
    Maintenance --> Lock
    Operator --> ControlPlane[Control-plane changes from the Mac]
```

## Invariants & Rules

### AD-1 — Jenkins owns normal mutation after handoff [ADOPTED]

- **Binds:** `terraform/proxmox`, `terraform/oci`, non-employee Ansible playbooks, helper scripts, documentation, and agent instructions.
- **Prevents:** Unreviewed workstation changes, credential drift, and unaudited state mutation.
- **Rule:** Handoff is per root and per capability: it happens when Jenkins has a verified entry for that root, playbook, or maintenance mode. Until then, local execution and the pre-merge real dry run continue for it as `AGENTS.md` states. After handoff, Jenkins alone performs its writes, except under AD-9 and for the `control-plane` owner below. Local machines may still edit, inspect, operate Git, and run `terraform plan -lock=false` and `ansible-playbook --check --diff`. Those two change no production configuration, but they connect to hosts, run probes, and may write short-lived candidate files; `check_mode: false` is allowed only on reads and temporary candidates. CI rejects a write module (`file`, `copy`, `template`, and similar) carrying it unless its target is a temporary candidate; `command` and `shell` cannot be judged statically and are reviewed at merge. A task rendering a secret sets `diff: false` or `no_log`. The execution map lists every playbook with exactly one owner: `jenkins`, `maintenance`, `control-plane`, `remotecc`, or `retired`; an unlisted playbook fails closed. `control-plane` covers `deploy-jenkins`, `upgrade-jenkins`, `deploy-jenkins-agent`, `deploy-cloudflared`, and the AD-16 state backend: the operator runs them from the Mac and records them in AD-9 format, and Jenkins refuses them. A Jenkins plan that touches CT107 or CT110 fails closed for the same reason, and that change also runs from the Mac. RemoteCC is a standing exception: `terraform/remotecc` and every `remotecc` playbook, including the HAPI and OCI hub plays, stay outside Jenkins and are managed on the RemoteCC side.

### AD-2 — Pull requests validate; immutable `main` commits mutate [ADOPTED]

- **Binds:** Gitea branch protection and all Jenkins jobs.
- **Prevents:** Applying unmerged code, applying a different configuration than the reviewed plan, and exposing mutation credentials to pull-request jobs.
- **Rule:** Pull requests validate only in the Jenkins `pr` lane, on CT110's `iac-validate`, which holds no deployment credential. The lane's pipelines load from `main`, so a PR cannot change its node, credential bindings, or gitleaks rules. That validation is a quality check, not a security boundary: it runs scripts from the PR head, so a PR changing `scripts/ci/`, `tests/ci/`, or `requirements.txt` is reviewed at merge. The deployment identities and the controller never check out a PR ref. `pr/repo-validation` and `pr/claude-review` are required checks on `main`, and a branch behind `main` cannot merge. A Gitea administrator can bypass them; that is an emergency path that needs the operator's explicit decision. Jenkins has no read-only plan job: the preview is the plan created before approval in the main lane. Until a root is on `pg`, the Mac plans only a root it writes (today `terraform/oci`), and the `terraform/proxmox` guard output keeps failing there. Once a root is on `pg`, the Mac plans it against live state with `tf_reader` and `-lock=false`, provided acceptance test T2 passed; otherwise the pre-approval plan stays the only preview. The main lane runs under `iac-deploy`, resolves the current `origin/main` head after taking the AD-4 lock, fetches that immutable SHA with `git` rather than the `checkout` step so the polling baseline stays intact, creates a saved plan and its digest for that SHA, pauses for explicit Terraform approval, and applies only that saved plan. After inventory refresh it pauses for a separate approval of the exact Ansible scope.

### AD-3 — Gitea is the sole IaC code authority [ADOPTED]

- **Binds:** Git remotes, Jenkins SCM, branch protection, the GitHub mirror, and GitHub Pages.
- **Prevents:** Split-brain merges and code entering execution from a second source.
- **Rule:** Gitea `homelab/IaC` `main` (`origin/main`) is the sole writable source of truth for this repository since 2026-12-24, and Jenkins IaC jobs clone only it. GitHub `blue126/IaC` is a read-only mirror for off-site backup, the disaster-recovery starting point, and GitHub Pages; it never feeds execution. CT119 pushes `main` and tags there every minute with a repository deploy key, never forced, and GitHub rulesets let only deploy keys write. Unmerged branches stay on Gitea. The mirror service on CT119 sends a Bark alert after its push has failed for 10 minutes, which includes a diverged mirror; a stopped timer or a CT119 outage goes unreported. Nothing flows from GitHub to Gitea except the fast-forward reconciliation of a declared recovery (AD-9). GitHub Actions runs only the documentation publish and holds no infrastructure credential. `/srv/iac` on `remotecc-ops` is a fast-forward-only copy of `origin/main` that feeds only RemoteCC execution; that side is changed in the private remotecc repository.

### AD-4 — One Terraform root owns one state, one writer, and one mutation lock

- **Binds:** Terraform root modules, their state backends, and state backups.
- **Prevents:** State collisions, divergent state copies, cross-platform blast radius, and concurrent writers.
- **Rule:** Each root in the table has exactly one state and, at any time, exactly one writer. No root ever has two writable copies: local state has no cross-machine lock or sync, so a second copy diverges into duplicate creates, reverted changes, or deleted guests. HCP Terraform has been suspended since 2026-12-09; the table gives each root's phases in order, and a root is in exactly one phase at a time. In a local phase the root keeps a local backend on its writer's machine, the other side reads copies only through `scripts/refresh-terraform-state.sh`, and a guard output fails any plan where the state file is absent. In a `pg` phase the root uses the official `pg` backend on the AD-16 host, one database per root. The repository holds a machine-readable writer table (root, phase, writer, expected lineage). Every pipeline and every operator run that can write a root first asserts that it is the current writer in that table, that the backend and database match the phase, and that the state is not empty and its lineage matches; anything else refuses. The table and backend checks run before any credential binds. The state checks need the root's own state credential, so they run before any provider credential binds. A Mac writer that keeps backups by serial also refuses a serial below its last backup. Jenkins keeps no serial record: a database restored to an older state shows up as unexpected changes in the plan the approver reviews. This replaces any check on the backend type alone. Each writer role is held only by its current writer: Jenkins Credentials for a Jenkins writer, the Mac's own store for a Mac writer. A writer change rotates the role's password, removes it from the previous holder, and is recorded in AD-9 format. A root leaves its local phase only after acceptance tests T1–T4 pass and the BOM pins Terraform 1.16 or later, matching the writer's actual version. The migration is a `control-plane` event recorded in AD-9 format, in this order: turn the root's triggers off; back up the state by serial; run `terraform init -migrate-state` on the current writer from the reviewed PR SHA; check lineage and serial against the backup and that `plan` shows no change; merge, with the writer table, the backend block, and the replacement of the guard in that same commit; turn the triggers back on. After migration no `terraform.tfstate` remains in the root directory, and the guard fails if one appears. `terraform/oci` migrates first. A rollback after any apply on `pg` pulls state from `pg`, never from the pre-migration file. `terraform/proxmox` changes its writer to CT110 only after it is on `pg`, so its state moves once; until then Terraform for it runs on the controller, and CT110 never reaches CT107's state file over SSH or NFS. The backend block of each root and the writer table belong to `control-plane`, so a revert of either is also a `control-plane` event. The runtime Terraform guarantee is the agent's own `terraform version` check against the BOM. Every Jenkins job that mutates, including `apps` and `maintenance`, holds one global Lockable Resources lock, `iac-global`, from before its first credential binding until its terminal state. The lock is declared in JCasC, and CI checks that every Jenkinsfile uses exactly that literal, because a misspelled name silently creates a second lock. Waiting jobs queue in Jenkins, and a busy lock is never a refusal. A pending approval keeps the lock and is bounded by a timeout inside the lock, because a timeout around it would kill queued builds. Cleanup and marker handling run in a `try`/`finally` inside the lock. Jenkins releases the lock on abort or crash without proof of cleanup, so a released lock is never evidence of cleanup; the marker is. The terminal states are: success; failure or abort with cleanup proven, where the lock releases, the watermark stays, and repair is a new run; and quarantine. Mutating pipelines set `disableResume()`, so a controller restart ends the build and voids any pending approval. Each job writes an in-progress marker before binding any credential and clears it only after proving cleanup, so a lost agent or killed build leaves the marker behind. Markers live in one agent-wide location with a directory per identity, writable only by its owner and readable by both. Every job checks both identities' markers before binding credentials, and an unreadable or present marker refuses. Only the `verify-and-release` maintenance mode clears a marker, running as the marker's owner. Terraform state locking remains an additional safeguard: Jenkins plan and apply use a bounded `-lock-timeout`, a lock failure at apply ends the build, and a new build plans and asks for approval again, and `force-unlock` applies only to the Terraform state lock. On `pg` the `force-unlock` maintenance mode ends only the writer role's own session; anything that needs a superuser is a `control-plane` gateway change. Jenkins never writes a root outside this table. `terraform/remotecc` keeps local state on the RemoteCC executor and belongs to `wsctl`. `terraform/netbox-integration` keeps local state with no backend. `terraform/esxi` is historical.

| Terraform root | Phase 1 | Phase 2 | Phase 3 |
| --- | --- | --- | --- |
| `terraform/proxmox` | Local file on CT107, `/var/lib/jenkins/terraform-state/iac-proxmox-lab/`; writer Jenkins on the controller | `pg` database `tfstate_proxmox`; writer Jenkins on CT110 | — |
| `terraform/oci` | Local `terraform/oci/terraform.tfstate` in the Mac main checkout; writer the Mac | `pg` database `tfstate_oci`; writer the Mac | `pg` database `tfstate_oci`; writer Jenkins on CT110 |

### AD-5 — Credentials are lane-, scope-, and lifetime-bound

- **Binds:** Jenkins Credentials, Ansible Vault, state backend roles, provider credentials, SSH identities, plans, and generated files.
- **Prevents:** Secret persistence, two stores disagreeing about one credential, and cross-platform credential reuse.
- **Rule:** Jenkins Credentials is the single CI runtime store. Each credential ID has one store and one writer. Deployment credentials sit in a folder that holds only the deploy jobs, and application credentials in their own folder; deleting a folder deletes its credentials. The webhook secret and agent connection secrets sit in the global store, because the GitHub plugin cannot read a folder. One exception to the single store: Mailer cannot reference a credential, so the Resend key lives in Mailer's global configuration, set and rotated by hand by the operator. Ansible Vault stays the source of truth for IaC credentials, so a rotation updates both. The OCI API private key has no Vault source: it is a secret-file credential the operator uploads through the UI. JCasC never carries a `credentials:` section, because that section replaces rather than merges, and `CASC_STRICT_SECRET_RESOLUTION=true` is set; it catches undefined variables, not empty values. Pipelines bind credentials with `withCredentials` per stage, and a binding never spans an `input`. Terraform credentials are bound only inside that root's transaction, once for plan and again for apply. The OCI key is bound only to the OCI transaction. Ansible credentials are bound only after the approved host and tag scope is fixed. The approval records no credential version, so a rotation does not invalidate an approval; a wrong credential fails authentication. Each root's `pg` writer role reaches only its own database and is bound only inside that root's transaction. `tf_reader` on CT110 is a separate credential, bound only in the inventory refresh step. Accepted risks: compromise of CT107 exposes every deployment credential; plaintext briefly passes through the agent process; `JENKINS_HOME` backups contain every credential, stay root-only, and need `master.key` to restore. Saved plans and raw plan output are sensitive; only an access-controlled, redacted summary is presented. Once a root is on `pg` and Jenkins is its writer, the Mac reads its state with `tf_reader`, so the no-write rule becomes a database permission for state. The writer role's recovery copy uses its own Vault ID whose password is never stored on disk, and `scripts/get-secrets.sh` never exports a `pg` writer credential. The Mac keeps its provider credentials for read-only plans and as a recovery copy under AD-9, so the no-write rule stays procedural for hypervisor and cloud APIs. On Jenkins, Vault passwords, generated tfvars, OCI private keys, saved plans, and state backups are build-scoped, mode-restricted, excluded from archived artifacts, and removed in unconditional cleanup. The one exception is an `errored.tfstate`, which may be the only record of new resources: it is kept in the deploying identity's private directory, with the run marker, until the operator has recovered the state.

### AD-6 — Execution scope is repository-owned and fails closed

- **Binds:** Change detection, Terraform root selection, playbook selection, broad-impact paths, and manual jobs.
- **Prevents:** Filename heuristics silently skipping deployments or expanding blast radius.
- **Rule:** A versioned execution map classifies changed paths into Terraform roots, Ansible playbooks, an explicit `excluded` class for RemoteCC and other out-of-scope paths, or a `shared` class for paths both planes consume, and declares their dependency DAG. For each playbook it also declares the allowed inventory groups and every delegate target. Delegate targets resolve through inventory and enter the approval summary and credential scope; an unresolved target refuses. CI scans `delegate_to` against the map, and the normal lane refuses CT107 and CT110 as a target or delegate. `site.yml` and `hosts: all` plays stay out of the normal lane. One main-lane build is one batch: it takes the AD-4 lock once and runs every selected root in DAG order, then the Ansible playbooks, with no child job holding or waiting on the lock. Inside the batch each Terraform root is its own transaction, with its own plan digest, approval, and watermark, and each playbook depends on at most one root, otherwise it refuses. A later build waits on the AD-4 lock. Change selection runs over `last_verified_sha..build_sha` per root or playbook. That watermark lives in `iac-deploy`'s state directory on CT110, is written only by the main lane, advances only along `main` ancestors, and is seeded at cutover from the last commit the baseline verified, so a refused or failed build never drops a change. A root's watermark advances once its apply and every playbook depending on it verify; a playbook's watermark advances when it verifies. A run that mutated a root or playbook and then failed sets a `dirty` flag beside its watermark. Selection always includes a dirty scope, even when the Git diff is empty, for example after a full revert, and only a verified run clears the flag. A missing watermark refuses until a maintenance mode reseeds it. The normal lane deploys only the `main` head it resolved after taking the lock, so a queued build never deploys an older commit, and a build with no selected scope ends without mutation. A build whose running pipeline differs from the pipeline file at that head stops and leaves the change to the next build; `Jenkinsfile-peer` proves this by requiring the webhook SHA to equal the resolved head, so it refuses manual builds. Rollback is a forward revert commit. Proxmox and OCI roots are independent unless the map says otherwise, and Ansible follows all selected Terraform applies. An unmatched, `shared`, or broad-impact change cannot auto-deploy; it requires an explicit allow-listed operator scope. Maintenance exposes separate allow-listed modes: `import`; reversible state moves/provider replacement; destructive state removal; destroy; `force-unlock`; `verify-and-release`; `reseed-watermark`; and manual playbook. Each mode has typed parameters, before/after state backup where applicable, preview, explicit confirmation text, recovery procedure, audit log, immutable SHA, and the same global lock, except that `verify-and-release` runs against the marker it clears. No arbitrary command parameter is permitted. On partial failure, downstream nodes stop, completed mutations are not auto-rolled back, and retry starts from observed state with a new plan and approval.

### AD-7 — Terraform state precedes Ansible inventory and deployment

- **Binds:** Apply, inventory refresh, Ansible deploy, and verification stages.
- **Prevents:** Configuring nonexistent or stale hosts and reporting deployment success without health verification.
- **Rule:** A selected Terraform apply completes before inventory refresh. Proxmox inventory derives from its Terraform root through a state snapshot: the refresh step writes the state to a file outside every root directory, the inventory reads it through `state_file`, never through the root's backend, and Ansible reads only the file written in the same build. OCI remains the repository's static-inventory exception. Jenkins runs Ansible with explicit `-i` for `inventory/groups.yml`, `inventory/terraform.yml`, and `inventory/oci/hosts.yml`, never the default inventory directory, and proves that `group_vars` and `host_vars` still load. It proves the refreshed host set falls within the playbook's allowed groups, then shows the inventory snapshot's serial, resolved host set, delegate targets, playbook, tags, limit, and variables source for approval. An authorized approver approves exactly that scope; the deploy uses the same snapshot and values in the same build, and any change needs a new build and approval. Only playbooks with a working Deploy + Verify contract and no mutable external reference may auto-deploy; floating image tags, unpinned install scripts, and similar references are scanned by CI and fixed at each playbook's handoff. Verification must pass before the transaction succeeds. Other playbooks remain maintenance-only until repaired.

### AD-8 — NetBox Terraform apply stays disabled [DEFERRED]

- **Binds:** `terraform/netbox-integration`.
- **Prevents:** Terraform overwriting newer live NetBox data or duplicating existing objects.
- **Rule:** Jenkins does not plan or apply this root. Any later takeover first needs its own approved design covering a restore-tested backup, an ownership manifest, imports, a drift-free plan, and a reversible canary.

### AD-9 — Bootstrap and disaster recovery are explicit exceptions

- **Binds:** Jenkins installation, controller outage, and lost CI credentials or state access.
- **Prevents:** Pretending CI can repair itself when unavailable and allowing the exception to become routine deployment practice.
- **Rule:** After handoff, local Terraform or Ansible writes are allowed only for declared disaster recovery, the first bootstrap, and the AD-1 `control-plane` owner. The first peer agent is preferably bootstrapped from the healthy existing Jenkins Web UI/controller executor. The first bootstrap's Terraform change is limited to CT110 and its inventory entry, including importing CT110 into state; anything else in the diff stops it. Controller executors reach 0 only after every surviving job runs on the peer with scheduling and cleanup evidence, and a separate approval, after which a normal Jenkins plan reconciles the result. For every AD-9 event, record operator, command, target, reason, and result; restore CI promptly; then reconcile with a normal Jenkins plan. When Gitea is lost, recovery starts from the GitHub mirror, and pushing from GitHub to a restored Gitea is fast-forward only and recorded as an AD-9 event; a divergence stops for a human decision. No later feature or configuration change qualifies, other than the `control-plane` owner.

### AD-10 — Executor capability is provisioned and pinned

- **Binds:** Jenkins controller/agent, Terraform CLI, Ansible, collections, Jenkins plugins, and helper runtimes.
- **Prevents:** Runtime dependency downloads producing non-reproducible or incompatible executions.
- **Rule:** One peer Jenkins agent LXC carries separate non-root `iac-deploy`, `iac-apps`, and `iac-validate` Unix accounts, each with its own agent service, 0700 home, and 0700 workspace, and no shared writable path; each receives only stage-scoped privileges. Pipeline stages run directly on the agent as ordinary `sh` steps, one mutating job at a time under the AD-4 lock, and each job must prove process, workspace, temp, and credential cleanup before it clears its marker. Outbound traffic is limited by per-user nftables rules on CT110, loaded before the agent services start. They guard the private network: each identity reaches only its declared private hosts, and every other private range is refused. Public HTTPS, DNS, and SSH to declared OCI hosts stay open, so a cloud endpoint's IP change never breaks a deployment. Exfiltration to the public internet is an accepted risk, because `iac-deploy` and `iac-apps` run only `main`. `iac-validate` runs the pull-request lanes and is the only identity that executes PR code. It holds no deployment credential, reaches only the controller, Gitea HTTP, DNS, and public HTTPS, takes no lock, and writes no marker; its public egress is accepted because nothing deployment-sensitive is bound to it. A PR that escalates to UID 0 inside CT110 could reach the deployment identities; that is accepted because Gitea is LAN-only and only the operator and their agents open pull requests. Tests that need root do not run on Jenkins; the operator runs them elsewhere and records the result in the PR. The rules are proven in the LXC before real credentials arrive: load, survive a CT restart, and show one refused and one allowed case. Accepted limits: the rules cannot tell the agent JVM from a build step under the same UID, and they do not constrain UID 0. No identity runs arbitrary shell work on the controller, and no Docker-in-Docker is introduced. Main-lane jobs turn off lightweight checkout and keep `skipDefaultCheckout(true)`, because SCM polling needs a recorded checkout; that controller-side clone runs no repository hook or shell, and the Jenkinsfile itself runs in the Groovy sandbox as for any Pipeline. This clone is the one exception to the rule above, and CT107 needs `git`. `ci/agent-jobs.yml` records this state, and CI and the pipeline both verify it. `ci/toolchain-bom.yml` and its lock files own every pin: Jenkins core, every plugin the pipelines use including Lockable Resources, Mailer, Job DSL, and the Pipeline step plugins, cloudflared, and tools. CI fails on a missing pin, and pipelines verify pins and fail on mismatch rather than silently upgrading. `requirements.txt` and the BOM pin ansible-core 2.19.15; staying on 2.19 past its end of life is an accepted risk, because `cloud.terraform` blocks 2.21 and the agent's Python 3.11 blocks 2.20.

### AD-11 — The CI control plane has a separate lifecycle

- **Binds:** Jenkins controller and agent LXCs, Gitea placement, jobs, plugin configuration, backups, and credential metadata.
- **Prevents:** A routine pipeline restarting its own controller, manual UI drift, and loss of CI without a recovery path.
- **Rule:** Repository code is the configuration owner: Ansible owns host services and Jenkins Configuration as Code/Job DSL owns Jenkins metadata once its restore gate passes, except credentials under AD-5. Secret values remain only in their credential stores and the AD-5 Mailer exception. A planned controller or agent change is a `control-plane` operator action from the Mac, never a job on the system being changed, and there is no watchdog. The operator puts Jenkins in quiet-down so no new build starts, waits for builds and agent child processes to end, stops Jenkins, archives `JENKINS_HOME` and service configuration, makes the change, verifies it, and resumes, recording the event in AD-9 format. Planned change without a verified backup is forbidden. A verified backup is a fresh archive with a checked digest, taken by a procedure that passed its latest restore drill. Restores are drilled periodically on an isolated copy with no production egress, no triggers or running jobs, and no real agent connections, and the drill proves the copy boots; a drill copy is never a production controller. A restore qualifies only if the backup matches the exact Jenkins core/plugin/config version tuple and production has had no write since it was taken; otherwise re-capture and rehearse. Each restore reruns the AD-13 probe. Security patching has a fixed path: Jenkins leaves all published advisory ranges before CT110 takes real deployment credentials, and High advisories are patched within 14 days. A security upgrade uses the same verified backup and does not wait for the next periodic drill. Rollback is a manual backup restore. Whole-CT restore of CT107 is allowed. Gitea runs in its own LXC (VMID 119, `gitea` group, ordinary `jenkins`-owned `deploy-gitea`). A CT107 backup taken before the Gitea removal on 2026-12-19 (07:08 UTC) still contains Gitea: after restoring one, remove Gitea manually as in the move's cleanup step (`docs/deployment/2026-12-19-gitea-ct107-removal.md`) before the container rejoins the network. Restoring the Gitea LXC rolls back the primary repository and is followed by the mirror fast-forward reconciliation before any write. cloudflared stays on CT107.

### AD-12 — NetBox events never select code and do not mutate [DEFERRED]

- **Binds:** `Jenkinsfile-webhook-router`, `Jenkinsfile-webhook-router-peer`, and platform provisioning jobs.
- **Prevents:** Treating an external payload as trusted code, bypassing locks, or allowing NetBox to run arbitrary refs and commands.
- **Rule:** The router accepts only token-authenticated payloads on the internal network, cannot supply a Git ref or command, and refuses unknown or missing routes. No event may start Terraform or Ansible mutation. Automated event execution needs its own approved design first.

### AD-13 — Webhook ingress is internal, authenticated, and cannot select code

- **Binds:** Gitea webhooks, Jenkins push triggers, and Cloudflare Tunnel ingress.
- **Prevents:** A forged request triggering builds or filling the approval queue, and a payload choosing what runs.
- **Rule:** Webhooks stay on the LAN: Gitea (CT119) posts straight to Jenkins (CT107), and the tunnel publishes no Jenkins path since 2026-12-24. The `main` push hook calls the Generic Webhook Trigger with a token sent in the `Authorization` header, never in the URL. The token's source of truth is Ansible Vault (`vault_jenkins_gitea_webhook_token`); the job references it as the global credential `gitea-webhook-token`, and an empty reference counts as a failure. The trigger accepts only `refs/heads/main`. After rollout, after any controller restore, and after any job change, a POST without the token and one with a wrong token must start nothing. The pull-request hook calls the Gitea plugin endpoint, which has no secret; a delivery there only makes Jenkins re-read the PR from Gitea, so a forged one can cost a scan but cannot supply code. A delivery only requests a build: the repository, branch, and pipeline script come from the job configuration, and no payload field reaches a job parameter, ref, or command; the pushed SHA is used only for comparison. A build it starts still stops at both approvals. A missed delivery is redelivered from the Gitea webhook page.

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| Pipeline lanes | `pr`, `main`, `maintenance`, and `apps`, all on Jenkins; `pr` runs on `iac-validate`. `pr` never mutates; every other mutation requires current explicit approval. `apps` runs the private application jobs under `iac-apps` and follows the same lock and cleanup rules. |
| Identity | Every run records repository, branch, immutable commit SHA, Jenkins build URL, selected scope, and approver. |
| Plans | One saved plan per root and SHA; never reuse a local plan for apply, and never re-plan between approval and apply. |
| Plan approval | The approval shows root, Git SHA, plan SHA-256, state serial, and change counts. The plan file is checked against that digest before apply. Plan, approval, and apply stay in one build, inside `iac-global`, with `disableResume()` and a timeout on the approval; Terraform itself refuses a plan whose state has moved. A plan that ever crosses builds or machines needs a full manifest first. |
| Approval | Two separate records bind authorized approver and time: the Terraform plan digest before apply, then the refreshed inventory snapshot, hosts, playbook, tags, and limit before deploy. The same operator may hold both approvals. Approval is never transferable to a rerun. |
| Audit | IaC jobs keep at least 200 builds. Jenkins build records, including `input` approvers, are the audit store. Records written after the backup are lost on a controller restore; this is an accepted risk. |
| Notification | Jenkins Mailer (`mail` step) sends on failure and just before each approval `input`, through Resend SMTP from CT107, using a `sending_access` API key limited to one verified domain, used only by Jenkins and tested before rollout. A mail failure is logged and never fails the build. |
| Concurrency | Parallel static validation is allowed; the single AD-4 lock spans every mutating job. |
| Failure behavior | Unknown scope, missing credential, stale plan, failed refresh, failed verification, or a leftover in-progress marker blocks downstream mutation and reports failure. |
| Enforcement | Pipeline checks are procedural: a Jenkins administrator can bypass them. This is an accepted risk. Replay has no off switch: only administrators hold `Run/Replay` or Job/Configure, which implies it, on the deploy folders. Mutating pipelines set `disableRestartFromStage()`, because restarting from a stage could skip an approval. |
| Git remotes | `origin` is Gitea `homelab/IaC`; `github` is the read-only mirror. |
| Control-plane restart | Operator action under AD-11: quiet-down, drain, verified backup, change, verify, resume. |
| Entry cutover | For each root or service, exactly one entry holds the push trigger and mutation credentials at any time. A staged run has its trigger off, on a fixed SHA, while the old entry is disabled for that domain. A service's IaC and application jobs move in the same window. Acceptance for the main lane includes two consecutive real pushes that each start a build, plus a push after a failed build, because polling compares against the last recorded checkout. |

## Structural Seed

```text
Jenkinsfile                        # Baseline controller pipeline until cutover
Jenkinsfile-peer                   # Main lane on the peer agent
Jenkinsfile-maintenance            # To add: import/state/destroy/manual-playbook workflow
Jenkinsfile-webhook-router         # Baseline NetBox router
Jenkinsfile-webhook-router-peer    # Router on the peer path
ci/
  toolchain-bom.yml                # Pinned toolchain
  agent-jobs.yml                   # Job to node/identity mapping
  execution-map.yml                # To add: changed path -> root/playbook/excluded
scripts/jenkins/                   # Pipeline and audit helpers
terraform/
  proxmox/                         # State per AD-4
    jenkins.tf                     # Jenkins controller LXC
    jenkins-agent.tf               # Peer execution LXC
    gitea.tf                       # Gitea LXC (VMID 119), off CT107
  oci/                             # State per AD-4
ansible/
  inventory/                       # Terraform-backed Proxmox plus static OCI
  playbooks/                       # Deploy + verify contracts
```

## Open Questions

- Terraform alignment is partial: the BOM, CT107 (held at 1.16.0-1), CT110 and repo validation are on 1.16.0 since 2026-12-19, but the Mac runs 1.17.1. AD-4 makes alignment at 1.16 or later a migration precondition.

## Deferred

- Cross-Proxmox-node placement and HA for the Jenkins controller and agent; revisit after independent restore tests, because same-node placement still shares physical-host failure.
- Moving Terraform execution to a remote execution platform (HCP, Terrakube, or similar); HCP is suspended, and the backend research rejected self-hosted platforms as a second execution plane. Revisit only if Jenkins-local networking or executor reproducibility becomes inadequate.
- An S3-compatible backend (SeaweedFS or versitygw with `use_lockfile`) as the fallback to `pg`; revisit if `pg` fails acceptance or Terraform deprecates it.
- Returning to HCP Terraform; revisit if the suspension ends.
- Automated NetBox events (AD-12) and NetBox Terraform takeover (AD-8); revisit after handoff.
- Finishing the IaC and RemoteCC separation: RemoteCC Terraform and Ansible files, including `terraform-remotecc.yml`, now live in the private `remotecc` repository under `IaC/`; `terraform/modules` and the shared Ansible roles stay here, pinned by SHA from there.
- Technical mutual exclusion between Jenkins and RemoteCC on shared hosts; the operator confirmation in AD-14 stands. Revisit if the two planes collide.
- Provider and tool upgrades: bpg/proxmox is pinned to 0.118.1 in both `terraform/proxmox` and `terraform/remotecc` (upgraded with a real plan, 2026-11-16 and 2026-12-09); Terraform, oracle/oci, and ansible/ansible pins are behind. Upgrade them separately with a real plan.
- An alert when `main` is ahead of the watermark; Gitea redelivers a failed webhook only by hand, so until then a missed push waits for that, the next push, or a manual build.
- Technically enforcing the local no-write rule; host-side key restriction was declined on 2026-11-05 because it costs Mac root SSH and the pre-merge Ansible dry run. Revisit if that trade-off changes.

## Verified Facts

Checked on 2026-11-06 unless stated. Recheck before relying on them.

| Fact | Source |
| --- | --- |
| HCP Terraform is suspended for this organization since 2026-12-09; `terraform/proxmox` and `terraform/oci` use local backends (checked 2026-12-16) | #350, `terraform/*/versions.tf` |
| The N100 gateway runs iStoreOS with Docker data on `/mnt/data`, 180 GB free, and about 3.9 GB RAM available (checked 2026-12-16) | Read-only check on the gateway |
| The `pg` backend runs on the gateway (Postgres 18.7, `tfstate.willfan.me`); acceptance tests T1–T4 passed against `tfstate_acceptance` (2026-12-17) | `tests/tfstate-pg/run-acceptance.sh` |
| `terraform/oci` is in its `pg` phase (database `tfstate_oci`, writer the Mac through `scripts/tf-oci.sh`), lineage `ecdeabb4-…`, migrated 2026-12-21 with a no-change plan | `ci/tfstate-writers.yml`, AD-9 record in the PR |
| Terraform is 1.16.0 in the BOM, on CT107 (held) and on CT110, and 1.17.1 on the Mac (checked 2026-12-19) | `ci/toolchain-bom.yml`, `terraform version` |
| Latest Jenkins LTS is 2.580.3; the 2026-10-28 core advisory covers LTS up to 2.580.1; CT107 runs 2.568.3 until the security upgrade (checked 2026-12-22) | Jenkins update center, `docs/planning/2026-12-22-jenkins-controller-security-upgrade.md` |
| ansible-core 2.19 reaches end of life this month; 2.20 needs Python 3.12 or later; 2.21 removes a parameter `cloud.terraform` uses | review-reality |
| `check_mode: false` appears 79 times after the one-off playbook cleanup, none changing production configuration | Static audit of `ansible/` |
| Lockable Resources 1582.v54e3b_a_8eda_3a_ has no current advisory and needs core 2.568.3 | Jenkins update center |
| `CASC_STRICT_SECRET_RESOLUTION` exists in JCasC 2117.vc05a_0b_e6b_f4e; an absent `credentials:` key leaves credentials alone | Plugin source and docs |
| Replay has no disable switch; Mailer has no `credentialsId` | Plugin source; JENKINS-39874 |
| Resend SMTP is `smtp.resend.com`, user `resend`, password the API key; not yet tested from CT107 | Resend docs |
| Gitea 28.5.0 push mirrors accept only `http(s)://` and `git://`, so the mirror is a systemd timer with a deploy key (checked 2026-12-24) | Gitea API and form |
| A whole-CT backup of the Gitea LXC restores to a working instance with consistent repositories (drilled 2026-12-24) | `docs/guides/gitea-primary-operations.md` |
