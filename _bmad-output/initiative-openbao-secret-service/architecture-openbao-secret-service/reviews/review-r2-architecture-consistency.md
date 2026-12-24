# 第二轮评审：一致性对抗评审

> 目标版本：`main` 的 `c83d0290`，spine SHA-256 `645ca6cd…`。日期：2026-12-24。
> 评审者：CodeBuddy（经 PAL clink），配置模型和返回的用量记录均为 `deepseek-v4-pro`，退出码 0，无权限拒绝。codex 因额度用完未执行，换 provider 由用户决定。
> 分隔线以下是评审原文，逐字保存。各条是否成立见 [review-r2-triage.md](review-r2-triage.md)。

---

## Gate verdict

**Reject** — the spine has a critical recovery-path contradiction (AD-2 path A restores to the wrong node and strands the ≤1h RPO snapshot) and a critical single-writer gap for `ops-*` credentials; these and the watcher/credential-file two-owner clashes must be closed before the four epics can be built independently.

Inputs: spine read in full; brownfield confirmed (`ansible/roles/` is empty, `terraform/proxmox/openbao-testbed.tf` already adopts VMs 112/113 on pve0). No permission failures; the spine's own deferred items (VMID/IP, testbed reuse, DNS authorization) are the only missing inputs — listed at the end.

---

### Finding 1 — Path A restores to pve2, contradicting the single-node/pve0 invariant and stranding the ≤1h snapshot

- **Severity:** critical
- **ADs:** AD-2 (rule + 路径 A), AD-12 (snapshot location/sync), AD-7 (pve0 host source CIDR)
- **Units:** **server** epic deploys the one production instance "在 pve0 上" (AD-2 rule, obeying it literally). **recovery-drills** epic follows 路径 A step 2 literally — "在 pve2 上用 PBS 恢复整机" — restoring the VM onto the pve2 node.
- **Clash:** both obey AD-2's text verbatim, yet after recovery the production instance is on pve2, violating "生产实例只有一个，在 pve0 上". Worse, 路径 A step 3's "最新已验证快照" lives in `rpool/openbao-snapshots` on pve0 (AD-12) and is only synced to pve2 on Wed/Sat T7910 cycles — so the restore node has at best a ~4-day-old copy, blowing the ≤1h RPO that 路径 A is supposed to deliver. The pve0-host snapshot puller and probe (ops-backup bound to `192.168.1.50/32`, AD-7/AD-12/AD-13) would then point cross-node at a VM that no longer lives on pve0.
- **Consequence:** recovery either violates the single-node invariant or silently degrades RPO from ≤1h to ~4 days; the probe/puller credential bindings no longer match the actual source.
- **Smallest fix:** in AD-2 路径 A step 2, name the restore target — restore the VM **back onto pve0** when the pve0 host survives (the only case 路径 A covers); if pve0 itself is gone, that is 路径 B. Add an explicit step for copying the latest `latest-verified` snapshot from pve0 rpool to the restore node before step 3.

### Finding 2 — `ops-*` secret_id has no single writer; the issuance tag cannot name them

- **Severity:** critical
- **ADs:** AD-5 (运维身份的 secret_id 入 Vault), AD-9 (ops-* 由 openbao 角色单独定义；service_id 不得以 `ops-` 开头), AD-12 (ops-backup), AD-13 (ops-probe), AD-15 (单写方表缺 ops secret_id 行)
- **Units:** **server** epic's `openbao` role defines `ops-backup`/`ops-probe` AppRoles and policies (AD-9, obeyed literally). **backup-alerting** epic's `openbao-ops` role must put working `secret_id`/`role_id` files on pve0 for the snapshot puller and probe (AD-12/AD-13, obeyed literally).
- **Clash:** AD-15 gives a single writer only to "服务的 secret_id" via `deploy-openbao.yml --tags openbao_issue_secret_id -e service_id=<id>`; that tag takes a `service_id`, which AD-9 forbids from starting with `ops-`. So no AD mechanism issues, delivers, or rotates the `ops-*` secret_ids. AD-5 implies they sit static in Vault (never rotated), which contradicts AD-11's revocation/replay discipline. Both epics must therefore write the same credential material with no designated owner.
- **Consequence:** either both epics write the ops credentials (overwrite/divergence), or they are static-in-Vault and never rotated (violates AD-11), or backup-alerting cannot obtain them and its epic is blocked.
- **Smallest fix:** add an AD-15 row for `ops-*` secret_id + the credential files on pve0, naming a single writer and rotation flow (e.g. "`deploy-openbao-ops.yml` 签发并交付 ops-backup/ops-probe secret_id；openbao 角色只定义 AppRole/策略，不签发"), and give ops-probe the same `192.168.1.50/32` CIDR binding AD-12 already gives ops-backup.

### Finding 3 — the watcher is owned by both the server role and the backup-alerting epic

- **Severity:** high
- **ADs:** AD-13 (watcher checks + Resend mail), Structural Seed (`ansible/roles/openbao/` lists "watcher")
- **Units:** **server** epic installs the watcher (Structural Seed puts `watcher` inside the `openbao` role). **backup-alerting** epic's scope is explicitly "snapshots, probe, **watcher**, mail", and AD-13 defines what the watcher checks and that it emails via Resend.
- **Clash:** both obey the text literally and both own the same entity — the watcher systemd unit and its Resend credential. AD-15's single-writer table only covers OpenBao objects, so it does not adjudicate this.
- **Consequence:** two epics deploy/configure the same unit files and credential, racing or diverging on the watcher's mail/credential handling.
- **Smallest fix:** name one owner — either move `watcher` out of the `openbao` role into `openbao-ops` (or vice versa) and add a single-writer line for it, e.g. "watcher 由 openbao 角色安装，其检查项与邮件凭据由 openbao-ops 角色配置" — or assign it to exactly one epic.

### Finding 4 — the secret_id tag installs files that AD-15 row 8 assigns to the service owner

- **Severity:** high
- **ADs:** AD-15 rows 7 & 8, AD-16 (Hermes 切换由 Hermes 项目执行), AD-10 / Consistency Conventions (role_id/secret_id files)
- **Units:** **service-access** epic's `openbao_issue_secret_id` tag — AD-15 row 7 says the same tag "先装新的再吊销旧的", i.e. it writes the credential files onto the service host. **Hermes project** (a separate owner per AD-16) — AD-15 row 8 says "交付给服务端的凭据文件 — 服务所有者（Hermes 项目）— 服务所有者".
- **Clash:** both obey AD-15 literally yet both write the same `role_id`/`secret_id` files on the Hermes host. The tag "installs new" (row 7) while the service owner "owns" the files (row 8), with no stated boundary; Consistency Conventions only says location is the owner's choice, not who writes.
- **Consequence:** rotation can be undermined — Hermes' file ownership and the tag's install-new/revoke-old step overwrite each other, so a "revoked" secret_id file may persist or a new one never land.
- **Smallest fix:** reconcile rows 7/8 — make the tag the sole writer of the files (service owner decides only location/UID per Consistency Conventions), or make the service owner the sole writer and reduce the tag to issuing the secret_id in OpenBao only.

### Finding 5 — AD-12 retention requires daily snapshots that no specified job produces

- **Severity:** medium
- **ADs:** AD-12
- **Units:** (no pair — this is a "steps followed literally cannot work" defect) the only producer specified is "pve0 宿主上的定时器，每小时一次", but the retention policy demands "48 份小时快照，加 14 份日快照".
- **Clash/consequence:** following AD-12 literally, no daily snapshot is ever created, so the "14 份日快照" tier is empty and the retention/cleanup logic has no rule for producing or promoting them.
- **Smallest fix:** AD-12 must state how daily snapshots are produced (e.g. a separate daily timer, or promotion of a designated hourly snapshot), or drop the daily tier.

### Finding 6 — offline escrow goes stale when the seal key or recovery key is rotated

- **Severity:** medium
- **ADs:** AD-3 (seal key 轮换 previous_key*), AD-4 (recovery key via `sys/rotate/recovery/init`), AD-5 (offline escrow 只放 seal key + recovery key), AD-15 (recovery key "按需重新生成"), AD-2 路径 B (seal key 取自 Vault/离线托管)
- **Units:** **server** epic rotates the seal key (AD-3) and regenerates the recovery key (AD-4/AD-15) on the live instance. **recovery-drills** epic maintains the age-encrypted offline escrow (AD-5) and reads it in 路径 B and the emergency generate-root path.
- **Clash:** both keys can change at runtime, but AD-5 describes the escrow as a one-time file creation and never states that every seal-key rotation or recovery-key regeneration re-escrows the offline age files. AD-15's recovery-key row ("同一流程，按需重新生成") makes no mention of updating the escrow.
- **Consequence:** the escrowed recovery/seal key drifts from the live key, so the AD-4 emergency path or 路径 B can fail exactly when needed.
- **Smallest fix:** AD-5 must state that every seal-key rotation and recovery-key regeneration atomically re-escrows the offline age files (and name which epic performs it), so escrow and live keys stay in lockstep.

### Finding 7 — emergency generate-root mutates `server.hcl` that the role manages declaratively

- **Severity:** low
- **ADs:** AD-4 (临时 listener + `disable_unauthed_generate_root_endpoints=false`), AD-14 (audit/config 只声明在 `server.hcl`), Structural Seed (`openbao` role owns `server.hcl`)
- **Units:** **server** epic's role renders `server.hcl` declaratively. **recovery-drills** epic's emergency path (AD-4) temporarily edits the listener and the generate-root flag in `server.hcl`.
- **Clash:** two state-mutation paths over the same file — a re-run of the declarative role during/after an emergency reverts the temporary listener/flag mid-recovery, or the temporary edit is left behind after step 4's "撤掉临时配置" fails.
- **Consequence:** the emergency path can be silently defeated by a role re-apply, or leave a reduced-security config in place.
- **Smallest fix:** AD-4/AD-14 must specify that the emergency listener/flag is applied out-of-band (e.g. via a separate drop-in or runtime call), not by editing the role-managed `server.hcl`, and that re-running the role must not revert it.

### Finding 8 — the watcher is omitted from AD-5's systemd-credential list

- **Severity:** low
- **ADs:** AD-5 (定时服务用 systemd 加密 credential 拿凭据: "lego、探测、快照拉取"), AD-13 (watcher 发 Resend 邮件), AD-5 (Resend API key 入 Vault)
- **Units:** **backup-alerting** epic's watcher sends mail via Resend, but AD-5's credential mechanism list omits it, so the watcher has no specified way to obtain the Resend key without violating "明文只经过管道/内存".
- **Consequence:** the watcher either hardcodes/leaks the Resend key or lacks a working credential path.
- **Smallest fix:** add `watcher` to AD-5's systemd-credential list (or state its equivalent mechanism).

---

## Missing inputs / permission status

- **No permission failures** — read access to both the spine and the brownfield was available.
- **Missing inputs (already deferred in the spine, blocking server/recovery-drills work):**
  - Production VM **VMID/IP** and the **reuse-testbed decision** are gated on WILL-29; `terraform/proxmox/openbao-testbed.tf` already owns VMs 112/113, so the server epic cannot choose new-VM-vs-adopt until that resolves without risking two OpenBao instances on pve0 (AD-2 single node).
  - `openbao.willfan.me` LAN/tailnet DNS changes require user authorization (Deferred), which the server epic's AD-6 canonical-URL/TLS work depends on.
- **Unverified assumption (flagged in the spine itself, not a version judgment):** 路径 A step 2 asserts cross-node restore auto-unseals via restored tpmstate, while the Deferred section states this is unverified and must be proven in the first drill — treat path A's RTO≤1h as contingent until then.
