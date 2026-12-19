# Digest pg-http-r1-1: Terraform `pg` and `http` backends, self-hosted http servers

Accessed for all sources: 2026-12-16. Docs pages show no publish date; "pub_date: current (v1.17.x docs)" means the latest-version page as served on the access date.

## Claims

### A. `pg` backend

1. **claim:** The `pg` backend locks with Postgres advisory locks, keyed by the `id` column of the `states` table; the docs say locks "will automatically unlock when the session is aborted or the connection fails". Held locks are visible in `pg_locks`.
   - source: https://developer.hashicorp.com/terraform/language/backend/pg
   - publisher: HashiCorp | pub_date: current (v1.17.x docs) | accessed: 2026-12-16 | confidence: high | class: lock-behaviour

2. **claim:** The docs state that `terraform force-unlock` is NOT supported by the `pg` backend; recovery from a stuck lock means ending the holding Postgres session (lock is session-scoped).
   - source: https://developer.hashicorp.com/terraform/language/backend/pg
   - publisher: HashiCorp | pub_date: current (v1.17.x docs) | accessed: 2026-12-16 | confidence: high | class: lock-behaviour

3. **claim:** Source on `main`: `Lock` runs `SELECT id, pg_try_advisory_lock(id), pg_try_advisory_lock(-1) ...` (session-level `pg_try_advisory_lock`, not `_xact_`), i.e. non-blocking try-lock; `Unlock` runs `pg_advisory_unlock(id)`. A fixed key `-1` is taken as a global creation lock.
   - source: https://raw.githubusercontent.com/hashicorp/terraform/main/internal/backend/remote-state/pg/client.go
   - publisher: hashicorp/terraform (GitHub) | pub_date: main branch as of 2026-12-16 | accessed: 2026-12-16 | confidence: high | class: lock-behaviour

4. **claim:** State IDs come from one global sequence `public.global_states_id_seq` created by `backend.go`, so per-workspace lock keys do not collide across schemas in the same database; the remaining cross-schema contention is the shared `-1` creation lock (issue #33217). PR #35069 ("use a unique creation lock for each database schema"), opened 2024-04-24, is still open with no review; the CODEOWNER (@remilapeyre) has not reviewed it.
   - source: https://raw.githubusercontent.com/hashicorp/terraform/main/internal/backend/remote-state/pg/backend.go ; https://github.com/hashicorp/terraform/pull/35069 ; https://github.com/hashicorp/terraform/issues/33217
   - publisher: hashicorp/terraform (GitHub) | pub_date: PR 2024-04-24; source main 2026-12-16 | accessed: 2026-12-16 | confidence: high (PR status), medium (interpretation of the sequence's effect) | class: lock-behaviour

5. **claim:** The backend keeps only the latest state per workspace: one table `states` (`id` serial, `name` unique = workspace name, `data` text); `Put` is `INSERT ... ON CONFLICT (name) DO UPDATE SET data = ...`. No history table exists. State history must come from Postgres backups/PITR or an external mechanism.
   - source: https://developer.hashicorp.com/terraform/language/backend/pg ; https://raw.githubusercontent.com/hashicorp/terraform/main/internal/backend/remote-state/pg/client.go
   - publisher: HashiCorp | pub_date: current | accessed: 2026-12-16 | confidence: high | class: backup

6. **claim:** Config: `conn_str` (env `PG_CONN_STR`) plus standard libpq env vars (e.g. `PGUSER`, `PGPASSWORD`); `schema_name` default `terraform_remote_state` (env `PG_SCHEMA_NAME`); `skip_schema_creation`, `skip_table_creation`, `skip_index_creation` (env `PG_SKIP_*`). Workspaces are supported (row per workspace; default name `default`). Database must exist before `init`; Postgres >= 10. Docs warn `-backend-config`/hardcoded values are written to `.terraform` and plan files — use env vars for secrets. TLS/`sslmode` is not documented on the page (would be via the connection string / libpq `PGSSLMODE`; unverified this run).
   - source: https://developer.hashicorp.com/terraform/language/backend/pg
   - publisher: HashiCorp | pub_date: current (v1.17.x docs) | accessed: 2026-12-16 | confidence: high (documented options), low (sslmode) | class: security

7. **claim:** `pg` is still documented for v1.17.x with no deprecation notice on the page. In `CODEOWNERS` its owner line is commented out (`#/internal/backend/remote-state/pg @remilapeyre`); the file explains commented-out entries are maintainers outside the HashiCorp org, i.e. community-maintained. The `http` backend, by contrast, is owned by `@hashicorp/terraform-core`.
   - source: https://raw.githubusercontent.com/hashicorp/terraform/main/CODEOWNERS ; https://developer.hashicorp.com/terraform/language/backend/pg
   - publisher: hashicorp/terraform (GitHub) | pub_date: main as of 2026-12-16 | accessed: 2026-12-16 | confidence: high | class: maintenance

### B. `http` backend

8. **claim:** `http` backend protocol: GET fetch, POST update (`update_method`), DELETE purge; locking only if `lock_address` set (`lock_method` default `LOCK`), `unlock_address`/`unlock_method` default `UNLOCK`; lock info in request body; server returns 423 or 409 with the holder's lock info on conflict, 200 on success; the lock ID is appended as a query param on state updates. Retries: `retry_max` 2, `retry_wait_min` 1s, `retry_wait_max` 30s. All settable via `TF_HTTP_*` env vars.
   - source: https://developer.hashicorp.com/terraform/language/backend/http
   - publisher: HashiCorp | pub_date: current (v1.17.x docs) | accessed: 2026-12-16 | confidence: high | class: lock-behaviour

9. **claim:** Auth: basic auth (`username`/`password`, `TF_HTTP_USERNAME`/`TF_HTTP_PASSWORD`) and mTLS via `client_certificate_pem`, `client_private_key_pem`, `client_ca_certificate_pem` (env `TF_HTTP_CLIENT_*_PEM`); `skip_cert_verification` default false. mTLS attributes are present in v1.5.7 source and in v1.13.3; exact introducing release not confirmed this run (believed 1.5.0 — unverified). Status in 1.14–1.17: documented, no deprecation; core-team owned.
   - source: https://developer.hashicorp.com/terraform/language/backend/http ; https://third-party-mirror.googlesource.com/terraform/+/56211c3533159ce6f2744b2cb7c0b52d44afcd27/v1.5.7/internal/backend/remote-state/http/backend.go
   - publisher: HashiCorp; Google third-party mirror of hashicorp/terraform | pub_date: current / v1.5.7 tag | accessed: 2026-12-16 | confidence: high (attributes), low (intro version) | class: security

### B2. Self-hosted http-backend servers (GitHub API data as of 2026-12-16)

10. **claim:** nimbolus/terraform-backend: 75 stars, latest release v0.3.0 on 2026-11-17 (breaking: needs downtime + state migration; fixes incl. atomic fs writes, reject deleting locked state, request-size limits, server timeouts, vulnerable-dep bumps). 48 commits since 2026-06-16 (37 by tobikris, 10 lu1as, 1 other) — active but effectively 1–2 maintainers. Storage: fs, S3, Postgres. Locks: local map (lost on crash), Redis (optional `LOCK_REDIS_EXPIRY`, default never), Postgres. Encryption: local AES, Vault KV v2 AES, Vault Transit. Auth: basic, JWT. `FORCE_UNLOCK_ENABLED` default true. Server rejects writes to unlocked states (so `-lock=false` runs are read-only). Stored as one object per state (`v1-<hash>.tfstate`) — no state version history documented.
   - source: https://github.com/nimbolus/terraform-backend ; https://github.com/nimbolus/terraform-backend/releases/tag/v0.3.0 ; https://github.com/nimbolus/terraform-backend/blob/main/docs/lock.md ; https://github.com/nimbolus/terraform-backend/blob/main/docs/storage.md
   - publisher: nimbolus (GitHub) | pub_date: 2026-11-17 (release) | accessed: 2026-12-16 | confidence: high | class: maintenance

11. **claim:** nimbolus Redis lock caveat (own docs): Terraform does not renew locks, so a lock expiry shorter than the longest run lets another run modify the same state; a crashed run's lock persists until `force-unlock` unless expiry is set.
   - source: https://github.com/nimbolus/terraform-backend/blob/main/docs/lock.md
   - publisher: nimbolus | pub_date: v0.3.0-era docs | accessed: 2026-12-16 | confidence: high | class: lock-behaviour

12. **claim:** Clivern/Lynx: 368 stars, Elixir/Phoenix, latest release 0.13.0 on 2026-04-29, 0 commits on default branch since 2026-06-16 (last commit 2026-04-29) — slowing. Features: state versioning, snapshots, locking, teams/users/projects/environments, SSO (OAuth2), REST API and Terraform provider. Requires PostgreSQL (no object storage). Single author/maintainer.
   - source: https://github.com/Clivern/Lynx
   - publisher: Clivern (GitHub) | pub_date: 2026-04-29 (release) | accessed: 2026-12-16 | confidence: high (stats), medium (feature claims are README marketing, untested) | class: maintenance

13. **claim:** plumber-cd/terraform-backend-git: 338 stars, latest release v0.1.12 on 2026-09-19; 3 commits since 2026-06-16 (CI revamp, ssh-user parsing). Stores state in a Git repo (inherent history via Git commits); locking supported only when `lock_address`/`unlock_address` are both set; encryption via sops (Vault Transit, KMS, etc.) or legacy AES; basic HTTP auth, `*_FILE` creds hot-reload. Runs typically as a local wrapper/sidecar per operator — shared-lock semantics across two hosts depend on the Git remote (not evaluated this run).
   - source: https://github.com/plumber-cd/terraform-backend-git
   - publisher: plumber-cd (GitHub) | pub_date: 2026-09-19 (release) | accessed: 2026-12-16 | confidence: high (stats), medium (lock semantics) | class: maintenance

14. **claim:** Other http-backend servers found are small or stale: cmackenzie1/tfstate-worker (20 stars, Cloudflare Workers, pushed 2026-12-12), volvo-cars/terraform-vault-backend (19, pushed 2026-11-26), gherynos/vault-backend (5, pushed 2026-12-01), dev-dull/PyTerraBackTyl (20, pushed 2025-10), ivoronin/tfstated (6, 2023), markcaudill/terraform-http-backend (16, 2021), bhoriuchi/terraform-backend-http (10, 2019, no releases), derBroBro/TerraDepot (65, 2020). No `lynx-rd/lynx` repo exists (Lynx is Clivern/Lynx).
   - source: GitHub search API `gh search repos "terraform http backend" --sort stars` ; https://api.github.com/repos/bhoriuchi/terraform-backend-http
   - publisher: GitHub | pub_date: 2026-12-16 | accessed: 2026-12-16 | confidence: high | class: maintenance

15. **claim:** No official SQLite backend exists in Terraform's backend list, and no http-backend server found this run uses SQLite storage (nimbolus: fs/S3/Postgres; Lynx: Postgres only; terraform-backend-git: Git). GitHub repo searches for "terraform backend sqlite" and "tfstate server" returned no results.
   - source: https://github.com/nimbolus/terraform-backend ; https://github.com/Clivern/Lynx ; GitHub search API
   - publisher: GitHub | pub_date: 2026-12-16 | accessed: 2026-12-16 | confidence: medium (absence of evidence; search coverage limited) | class: ops

## Leads worth chasing

- `pg` connection pooling: `RemoteClient` holds a `*sql.DB` (a pool). Session advisory locks belong to one connection; whether `Unlock` can run on a different pooled connection (leaving the lock held until disconnect) was not verified — check `backend.go` for `SetMaxOpenConns(1)` or a pinned `sql.Conn`, and search terraform issues "pg backend unlock failed". Also: PgBouncer in transaction mode would break session locks (not evidenced this run).
- `pg` TLS: confirm `sslmode=verify-full` in `conn_str` / `PGSSLMODE`, `PGSSLROOTCERT` client-cert support via lib/pq.
- Terraform CHANGELOGs 1.14–1.17 for any `backend/pg` or `backend/http` entries (not read this run).
- OpenTofu's pg backend docs (opentofu.org) as a comparison: has it fixed the `-1` lock or added history?
- nimbolus: does the Postgres storage backend keep versions? Read docs/storage.md tail and docs/auth.md (JWT issuer options).
- Lynx: verify locking/versioning in code and whether project is still maintained (no commits for 7.5 months).

## Looked for but not found

- Official HashiCorp statement labelling `pg` as "community" on the docs page (only CODEOWNERS evidence).
- Any merged fix for the shared `-1` creation lock (PR #35069 still open).
- State history in the `pg` backend (none — single row upsert).
- The exact Terraform release that introduced http-backend mTLS.
- Any http-backend server using SQLite storage.
- Release/activity data for a project named "lynx" other than Clivern/Lynx, or "tf-backend-http".
