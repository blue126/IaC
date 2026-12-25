# PVE 冷备架构与升级策略

**记录日期**：2026-12-17
**决策状态**：Will 已确认冷备方向及恢复/升级策略。
**现场数据来源**：homelab-admin 于 2026-12-17 16:12–16:50 AEDT 的只读观察报告；本文作者无法复核，以下节点版本和硬件状态是带时间戳的现场快照，不应视为实时状态。

## 目标与运行方式

- pve1 是 pve0 的冷备节点，平时关机。pve0 故障后由人工从 PBS 恢复服务，不配置自动 HA 或自动故障转移。
- 当前 RPO 约等于 PBS 的上一次备份间隔，约 3–4 天；可接受合理停机时间，不承诺固定 RTO，也不承诺零数据丢失。
- 恢复前必须确认 pve0 上旧实例已经停止，避免两个具有相同服务身份或数据的实例同时运行；仲裁必须正常，不能以跳过 quorum 检查作为接管手段。
- 冷备恢复与集群 QDevice 仲裁是不同问题。单节点恢复时要确认 pve1 与既有外部见证仍能提供 quorum；细节见[Proxmox QDevice 架构](./proxmox-qdevice-architecture.md)。

## 恢复范围与优先级

| 顺序 | 工作负载 | 接管要求 |
|---|---|---|
| 第一批 | 监控 VM（尚未创建） | 规划 8 GiB；VM 创建后才能纳入恢复。 |
| 第一批 | HA VM 114 | 从 PBS 恢复到 pve1，验收后继续。 |
| 第一批 | RemoteCC VM 116 | 从 PBS 恢复到 pve1，验收后继续。 |
| 第二批（基础设施） | mcp-gateway VM 109 | 第一批服务验收后按人工清单恢复。 |
| 第二批（基础设施） | Jenkins CT 107 | 第一批服务验收后按人工清单恢复。 |
| 第二批（基础设施） | Caddy CT 105 | 注意 WebDAV 实际数据约 96 GiB，恢复前确认目标存储容量与备份可用性。 |
| 条件恢复，最后启动 | Immich VM 101 | pve1 上先将内存降至 6 GiB，并暂停 ML 任务；只有在 pve1 增加内存后，才恢复正常规格。 |
| 不恢复 | Hindsight CT 118 及其余服务 | 不属于本次冷备恢复清单。 |

上述顺序是人工恢复优先级，不是自动编排依赖图。第一批与第二批每项都要单独验收；不能因为 VM/CT 已启动就视为服务恢复完成。

## PVE 版本与升级策略

PVE 与内核版本不做固定版本锁定，也不配置 apt hold/pin。冷备运行维护由以下三部分组成：

1. **每周只读漂移检查**：由 [`check-pve-host-drift.yml`](../guides/2026-12-17-pve-host-drift-and-nic-pinning.md) 比较当前节点事实与本文记录的 NIC、bridge、boot、pinning 差异；版本差异只报告、不设失败阈值。仓库没有同类基础设施巡检的定时流水线，因此本阶段不创建或启用调度，只记录待 Will 决策的 Jenkins 周调度建议。
2. **人工触发升级**：后续升级 playbook 必须 `serial: 1`，顺序固定为 **pve1 → pve2 → pve0**。每台节点单独完成升级和验证后才能进入下一台；具体升级步骤由后续阶段实现。
3. **节点差异显式建模**：NIC、bridge、boot 和 pinning 差异存于 `ansible/inventory/host_vars/pve0.yml`、`pve1.yml` 与 `pve2.yml`，供就绪检查、漂移检查和后续升级工作引用。

## 节点现场差异（观察时间：2026-12-17 16:12–16:50 AEDT）

| 节点 | PVE / kernel | NIC 与 bridge | Root / boot / pinning |
|---|---|---|---|
| pve0 | PVE 9.3.1 / `7.0.14-32` | `eno1` MAC `f8:75:a4:da:e5:d7`（`e1000e`）；`enp1s0` MAC `f4:52:14:8f:d5:20`（`mlx4`）。`vmbr0` 是 Linux bridge、端口 `eno1`；`vmbr1` 是 OVS bridge、端口 `enp1s0`；`vmbr2` 无物理端口。未配置网卡固定。 | ZFS root，`proxmox-boot-tool` / UEFI。可评估 `proxmox-boot-tool kernel pin --next-boot`，但尚未验证为可用的一次性回退。 |
| pve1 | PVE 9.3.1 / `7.0.14-34` | `eno1` MAC `8c:16:45:f1:45:6c`（`e1000e`）；`enp1s0` MAC `f4:52:14:55:66:10`（`mlx4`，CX-3）。`vmbr0` 使用 `eno1`；`vmbr1` 使用 `enp1s0`，是 Linux bridge。报告未明确 `vmbr0` 的类型。 | ext4 LVM root，GRUB，`/boot` 在 LVM 上；观察到的 `grub-reboot` 一次性回退不生效。手工 `.link` 文件按 MAC 固定当前网卡名。 |
| pve2 | PVE 9.3.1 / `7.0.14-32` | `nic0` MAC `d8:9e:f3:10:db:a1`；`nic1` MAC `d8:9e:f3:10:db:a3`；`nic2` MAC `34:a2:a2:8c:47:fb`（`mlx5`）。`nic1` 与 `nic2` 被报告为 vmbr 端口，但各自对应哪个 bridge 未提供；管理 IP 位于 `vmbr0`，与 pve0/pve1 相反。 | ext4 LVM root，GRUB；报告未说明 `/boot` 是否在 LVM。使用 PVE 原生 pinning，文件模式为 `/usr/local/lib/systemd/network/50-pmx-nic*.link`。 |

pve1 曾因 10G 网卡从 CX-4 更换为 CX-3，接口名由 `enp1s0f0np0` 改为 `enp1s0`，导致 `vmbr1` 没有物理端口、`.51` 失联，后由现场修复。按 MAC 写 `.link` 只能固定已观察到的那块卡；更换成 MAC 不同的卡时，旧规则无法识别新硬件。因此就绪/演练检查必须确认 bridge 的实际成员端口存在且链路正常，不能只看接口名或 link 文件。

`vmbr1` 的类型尤其不能跨节点假定相同：pve0 上它是 **OVS**，pve1 上它是 **Linux bridge**。从 PBS 恢复客机时，必须在 pve1 验证实际 bridge 类型、端口与客机连通性，不能仅凭两个节点都叫 `vmbr1` 就假定网络配置等价。

### 一次性回退限制

- **pve1、pve2：不支持一次性内核回退**。现场报告明确了该限制。pve1 上 `grub-reboot` 没有生效：GRUB 环境位于 LVM 上，启动后 GRUB 没有清除 `next_entry`；不得把该命令当作升级保护或成功的回退机制。pve2 也报告无法一次性回退，但具体原因未提供。
- **pve0：状态仍为 unknown**。虽然使用 `proxmox-boot-tool`，`kernel pin --next-boot` 只是待评估候选；未完成现场验证前，不得标成 supported 或依赖它回退。
- 后续升级流程必须把上述限制显式告知操作者，并在计划升级前确认可用的恢复路径；本架构不承诺单命令/单次启动即可恢复旧内核。

## 冻结的 Ansible host_vars 数据结构

后续 C2–C5 必须沿用以下 `pve_host_` 前缀及字段，不另建同义字段。节点数据位于 `ansible/inventory/host_vars/pve0.yml`、`pve1.yml` 和 `pve2.yml`；缺少现场事实时使用 YAML `null`，并在该字段行注释 `待现场确认`，不得根据常见默认值猜测。pve2 原有的 `ansible_ssh_pass: "{{ vault_proxmox_password }}"` 引用保持不变，不在这些文件中添加明文秘密。

| 变量 / 字段 | 含义与格式 |
|---|---|
| `pve_host_nics` | 物理 NIC 列表。每项固定含 `name`（观察到的接口名）、`mac`（MAC 地址）、`driver`（内核驱动）和 `purpose`（已知用途/所连接 bridge）；某字段未观察到时为 `null`。 |
| `pve_host_bridges` | bridge 列表。每项固定含 `name`（已确认存在的 bridge 名）、`type`（`linux` 或 `ovs`；未确认时为 `null`）、`ports`（仅物理成员接口名列表；逐桥映射不明时为 `null`，明确无物理端口时为空列表）和 `purpose`（已知用途；未知为 `null`）。 |
| `pve_host_boot` | 启动属性映射。`loader` 为观察到的引导路径/引导器（例如 GRUB 或 `proxmox-boot-tool/UEFI`）；`root_fs` 为根文件系统；`boot_on_lvm` 为 `/boot` 是否在 LVM 上（布尔值或 `null`）；`one_shot_rollback` 只允许 `supported`、`unsupported`、`unknown`；`rollback_method` 为已确认的一次性回退方法，未确认时为 `null`。 |
| `pve_host_pinning` | NIC 命名固定方式。`method` 只允许 `manual-link`、`native`、`none`；`files` 是对应配置路径列表，报告只提供 glob 时保留 glob。 |

`null` 与空列表不能互换：`null` 表示未知或无法逐项映射，空列表表示已观察到“没有成员/文件”。`ports` 只记录 bridge 的物理成员接口，不包含 Linux bridge/OVS 的 internal port。pve2 的 NIC 到 vmbr 对应关系仍未提供，因此 host_vars 只记录已确认承载管理 IP 的 `vmbr0`，其 `ports` 保留为 `null`；nic1、nic2 被报告为 vmbr 的物理端口，但具体映射未知，已在 NIC 用途字段记录。不得为未知映射创建无名或推测的 bridge 项。

## 相关操作文档

- [冷备人工接管与回切指南](../guides/2026-12-17-pve-cold-standby-recovery.md)
- [PVE 主机漂移检查与网卡固定方案](../guides/2026-12-17-pve-host-drift-and-nic-pinning.md)
- [pve1 关机说明](../guides/proxmox-pve1-shutdown.md)
- [Proxmox QDevice 架构](./proxmox-qdevice-architecture.md)
