# Digest: pg / s3 / http backend, round 2 (focused)

Researcher digest, accessed 2026-12-16. Primary sources only: hashicorp/terraform release-branch CHANGELOGs and source at branch `v1.17`, the Terraform docs source (web-unified-docs `v1.17.x`), the hashicorp/terraform issue tracker, and the nimbolus/terraform-backend repository, release notes and docs at tag `v0.3.0`.

Note: branch `v1.17` is the head of the 1.17 release line (1.17.3, 2026-12-02, plus unreleased 1.17.4), not exactly tag v1.17.1. 1.17.1 to 1.17.3 have no backend-related changelog entries (claim 1), so the code read here should match what 1.17.1 ships. That is an inference, not a tag-level diff.

## Claims

1. **claim**: The 1.17 CHANGELOG (1.17.0 to 1.17.3, plus unreleased 1.17.4) has no entry about the `pg`, `s3`, `http` or `local` backends, state locking, `-migrate-state`, `force-unlock`, serial/lineage, or the state format. The only "backend" mentions are in EXPERIMENTS (`backend` blocks in `terraform test` run blocks, alpha builds only). 1.17.3 is dependency bumps plus Go 1.26.11.
   source: https://raw.githubusercontent.com/hashicorp/terraform/v1.17/CHANGELOG.md | publisher: HashiCorp | pub_date: 2026-12-02 (1.17.3) | confidence: high | class: version-compat

2. **claim**: The 1.16 CHANGELOG (1.16.0 on 2026-08-26 to 1.16.7 on 2026-10-22) has no entry about the backends, state locking, migration or the state format. The nearest entries: 1.16.0 "stores planned private data for providers" (plan/apply, not the state-file format), and the 1.16.x patch for the HTTP/2 CVE-2026-78669, which concerns registry traffic. "lock" hits in 1.16 are about the provider dependency lock file only.
   source: https://raw.githubusercontent.com/hashicorp/terraform/v1.16/CHANGELOG.md | publisher: HashiCorp | pub_date: 2026-10-22 | confidence: high | class: version-compat

3. **claim**: 1.15.0 (2026-04-29) has the relevant entries:
   - `backend/http`: "Return conflicting lock info from HTTP backend instead of the lock that failed to be taken" (#38144).
   - `states`: a fix for Terraform not detecting that two states had different output values, which "may have caused issues in specific circumstances like backend migrations" (#38181).
   - `backend/s3`: support for authentication via `aws login` (#37976).
   - UPGRADE NOTE, `backend/s3`: `AWS_USE_FIPS_ENDPOINT` and `AWS_USE_DUALSTACK_ENDPOINT` now accept only `true`/`false` (#37601).
   - `validate` now checks the `backend` block (#38021). 1.15.1 removed the attribute validation inside `backend` blocks because it broke `-backend-config` workflows (#38466).

   Implication: 1.14.4 lacks the #38181 migration-related state comparison fix and the #38144 http lock-info fix. Prefer doing `-migrate-state` with 1.16 or 1.17.
   source: https://raw.githubusercontent.com/hashicorp/terraform/v1.15/CHANGELOG.md | publisher: HashiCorp | pub_date: 2026-04-29 (1.15.0), 2026-08-19 (1.15.9) | confidence: high | class: version-compat

4. **claim**: 1.14.4 (2026-01-28) fixed "nil pointer dereference crash during `terraform init` when the destination backend returns an error" (#38027), which matters for `init -migrate-state`. No other 1.14.x entry touches the pg/s3/http/local backends or locking. The 1.14 line's last release is 1.14.9 (2026-04-20).
   source: https://raw.githubusercontent.com/hashicorp/terraform/v1.14/CHANGELOG.md | publisher: HashiCorp | pub_date: 2026-04-20 | confidence: high | class: version-compat

5. **claim**: At v1.17, the state reader (`internal/states/statefile/read.go`) switches only on the state **format** `version` (0 to 4; 4 is current). It rejects only an unknown format version ("The state file uses format version %d, which is not supported by Terraform %s…"). `terraform_version` is only sniffed to make that error message better. No changelog in 1.14 to 1.17 mentions a state format change. So state written by 1.17 (format 4) should stay readable by 1.14. The reader has no newer-`terraform_version` refusal, and a GitHub code search for `TerraformVersion.GreaterThan` / "which is newer than current" in the repo returned nothing. Caveat: I read only `read.go` and `version4.go`, not every code path, and did no live test.
   source: https://raw.githubusercontent.com/hashicorp/terraform/v1.17/internal/states/statefile/read.go ; https://raw.githubusercontent.com/hashicorp/terraform/v1.17/internal/states/statefile/version4.go | publisher: HashiCorp | pub_date: branch head as of 2026-12-16 | confidence: medium | class: version-compat

6. **claim**: In the `pg` backend, `RemoteClient.Client` is a `*sql.DB` pool. `backend.go` opens it with `sql.Open("postgres", connStr)` and never calls `SetMaxOpenConns`, `db.Conn()` or a transaction. `Lock` runs `SELECT id, pg_try_advisory_lock(id), pg_try_advisory_lock(-1) …` and then `pg_advisory_unlock(-1)` through `c.Client.QueryRow`. `Unlock` runs `SELECT pg_advisory_unlock(<id>)` through another `c.Client.QueryRow`. The result is scanned into `didUnlock`, but `false` is never checked. Session-level advisory locks belong to the connection that took them. So the source does not guarantee that Unlock (or the `-1` release inside Lock) runs on the same pooled connection. If it lands on another one, the unlock silently returns false and the lock stays held until that connection closes, normally when the Terraform process exits. This is inferred from the code and from PostgreSQL advisory-lock semantics; I found no issue reporting it.
   source: https://raw.githubusercontent.com/hashicorp/terraform/v1.17/internal/backend/remote-state/pg/client.go ; https://raw.githubusercontent.com/hashicorp/terraform/v1.17/internal/backend/remote-state/pg/backend.go | publisher: HashiCorp | pub_date: branch head as of 2026-12-16 | confidence: medium (code facts high; the failure scenario is inferred) | class: lock-behaviour

7. **claim**: Official pg docs: locking uses Postgres advisory locks, and "`force-unlock` is not supported, because these database-native locks will automatically unlock when the session is aborted or the connection fails". Outstanding locks are inspected via `pg_locks`. Configuration: `conn_str` or `PG_CONN_STR`, the "standard libpq environment variables", and `PG_SCHEMA_NAME` / `PG_SKIP_SCHEMA_CREATION` / `PG_SKIP_TABLE_CREATION` / `PG_SKIP_INDEX_CREATION`. The docs recommend env vars for credentials, because `-backend-config` values land in `.terraform` and plan files.
   source: https://raw.githubusercontent.com/hashicorp/web-unified-docs/main/content/terraform/v1.17.x/docs/language/backend/pg.mdx | publisher: HashiCorp | pub_date: v1.17.x docs as of 2026-12-16 | confidence: high | class: lock-behaviour / security

8. **claim**: The pg backend depends on `github.com/lib/pq v1.10.3` (indirect) at v1.17. I did **not** verify that `sslmode=verify-full` and `PGSSLROOTCERT` / `sslrootcert` work with this lib/pq version. It is an unverified belief that lib/pq supports `verify-full` and the `sslrootcert` parameter; check lib/pq v1.10.3 `conn.go`/`ssl.go`. Open issues #29284 ("Replace lib/pq by jackc/pgx") and #29518 (GSSAPI) suggest the driver has not changed in years.
   source: https://raw.githubusercontent.com/hashicorp/terraform/v1.17/go.mod ; https://github.com/hashicorp/terraform/issues/29284 | publisher: HashiCorp | pub_date: 2026-12-16 / 2021-08-02 | confidence: medium (version fact high; TLS capability unverified) | class: security

9. **claim**: Every workspace in one pg database shares the advisory lock key `-1`, which Lock takes briefly during workspace creation. Open issue #33217 (2023, Terraform 1.4.5): a held `pg_try_advisory_lock(-1)` makes `plan` in an unrelated schema fail with "Cannot lock workspace; already locked for workspace creation". #31445 (open) asks for per-schema locking. The v1.17 Lock code still uses the global `-1`, so this behaviour is current.
   source: https://github.com/hashicorp/terraform/issues/33217 ; https://github.com/hashicorp/terraform/issues/31445 | publisher: HashiCorp GitHub | pub_date: 2023-05-19 / 2022-07-15 (both open as of 2026-12-16) | confidence: high | class: lock-behaviour

10. **claim**: Other open pg issues: #32075, lock info always shows `user@localhost` as holder (cosmetic, makes diagnosis harder); #30612, the Postgres schema is not used for the ID generator; #35320, no custom table name. I found no issue about pgbouncer, and none about "lock not released".
    source: https://github.com/hashicorp/terraform/issues?q=label%3Abackend%2Fpg | publisher: HashiCorp GitHub | pub_date: various, accessed 2026-12-16 | confidence: high | class: ops

11. **claim**: nimbolus/terraform-backend v0.3.0 was released 2026-11-17, after v0.3.0-rc.1 (2026-11-05) and v0.2.4 (2026-10-28). The cadence is about 6 releases in 2026. License BSD-3-Clause, 75 stars, not archived, last push 2026-12-14. The README still carries the disclaimer: "early development state and not tested extensively for bugs and security issues".
    source: https://github.com/nimbolus/terraform-backend/releases/tag/v0.3.0 ; https://github.com/nimbolus/terraform-backend | publisher: nimbolus | pub_date: 2026-11-17 | confidence: high | class: maintenance

12. **claim**: The v0.3.0 breaking change (#56): before v0.3.0, project and state name were joined with `-` and hashed, so `a-b/c` and `a/b-c` collided. With JWT, a token for project `a` could reach state `c` of project `a-b`. v0.3.0 stores states under an unambiguous name with metadata. The upgrade needs downtime: back up storage, make sure no run is in progress (old locks are ignored by the new version), and stop all old instances before starting the new one. A state migrates only on the next locking run (plan/apply), not on `state pull` or `-lock=false`. `terraform-backend check-migration` lists unmigrated states. A downgrade needs the backup. Other fixes in v0.3.0: request body limits applied after auth, HTTP server timeouts, atomic fs writes, rejecting DELETE of a locked state, no panic on short ciphertexts, and dependency bumps for known vulnerabilities.
    source: https://github.com/nimbolus/terraform-backend/releases/tag/v0.3.0 ; https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/docs/migration.md | publisher: nimbolus | pub_date: 2026-11-17 | confidence: high | class: maintenance / security

13. **claim**: nimbolus modules:
    - Storage: `fs` (default, atomic temp-file plus rename since v0.3.0), `s3` (any S3-compatible store via the MinIO SDK; no WORM needed), `postgres` (table `states`).
    - Locks: `local` (in-memory map; "if the Terraform backend server crashes, the lock information will be lost"; single instance only), `redis`, `postgres` (table `locks`).
    - KMS: local AES key (generated and the server exits if no key is given), Vault KV v2, Vault Transit.

    The stored object is JSON with unencrypted metadata (project, state, `last_updated`, `terraform_backend_version`) and the encrypted state in `data`. Storage readers see project and state names but not contents.
    source: https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/README.md ; https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/docs/storage.md ; https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/docs/lock.md | publisher: nimbolus | pub_date: 2026-11-17 | confidence: high | class: ops / security

14. **claim**: nimbolus does not keep state history or versions. The docs describe one object per state (`v1-<hash>.tfstate`), replaced on each write; no versioning feature is documented. History would have to come from the storage layer (for example S3 bucket versioning, or fs/PG backups). This is an inference from the absence of any history feature in the README and storage docs.
    source: https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/docs/storage.md | publisher: nimbolus | pub_date: 2026-11-17 | confidence: medium | class: backup

15. **claim**: The nimbolus Postgres lock is a row in table `locks` (`state_id`, `lock_data`): INSERT on lock, `DELETE … WHERE state_id=$1 AND lock_data=$2` on unlock. No TTL or session binding shows up in the grep. So a lock outlives a crash of the Terraform client or the server, and needs `terraform force-unlock`. `FORCE_UNLOCK_ENABLED` defaults to `true`. This is the opposite of the pg backend's session-scoped advisory locks (claim 7). Inference from a grep of `pkg/lock/postgres/postgres.go`; the full file was not read.
    source: https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/pkg/lock/postgres/postgres.go ; https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/README.md | publisher: nimbolus | pub_date: 2026-11-17 | confidence: medium | class: lock-behaviour

16. **claim**: nimbolus auth, TLS, paths and image:
    - Auth is chosen by the HTTP basic username: `basic` or `jwt`. With `basic`, the password plus the state path are hashed into the storage name, so "the server can be used by everyone, who has access to the API endpoint". The docs say basic auth is for secure or testing environments only, and changing the password orphans the state. With `jwt`, an OIDC issuer (Vault identity by default) issues tokens with a `terraform-backend` claim `{project, state}`, where `*` means all states of a project.
    - TLS is built in (`TLS_KEY` / `TLS_CERT`; plain HTTP if neither is set), or the server can sit behind a reverse proxy.
    - The state URL is `/state/<project-id>/<state-name>`, and `lock_address` / `unlock_address` are required: writes to an unlocked state are rejected, so `-lock=false` runs can only read.
    - Container image: `ghcr.io/nimbolus/terraform-backend:0.3.0`.
    source: https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/README.md ; https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/docs/auth.md ; https://raw.githubusercontent.com/nimbolus/terraform-backend/v0.3.0/docs/migration.md | publisher: nimbolus | pub_date: 2026-11-17 | confidence: high | class: security / ops

17. **claim**: The `local` backend on Unix locks with POSIX `fcntl` (`syscall.FcntlFlock`, `F_SETLK`), not `flock`. The source comment says only "hopefully some campatibility over NFS and CIFS", so NFS safety is not guaranteed; it depends on the NFS lock manager (NLM/NFSv4).
    source: https://raw.githubusercontent.com/hashicorp/terraform/v1.17/internal/states/statemgr/filesystem_lock_unix.go | publisher: HashiCorp | pub_date: branch head as of 2026-12-16 | confidence: high (mechanism) / low (NFS safety) | class: lock-behaviour

## Leads worth chasing

- **pg pooled-connection unlock**: run a quick empirical test. Hold a pg lock in a long `terraform apply`, then check `pg_locks` after a normal finish versus a crash. Also check how many connections the pool really opens during one run; database/sql reuses idle connections, so in practice the same one may be reused. That would settle whether claim 6 is a real risk or only theoretical.
- **lib/pq v1.10.3 TLS**: read `ssl.go` / `conn.go` at that tag to confirm `sslmode=verify-full`, `sslrootcert`, and that the `PGSSLROOTCERT` / `PGSSLMODE` env vars are honoured.
- **State compatibility**: do a live round trip (1.17.1 writes, 1.14.4 runs `plan` and `state pull`) to confirm claim 5 beyond the code read.
- **nimbolus**: read the full `pkg/lock/postgres/postgres.go` to confirm there is no TTL. Read `docs/clients.md` for Postgres/Redis TLS options. Check whether `STORAGE_S3_*` supports a custom CA for self-hosted S3 such as MinIO or Garage.
- **s3 backend with `use_lockfile`**: none of the 1.14 to 1.17 changelogs mention it. Round 1 or a separate pass should confirm its status and whether self-hosted S3 supports conditional writes (`If-None-Match`).

## Looked for but not found

- Any 1.14 to 1.17 changelog entry on `pg`, `local`, `-migrate-state`, `force-unlock`, serial/lineage handling, or a state format version change. There are none; the format is still v4.
- Any newer-`terraform_version` refusal in the v1.17 state reader. None was found in `read.go`, and code search returned nothing.
- Issues titled "pg backend lock not released" or about pgbouncer in hashicorp/terraform. A label search on `backend/pg` and a keyword search found none.
- A `SetMaxOpenConns(1)` call or connection pinning in the pg backend. There is none in `backend.go` or `client.go`.
- A state history or versioning feature in nimbolus/terraform-backend. None is documented.
