---
type: initiative
title: 本地 secret 服务（OpenBao 生产化）
parent: none
sources:
  - _bmad-output/initiative-openbao-secret-service/requirements-2026-12-18.md
  - _bmad-output/initiative-openbao-secret-service/decisions-2026-12-18.md
companions:
  - _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md
  - docs/architecture/openbao-secret-service.md
after: []
risk: high
---

# 本地 secret 服务（OpenBao 生产化）

## Description

把 OpenBao 做成 homelab 的本地、自托管 secret 服务，替代云端的 Bitwarden Secrets Manager，让 secret 不再以明文散落在各台机器上，并把 Hermes 网关作为第一个接入方。现有的 WILL-29 测试床（VM112/113）处于 sealed 状态，证书已过期，解封材料以明文存在用户 Mac 上，从没做过恢复验证，也没有任何服务接入。核查细节见 decisions-2026-12-18。

## Outcome

运维者有了一套不依赖云服务的 secret 服务：Hermes 网关从这里取 `API_SERVER_KEY`；重启和故障恢复不需要人工找材料；从零恢复经过实测（requirements NFR-2、NFR-3、NFR-4、INT-3）。

## Requirements

- R1 (FR-1): 运维者能在一处集中存储和管理家庭基础设施的 API key、token、密码等 secret。
- R2 (FR-2): 已接入的服务能自动按需读取自己的 secret，全程无人工介入。
- R3 (FR-3): 一个服务的凭据读不到其他服务的 secret，越权读取被拒绝。
- R4 (FR-4): 运维者能对 secret 新增、更新、轮换和吊销，吊销后旧凭据立即失效。
- R5 (FR-5): 每次 secret 访问都能查到是谁、何时、访问了哪个 secret。
- R6 (FR-6, INT-1): 有一份统一的接入规范，写明服务如何获取凭据、如何读取 secret、凭据如何轮换，新服务按它即可接入。
- R7 (INT-2): 接入规范写明 secret 服务不可用时客户端的预期行为。
- R8 (INT-3): Hermes 网关能用一条只依赖 curl 的命令，在 3 秒内以 `KEY=VALUE` 格式取到 `API_SERVER_KEY`；Hermes 侧的接入由 Hermes 项目完成。
- R9 (NFR-2): 任一台物理机故障时，有写明步骤和目标恢复时间的恢复方式。
- R10 (NFR-3): 备份可靠，能从零恢复，恢复流程经过实际演练并有记录。
- R11 (NFR-4): 日常重启和故障恢复后服务自动可用，不需要从用户电脑上的明文文件取材料。
- R12 (NFR-9): 服务不可用、证书即将到期、备份失败时，运维者收到邮件告警。

## Constraints

- 运行不依赖任何外部云服务（NFR-1）。
- secret 服务自身的启动和恢复，不能依赖它自己保管的 secret（NFR-5）。
- 根凭据和解封材料的保管安全、可恢复，不以明文存放（NFR-6）。
- 所有访问都经过有效加密，客户端能验证服务端身份（NFR-7）。
- 只在家庭内网和 tailnet 内可达，不暴露到公网（NFR-8）。
- 通过 IaC 可重复部署；secret 不以明文进入代码仓库。仓库是公开的，凭据和员工信息都不写入（NFR-10，AGENTS.md）。
- `terraform/proxmox` 只在 Jenkins 上运行；apply、部署、提交、推送等外部写入都要单独授权（AGENTS.md）。
- 网关（N100，192.168.1.1）上的 DNS、防火墙、路由和安装改动，一律先征得用户同意（用户既定规则）。

## Done when

- Hermes 网关在生产中从 OpenBao 取到 `API_SERVER_KEY`，N100 上不再有该 key 的明文。
- 重启 OpenBao 所在 VM 后，服务无人工介入自动恢复可用。
- 从零恢复演练完成，有实测耗时，且在目标恢复时间以内。
- 服务不可用、证书即将到期、备份失败三类告警各实测触发一次，运维者收到了邮件。
- 接入规范已发布在 `docs/` 中，写明了凭据获取、读取、轮换和服务不可用时的客户端行为。

## Boundaries

- 不做：Hermes 侧的接入实现（在 Hermes 项目做，INT-3）；公网暴露（NFR-8）。
- Touch point: Hermes 网关 — 使用本 initiative 提供的取值方式和凭据；owner: Hermes 项目。
- Touch point: 测试床 VM112/113 — 供 WILL-5 使用，WILL-5 搁置期间保持原样；owner: WILL-5。
- Must not change: RemoteCC 的 `wsctl` 及其 BWS 凭据流程。
- Touch point: N100 网关 DNS（dnsmasq）— 规范名称的 LAN 解析；改动需用户授权；owner: epic-openbao-server。
- Touch point: tailnet ACL（`tag:openbao`）— tailnet 侧访问；改动需用户授权；owner: epic-openbao-server。
- Touch point: `terraform/modules/proxmox-vm` — 加可选 `tpm_state`；RemoteCC 按 SHA 钉用，不改写历史；owner: epic-openbao-server。
- Touch point: T7910 周期（HA 调度器、vzdump 作业、pve2 同步）— 加入生产 VM 和快照目录；owner: epic-openbao-backup-alerting。
- Tracer path: 运维者写入 secret → OpenBao 存储并记审计 → Hermes 用自己的凭据经 curl 取到 `API_SERVER_KEY` → 备份落到另一台物理机 → 从零恢复演练。

## References

- requirements — _bmad-output/initiative-openbao-secret-service/requirements-2026-12-18.md, FR-1 至 FR-6、NFR-1 至 NFR-10、INT-1 至 INT-3
- decisions — _bmad-output/initiative-openbao-secret-service/decisions-2026-12-18.md, 现状核查、用户决策
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-1 至 AD-16
- design — docs/architecture/openbao-secret-service.md
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-9（路径 B 的灾备例外）

## Notes

- Decision: 2026-12-18 TLS 用公网 ACME 证书（Let's Encrypt DNS-01，Cloudflare 域名）。续期依赖外部服务可以接受，因为运行时不依赖。
- Decision: 2026-12-18 告警渠道为邮件。
- Decision: 2026-12-18 测试床 VM112/113 的去留，等 WILL-29 原定测试做完再定。
- Decision: 2026-12-18 走 BMad；架构用 Fast path；另写一份中文设计文档放在 `docs/architecture/`。
- Decision: 2026-12-18 RPO 分两档：VM 或存储池故障时 ≤1 小时；pve0 整机损失时最多约 4 天（pve2 不常开，用户选择放宽 RPO）。
- Assumption: RTO 目标为 1 小时以内；NFR-2 只说"可接受"，没给数值。
- Assumption: 第一期只覆盖 IaC 基础设施类 secret 和 Hermes。RemoteCC 存在 BWS 里的凭据由私有仓库的 `wsctl` 管理，不在本 initiative 内。
- Decision: 2026-12-18 WILL-29 原定测试由用户在 Multica 单独执行，不在本 initiative 内。
- Decision: 2026-12-18 拆为 4 个 epic，按一起交付部署的能力切分：server → service-access → backup-alerting → recovery-drills。因为 `openbao` 角色被前三个 epic 共用，所以线性依赖。
- Decision: 2026-12-18 审计全部失败时拒绝请求的实证，放在 epic-openbao-server 的验证里。
- Decision: 2026-12-24 架构终稿经第二轮评审后修订（reviews/review-r2-triage.md），AD 编号不变；路径 A 按 pve0 宿主是否在线分为 A1 和 A2。
- Decision: 2026-12-24 架构按第三轮评审修订（reviews/review-r3-triage.md），AD 编号不变：补上恢复后的对账步骤、seal key 轮换步骤和写入方、`iac-admin` 证书有效期。
- Decision: 2026-12-25 生产 VM 新建，不复用测试床，不等 WILL-29。
- Decision: 2026-12-25 seal key 与 recovery key 的备份改为存 Bitwarden 个人库和 Apple 密码，取代 age/YubiKey 离线托管；用户接受不再有离线的实体备份。
- Decision: 2026-12-25 不在内网的 tailnet 设备解析规范名称，本期不做；8200 对获准的 tailnet 设备开放不变。
- Decision: 2026-12-25 用户搁置 WILL-5（集中式认证与授权平台），等生产 OpenBao 上线后再决定是否继续；测试床 VM112/113 的去留随它定。取代 2026-12-18 关于 WILL-29 的两条决定：WILL-29 只是搭建测试床，2026-10-09 已完成，没有待做的测试。
