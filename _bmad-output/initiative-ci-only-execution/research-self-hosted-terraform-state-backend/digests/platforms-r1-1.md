# Digest: self-hosted platforms (r1-1)

Researcher run, 2026-12-16. Scope: Terrakube, OTF and its forks, GitLab-managed state. GitHub API data was read with `gh api` (unauthenticated-equivalent public data).

## Claims

### Terrakube

- **claim:** The latest stable Terrakube release is 2.34.3, published 2026-11-19. Earlier stable releases are 2.34.2 (2026-11-15) and 2.34.1 (2026-11-09). The repository moved from `AzBuilder/terrakube` to `terrakube-io/terrakube`.
  source: https://github.com/terrakube-io/terrakube/releases (GitHub API `repos/AzBuilder/terrakube/releases`, redirected)
  publisher: GitHub / Terrakube project | pub_date: 2026-11-19 | accessed: 2026-12-16 | confidence: high | class: maintenance
- **claim:** Terrakube is very active. The last push was 2026-12-14. Pre-releases 2.35.0-beta.2 to beta.5 came out between 27 Nov and 13 Dec. Large feature PRs (drift scheduler, Infracost) were open or merged in Nov to Dec 2026.
  source: https://github.com/terrakube-io/terrakube/releases ; GitHub API repo metadata
  publisher: GitHub | pub_date: 2026-12-13 | accessed: 2026-12-16 | confidence: high | class: maintenance
- **claim:** Terrakube's CLI-driven workflow docs show both a `cloud` block and `backend "remote"` pointing at the Terrakube API host. The `cloud` block needs Terraform 1.1 or later. The same page says "At the moment all the terraform operations are executed remotely in Terrakube". That page may be older than the execution-mode work in the next claim.
  source: https://docs.terrakube.io/user-guide/workspaces/cli-driven-workflow
  publisher: Terrakube docs | pub_date: unknown | accessed: 2026-12-16 | confidence: medium | class: version-compat
- **claim:** Issue #3812, closed 2026-12-08, adds organization- and project-level execution modes. It defines **"Local (custom)"** as "plans and applies run on the user's machine" and says to *retain* this choice at workspace level. That implies workspace-level local mode already existed. PR #4092, "Support inherited execution mode and agent pool settings", closed 2026-12-08, ships in 2.35.0-beta.5 and is not yet in a stable release. Not verified: whether local mode in a stable release makes Terrakube store state and lock only, with no executor involved.
  source: https://github.com/terrakube-io/terrakube/issues/3812 ; https://github.com/terrakube-io/terrakube/pull/4092
  publisher: GitHub / Terrakube project | pub_date: 2026-12-08 | accessed: 2026-12-16 | confidence: medium | class: lock-behaviour
- **claim:** A Terrakube deployment needs API, executor, registry and UI services, plus Dex for OIDC sign-in (production needs a real Dex connector). It also needs a SQL database (PostgreSQL, MySQL or SQL Server), Redis or Valkey (required with more than one API or executor replica) and object storage (S3, Azure Blob, GCS or MinIO). The sandbox bundles PostgreSQL, Valkey, MinIO and a demo OpenLDAP. No minimum CPU or RAM is documented.
  source: https://docs.terrakube.io/getting-started/deployment/docker-compose
  publisher: Terrakube docs | pub_date: unknown | accessed: 2026-12-16 | confidence: medium | class: ops

### OTF (leg100/otf)

- **claim:** No "no longer maintained" announcement was found. The repository is **not archived**. The README has no maintenance, archive or fork notice (checked by grep of the README through the API). GitHub Discussions are disabled. A web search turned up no announcement. Treat the brief's premise as **unverified**.
  source: https://github.com/leg100/otf (GitHub API repo + readme)
  publisher: GitHub | pub_date: n/a | accessed: 2026-12-16 | confidence: medium | class: maintenance
- **claim:** OTF activity has stalled. The latest release is v0.6.3 (2026-06-11). The last commit on the default branch is 2026-07-16 (a Go 1.26.5 security bump). The maintainer's latest authored PRs are from June 2026. Issues and PRs from other people in Oct to Dec 2026 (#989 to #992) have no recorded maintainer response. That is about 5 months without upstream commits: a de-facto dormancy signal, not a formal announcement.
  source: https://github.com/leg100/otf/releases ; https://github.com/leg100/otf/commits ; https://github.com/leg100/otf/issues
  publisher: GitHub | pub_date: 2026-07-16 | accessed: 2026-12-16 | confidence: high | class: maintenance
- **claim:** Of the 73 forks, the most recently pushed are Optable/otf (2026-12-13), ted-vo/otf (2026-12-07), olemathias/otf, raspbeguy/otf and adamlc/otf (Oct to Nov 2026). All have 0 stars and none publishes releases. No community-adopted successor fork was identified.
  source: https://api.github.com/repos/leg100/otf/forks?sort=newest
  publisher: GitHub | pub_date: 2026-12-13 | accessed: 2026-12-16 | confidence: medium | class: maintenance
- **claim:** OTF has a local execution mode. Issue #627 "Fix local execution mode" is closed, and #626 reported a panic in local and agent modes with Terraform 1.6.x. Whether it works with Terraform 1.14 to 1.17 was not verified.
  source: https://github.com/leg100/otf/issues/627 ; https://github.com/leg100/otf/issues/626
  publisher: GitHub | pub_date: unknown (older, 0.1.x era) | accessed: 2026-12-16 | confidence: low | class: version-compat

### GitLab-managed Terraform/OpenTofu state

- **claim:** GitLab-managed state uses the HTTP backend with built-in locking. Locking, unlocking and writing state need the Maintainer or Owner role. Reading with `-lock=false` needs Developer or above. Locks can be managed through the API (POST and DELETE on `/lock`), `glab opentofu state lock|unlock` or the UI. A fine-grained token needs the Lock permission, which also allows unlocking.
  source: https://docs.gitlab.com/user/infrastructure/iac/terraform_state/
  publisher: GitLab docs | pub_date: current (18.x) | accessed: 2026-12-16 | confidence: high | class: lock-behaviour
- **claim:** GitLab keeps versioned state history (who changed what and when). Specific versions can be fetched by serial through the API or `glab` (the UI downloads only the latest). Maintainers and Owners can delete versions. The page documents no retention or automatic-pruning policy.
  source: https://docs.gitlab.com/user/infrastructure/iac/terraform_state/
  publisher: GitLab docs | pub_date: current | accessed: 2026-12-16 | confidence: high | class: backup
- **claim:** Supported auth: a personal access token (legacy with `api` scope, or fine-grained with Read, Create, Lock and Delete) and the CI job token (`gitlab-ci-token` / `$CI_JOB_TOKEN`). Project access tokens are not mentioned on the page. GitLab CI is **not required**: local CLI access with a PAT is documented, so a Jenkins runner could use a PAT or project token. Project tokens are untested.
  source: https://docs.gitlab.com/user/infrastructure/iac/terraform_state/
  publisher: GitLab docs | pub_date: current | accessed: 2026-12-16 | confidence: high | class: security
- **claim:** The current docs page is OpenTofu-centric (`tofu`, `gitlab-tofu`). It states a "GitLab 18.3" introduction marker and a `glab` 1.66+ requirement. That marker most likely applies to the `glab opentofu` workflow, not to the feature itself (state existed by 15.x/16.0 per the same page's history), but this is unverified. The page has no deprecation notice for managed state itself.
  source: https://docs.gitlab.com/user/infrastructure/iac/terraform_state/
  publisher: GitLab docs | pub_date: current | accessed: 2026-12-16 | confidence: medium | class: version-compat
- **claim:** GitLab deprecated its Terraform CI/CD templates in favor of OpenTofu CI/CD components because of the Terraform licence change. Removal was targeted for GitLab 18.0. This affects only CI templates, not the HTTP state backend. Removal status was not independently confirmed.
  source: https://gitlab.com/gitlab-org/gitlab/-/issues/438010 ; https://gitlab.com/groups/gitlab-org/-/epics/12401 ; https://docs.gitlab.com/user/infrastructure/iac
  publisher: GitLab | pub_date: 2024 (issue), docs current | accessed: 2026-12-16 | confidence: medium | class: maintenance
- **claim:** Self-managed GitLab baseline sizing is 8 vCPU and 16 GB RAM. A single node can run with at least 8 GB in memory-constrained setups. GitLab 18.x needs PostgreSQL 16.5 to 17.x.
  source: https://docs.gitlab.com/install/requirements/
  publisher: GitLab docs | pub_date: current | accessed: 2026-12-16 | confidence: high | class: ops

## Leads worth chasing

- Install Terrakube 2.35.0 (when stable) or 2.34.3 and check that a workspace in **Local** mode with the `cloud` block on Terraform 1.14.4, 1.16.0 and 1.17.1 does init, plan and apply with state stored and locked, and nothing queued on the executor. Check also whether the executor can be scaled to 0 replicas.
- Terrakube state version history and lock semantics through the TFE-compatible API (`/api/v2/workspaces/:id/actions/lock`, state-versions). No doc was read for this.
- GitLab "Running GitLab in a memory-constrained environment" Omnibus guide, for real homelab RAM (around 2.5 to 4 GB claimed elsewhere; unverified).
- GitLab project access tokens and group tokens with the HTTP state backend, for Jenkins (bot identity instead of a PAT).
- OTF: ask upstream directly about status, or find where the "no longer maintained" claim came from (possibly a blog, Reddit or Discord post, not in the repo).
- GitLab state version retention: confirm whether old versions are kept indefinitely (storage growth).

## Looked for but not found

- An OTF "no longer maintained" announcement: nothing in the README, the archived flag, Discussions (disabled) or a web search.
- Any OTF fork with releases, stars or a clear successor role, including "tofutf". No such fork turned up among the most recently pushed forks; a named "tofutf" project was not searched separately.
- Terrakube statements on Terraform CLI 1.14 to 1.17 compatibility for the `cloud` block. No release notes mention it.
- Terrakube minimum CPU and RAM sizing.
- Q4 (Terrateam, Burrito, other self-hostable HCP-compatible state stores): not researched this round because of the tool-call budget.
