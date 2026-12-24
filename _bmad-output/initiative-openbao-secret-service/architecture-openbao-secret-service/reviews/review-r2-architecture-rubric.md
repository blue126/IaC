# 第二轮评审：清单评审

> 目标版本：`main` 的 `c83d0290`，spine SHA-256 `645ca6cd…`。日期：2026-12-24。
> 评审者：CodeBuddy（经 PAL clink），配置模型和返回的用量记录均为 `deepseek-v4-pro`，退出码 0，无权限拒绝。codex 因额度用完未执行，换 provider 由用户决定。
> 分隔线以下是评审原文，逐字保存。各条是否成立见 [review-r2-triage.md](review-r2-triage.md)。

---

All three inputs read successfully; the brownfield codebase is readable and I found the cited docs (`docs/planning/2026-11-17-gateway-routeros-migration.md`, `homeassistant/packages/t7910-coordinator.yaml`, `docs/architecture/ci-only-execution-architecture.md`, `docs/architecture/homelab-iac-architecture.md`, `terraform/proxmox/*`, `terraform/modules/proxmox-vm/*`, `ansible/inventory/*`). No missing inputs, no permission failures. Version-currency claims (OpenBao 2.7.4, lego 5.10.3, provider `tpm_state` support, Let's Encrypt 64-day certs) are out of scope per the brief.

---

## Gate verdict

**Pass with fixes** — spine 结构完整、16 条 AD 全部可执行、R1–R12 全部绑定，但恢复维度与快照存储落在已核实的 brownfield 事实上存在两处高危缺口，需修正后再视为干净通过。

---

## Findings（按严重度排序）

### F1 — High — AD-12（及 AD-2 的 1 小时 RPO 档）把快照放到一个无冗余、已 91% 占满的系统盘上

- **What's wrong:** AD-12（spine 226–232 行）要求把每小时 Raft 快照写到 pve0 的 `rpool/openbao-snapshots`，保留 48 份小时 + 14 份日快照；AD-2（69 行）又把"VM 或 mainpool 故障 ≤1 小时"这档 RPO 的恢复源押在 `rpool 上的每小时快照`。但代码库已核实的现状是：`rpool`（存储 ID `local-zfs`）是**单块** WD Blue SA510 1TB、**没有冗余**，且因 Time Machine 卷 800GiB reservation，PVE 已显示 **91% 占用**（`docs/architecture/homelab-iac-architecture.md:769`；同文 768 行也说明 `mainpool` 才是 2×990 PRO 的冗余镜像）。把持续增长的快照归档放到一个几乎满的非冗余系统盘上，既可能写满 OS 盘，又让"1 小时 RPO"这档本身的载体没有冗余（`mainpool` 故障时快照虽在另一块盘，但 `rpool` 单盘坏掉时快照与 OS 一起丢失）。
- **Smallest fix:** 明确这档 RPO 的物理假设：要么为快照在 pve0 之外另建冗余数据集/池，要么在 AD 里显式承认 `rpool` 单盘无冗余 + 91% 占用这一已接受风险，并把 AD-13 的磁盘告警从"事后告警"升级为容量准入（部署前校验 `rpool` 可用空间 ≥ 保留策略所需）。

### F2 — High — AD-2 的两条恢复路径没有一一对应到两档 RPO，且路径 A 依赖一个尚不存在的 PBS 整机镜像

- **What's wrong:** AD-2（62–83 行）声明两档 RPO（`VM 或 mainpool 故障 ≤1h` / `pve0 整机损失 ~4 天`）和两条路径（A"单机故障"、B"整机备份也不可用"），但映射不清：路径 A 的步骤 2 是"在 pve2 上用 PBS 恢复整机"——这是 pve0 整机损失（4 天档）的做法，而非"mainpool 故障、pve0 仍在线"（1 小时档）的做法；同时没有写明 1 小时档的恢复源 `rpool` 每小时快照只有在 pve0 仍在线时才可读，也没有写明 pve0 整机损失时"最新已验证快照"实际是 pve2 每周期同步的那份（4 天旧）。更关键的是，路径 A 步骤 2 直接假设存在生产 VM 的 PBS 整机镜像，但代码库现状是 pve0 的 PBS vzdump 作业 `enabled=0`、无周期备份（`homelab-iac-architecture.md:771,773`），生产 VM 进入 T7910 引擎每 3–7 天的 vzdump（作业 `69f0f583`）只是 AD-12（232 行）里 epic-backup-alerting 的未来改动。在该改动落地且跑完第一轮之前，路径 A 根本没有可用于恢复的生产 VM 镜像。
- **Smallest fix:** 把每档 RPO 显式绑定到一条命名路径并写明快照来源位置；把"生产 VM 已是 T7910 vzdump 成员且已有首个已验证 PBS 镜像"列为 4 天档 RPO 的前置条件（或至少作为路径 A 的前置门）。

### F3 — Medium — AD-2 路径 B"从 Mac 执行"与 `terraform/proxmox` 的 Jenkins-only 守卫冲突

- **What's wrong:** 路径 B（78 行）说"走灾备例外（CI-only 架构 AD-9），从 Mac 执行"，步骤 1"在可用节点上新建 VM"隐含 Terraform；但 `terraform/proxmox/versions.tf:24-31` 有 `state_host_guard` 输出，其 precondition 要求状态文件存在于 Jenkins 控制器的 `/var/lib/jenkins/terraform-state/iac-proxmox-lab/terraform.tfstate`，Mac 上永远不满足，`terraform plan` 必然失败。spine 引用了 CI-only AD-9 的灾备例外，却没有交代这个根如何在 Mac 上越过守卫（或改为手动 `qm create` + 事后 state 导入）。
- **Smallest fix:** 在路径 B 里写明 Terraform 这一步的机制——要么说明用 `scripts/refresh-terraform-state.sh` 拷贝状态并在等价路径满足守卫，要么明确"新建 VM"是手动 `qm create`，Terraform state 的 `import` 对账由 Jenkins（而非 Mac）完成。

### F4 — Low — Deferred 的 `openbao.willfan.me` 解析引用了已作废的"迁移后 AdGuard"

- **What's wrong:** Deferred（375 行）写"现在用网关 dnsmasq，迁移后用 AdGuard 重写"。但 RouterOS→AdGuard 迁移已于 2026-12 作废，网关继续用 OpenWrt（`docs/planning/2026-11-17-gateway-routeros-migration.md:3`），且 AdGuard 今天已作为 dnsmasq 上游存在、用户本就在 AdGuard 里维护静态 DNS 重写（同文 78 行）。"迁移后"没有定义的目标，会误导部署 story。
- **Smallest fix:** 改为"LAN 侧在网关 dnsmasq（或已存在的 AdGuard 重写）登记 `openbao.willfan.me` → VM 内网地址；改网关配置需用户授权，在部署 story 里定"。

### F5 — Low — NFR-1"不依赖外部云服务"的软化没有作为一等残余风险写明

- **What's wrong:** Consistency Conventions（292 行）把 Let's Encrypt/Cloudflare（续期）、Resend（告警）、Tailscale 协调服务（tailnet 入口）标为"NFR-1 的已接受例外，不进启动路径"，AD-6（144 行）称"证书还在有效期内时，外网断了也照常服务"。这在正常路径成立，但续期中断超过证书有效期（64 天）会使服务端身份无法被客户端验证，tailnet 入口则完全依赖 Tailscale 协调面。spine 把这些当成"运行时零依赖"一笔带过，未量化残余风险。
- **Smallest fix:** 在 AD-6 或 Consistency Conventions 里补一句残余风险声明：续期窗口内 Let's Encrypt/Cloudflare 长期不可用超过证书有效期时的故障模式与恢复方式（例如走 AD-2 恢复流程或降级为 LAN-only）。

### F6 — Low — 新增的 playbook/根未与 CI-only 执行映射、handoff 对齐

- **What's wrong:** Structural Seed（341–342 行）新增 `deploy-openbao.yml`、`deploy-openbao-ops.yml` 和 `terraform/proxmox/openbao.tf`，但 ci-only-execution AD-6 要求每个 playbook 登记在 execution map（未登记即 fail closed）、AD-1 要求按根/能力 handoff。spine 只引用了 CI-only AD-9（灾备例外），没提这些新产物进入 Jenkins 正常航道需要执行映射登记和 handoff。
- **Smallest fix:** 在 Structural Seed 或 AD-16 里加一句：两个新 playbook 与 `openbao.tf` 需在 epic-server 落地时补进 execution map 并完成 handoff，否则 fail closed。

---

## Requirement coverage（R1–R12）

| 需求 | 内容 | 覆盖 | 治理 AD | 备注 |
|---|---|---|---|---|
| R1 | 集中存储 | 覆盖 | AD-4, AD-8, AD-15, AD-16 | |
| R2 | 自动读取 | 覆盖 | AD-6, AD-8, AD-9, AD-10 | |
| R3 | 只读自己的 | 覆盖 | AD-8, AD-9 | `svc-<id>` 策略 |
| R4 | 新增/轮换/吊销 | 覆盖 | AD-4, AD-11, AD-15 | 吊销完成=上游失效 |
| R5 | 访问可追溯 | 覆盖 | AD-8, AD-14 | 审计粒度"一读一路径"已接受 |
| R6 | 接入规范 | 覆盖 | AD-9, AD-10 | `openbao-client-onboarding.md` |
| R7 | 不可用行为 | 覆盖 | AD-10, AD-11 | fail-closed、无磁盘缓存 |
| R8 | Hermes 3 秒 curl 取值 | 覆盖 | AD-6, AD-7, AD-10, AD-15, AD-16 | 仅 sh+curl、整次 ≤3s |
| R9 | 物理机故障恢复 | **覆盖但有缺口** | AD-2 | F2：路径 A 未与 1h/4d 两档清晰对应，且依赖尚不存在的 PBS 镜像 |
| R10 | 从零恢复演练 | **覆盖但有缺口** | AD-2, AD-5, AD-12 | F3：路径 B"从 Mac 执行"与 Jenkins-only 守卫冲突 |
| R11 | 自动启动 | 覆盖 | AD-3, AD-5 | static seal + vTPM（不绑 PCR） |
| R12 | 邮件告警 | 覆盖 | AD-12, AD-13 | pve0 整机故障无告警已显式 Deferred |

约束项核对：NFR-1（外部依赖）→ F5 残余风险未写明；NFR-5（无循环依赖）→ AD-1/AD-16 覆盖；NFR-6（材料安全）→ AD-3/AD-4/AD-5 覆盖；NFR-7（传输安全）→ AD-6 覆盖；NFR-8（网络范围）→ AD-7 覆盖；NFR-10（IaC 可复现、明文不入库）→ AD-5/AD-9/AD-16 覆盖；`terraform/proxmox` Jenkins-only 与"网关改动需用户授权"两条项目约束 → 除 F3 的 DR 例外未对齐外，其余覆盖。
