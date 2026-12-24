# 第三轮评审：清单评审

> 目标版本：`main` 的 `b3582cb8`，spine SHA-256 `86e970c8…`。日期：2026-12-24。
> 评审者：CodeBuddy（经 PAL clink，由用户指定），配置模型和返回的用量记录均为 `deepseek-v4-pro`，退出码 0，无权限拒绝。
> 分隔线以下是评审原文，逐字保存。各条是否成立见 [review-r3-triage.md](review-r3-triage.md)。

---

I have completed my review. I verified the spine's claims against the repository (Terraform module, provider pin, testbed, T7910 cycle, PBS VM249, pve0/pve2 IPs, gateway, CI-only execution spine) and against the ticket and requirements. Findings follow.

---

## Gate verdict

**Pass with fixes** — the spine fixes the four-epic divergence points, ratifies the brownfield, and covers R1–R12, but AD-14's stated "Prevents" is not actually enforced by its Rule (one medium fix), plus two low-severity items.

## Findings (most severe first)

### 1. Medium — AD-14: "Prevents: 有人通过 API 关掉审计" is not enforced by its Rule

- **AD/section:** AD-14 (`architecture-openbao-secret-service.md:281-289`); the prevention claim is at line 284, the Rule at line 286.
- **What is wrong:** The Rule only declares the audit device in `server.hcl` (line 286). Declaring it there does **not** stop a privileged identity from running `DELETE /sys/audit/file` at runtime — OpenBao honors the delete immediately and only re-creates the device on the next reload/restart. Neither AD-4 (`iac-admin`/`operator`, lines 112-132) nor AD-9 (identity generation, lines 199-218) nor AD-15 (line 291-309) restricts `sys/audit/*` write on the two management identities, so the "Prevents" is aspirational. This weakens R5 (访问可追溯), which AD-14 binds (line 283). The second half of the "Prevents" (SIGHUP collision, line 284) *is* properly enforced by `openbao-reload.service` (line 287).
- **Smallest fix:** Add one rule clause: the `iac-admin` and `operator` policies deny `sys/audit/*` create/update/delete (audit mutation only via `server.hcl` + reload); or restate the "Prevents" to "API-disable is non-persistent (re-established on reload), with identity-level denial of `sys/audit/*`".

### 2. Low — AD-2 path B depends on a Jenkins "import 维护模式" the CI-only spine still marks "To add"

- **AD/section:** AD-2 (`architecture-openbao-secret-service.md:95`) vs `docs/architecture/ci-only-execution-architecture.md:192`.
- **What is wrong:** Path B states "Jenkins 可用后，用它的 `import` 维护模式把手动建的 VM 纳入 state". The CI-only spine's structural seed lists `Jenkinsfile-maintenance # To add: import/state/destroy/manual-playbook workflow` (ci-only-execution-architecture.md:192), i.e. the import lane does not exist yet. The reference is a forward dependency on a not-yet-built capability rather than a ratification of existing code. (The disaster-recovery *exception* itself is real — CI-only AD-9, lines 120-124 — only the `import` maintenance mode is unbuilt.)
- **Smallest fix:** Note in AD-2 that path B's state import requires the CI-only `Jenkinsfile-maintenance` lane to be delivered first, or list it as a path-B precondition.

### 3. Low — Production VM sizing is silent (decided neither, nor deferred, nor an open question)

- **AD/section:** Structural Seed / Deferred (`architecture-openbao-secret-service.md:377`, `409-419`).
- **What is wrong:** The spine defers VMID/IP and testbed reuse (line 409) but never states the production VM's CPU/RAM/disk. The existing testbed is 2 vCPU / 4 GB / 20 GB (`terraform/proxmox/openbao-testbed.tf:44-60`), but the production sizing is left for an epic to invent. It is not a cross-epic divergence point, but per the checklist a dimension the altitude owns should be decided, deferred, or an open question rather than absent.
- **Smallest fix:** Add the target sizing (or an explicit "sizing decided in epic-openbao-server" note) to the Structural Seed.

## Requirement coverage

| Req | Covered by | Verdict |
| --- | --- | --- |
| R1 (FR-1) 集中存储 | AD-8, AD-15, AD-16 | Covered |
| R2 (FR-2) 自动读取 | AD-9, AD-10 | Covered |
| R3 (FR-3) 只读自己的 | AD-8, AD-9 | Covered |
| R4 (FR-4) 增/改/轮换/吊销 | AD-11, AD-15 | Covered |
| R5 (FR-5) 访问可追溯 | AD-8, AD-14 | Covered, with AD-14 caveat (finding 1) |
| R6 (FR-6/INT-1) 接入规范 | AD-9, AD-10 | Covered |
| R7 (INT-2) 不可用行为 | AD-10, AD-11 | Covered |
| R8 (INT-3) Hermes 3s curl | AD-6, AD-7, AD-10, AD-16 | Covered |
| R9 (NFR-2) 物理机故障恢复 | AD-2 | Covered |
| R10 (NFR-3) 从零恢复+演练 | AD-2, AD-5, AD-12 | Covered |
| R11 (NFR-4) 自动启动 | AD-3, AD-5 | Covered |
| R12 (NFR-9) 邮件告警 | AD-13 | Covered |

## Ratification checks (against the codebase, all consistent)

- **Provider pin 0.118.1** — confirmed at `terraform/proxmox/versions.tf:11`; `tpm_state` is correctly marked as a planned addition (no `tpm` exists anywhere in `terraform/` today; module `variables.tf` has no `tpm_state`).
- **T7910 cycle** — Wed/Sat 23:45 confirmed at `homeassistant/packages/t7910-coordinator.yaml:188-196`; `input_boolean.t7910_keep_on` exists (line 208); PBS VM 249 on pve2 confirmed at `homeassistant/scripts/t7910_engine.py:44-48`.
- **pve0/pve2/gateway IPs** — 192.168.1.50 / .52 / .1 confirmed (`hardware/esphome/README.md:5`, `docs/guides/gateway-backup.md`).
- **Gateway stays OpenWrt/iStoreOS, Hermes not migrated** — the RouterOS migration is `已作废 (2026-12)` (`docs/planning/2026-11-17-gateway-routeros-migration.md:3`); Hermes containers still on the gateway (`scripts/gateway-backup/gateway-backup.sh:158-161`).
- **Testbed VM112/113** — confirmed at `terraform/proxmox/openbao-testbed.tf:1-18` (will-29 tags), matching the initiative.
- **CI-only disaster exception** — confirmed at `docs/architecture/ci-only-execution-architecture.md:120-124` (AD-9).
- **`mainpool`/`rpool` ZFS naming** — confirmed (`docs/learningnotes/2025-12-04-zfs-pool-migration-and-expansion.md:17-18`, `docs/guides/pve0-memory-rollout.md:7`).

## Missing input (reported explicitly)

- **`decisions-2026-12-18.md` is not present** — it is cited as a source in the spine (`architecture-openbao-secret-service.md:15`) and in the ticket (`initiative-openbao-secret-service.md:74`), but it is neither in my input directory nor anywhere under `source/` (no `_bmad-output/` directory exists in this checkout). I could not verify claims attributed to the decisions doc directly; I relied on the decisions summarized in the ticket's Notes (lines 81-92), which are self-consistent with the spine.

No permission failures were encountered; all authorized files were readable.
