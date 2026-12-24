# PVE 冷备人工接管与回切指南

## 适用范围与风险

本指南说明 pve0 故障时人工把指定客机从 PBS 恢复到冷备节点 pve1 的顺序。pve1 平时关机；本流程不是自动 HA，也不在本文中执行。当前 RPO 约为上次 PBS 备份间隔（约 3–4 天），因此恢复点可能落后于故障时刻；没有固定 RTO 承诺。完整决策、host_vars 结构和现场差异见[冷备架构文档](../architecture/2026-12-17-pve-cold-standby-architecture.md)。

**双跑防护是恢复前置条件。** 在 pve0 上旧实例没有被确认停止之前，不得在 pve1 启动同一服务。若无法确认 pve0 或旧实例已停止/隔离，暂停恢复并先完成经授权的隔离；不要用“pve0 暂时不可达”代替已隔离的证据。

## 人工接管步骤

### 1. 确认故障范围与旧实例已停

1. 由操作者确认这是 pve0 故障接管，而非短暂网络中断或计划维护。
2. 核对清单中的每个旧 VM/CT 在 pve0 上已停止；若不能通过管理面确认，则先从独立的带外/现场手段证明 pve0 已隔离。未能证明前停止，不要启动恢复副本。
3. 记录 PBS 可用的最近备份时间，并接受该恢复点可能比故障时刻旧 3–4 天。对备份过期、缺失或恢复目标容量不足的 VM/CT，不要猜测或强行继续。

### 2. 启动 pve1 并确认仲裁

1. 按正常人工流程启动 pve1；确认管理网络和集群服务正常。
2. 在 pve1 上只读检查仲裁：

   ```bash
   pvecm status
   corosync-qdevice-tool -s -v
   ```

3. 必须确认集群处于 `Quorate: Yes`，并检查 QDevice 连接状态符合当前集群设计。若不 quorate 或见证状态异常，暂停恢复，优先排查节点/见证；不要用 `pvecm expected` 或临时改票数绕过仲裁。
4. 接管期间保持 N100 QDevice 及其网络路径在线。机制和票数预期见[QDevice 架构](../architecture/proxmox-qdevice-architecture.md)。

### 3. 验证恢复节点网络与存储

1. 确认目标存储空间足以容纳待恢复 VM/CT 和数据；特别核对 Caddy CT 105 的 WebDAV 数据（现场报告约 96 GiB）。确认 PBS 上存在可读备份及目标节点可用的恢复存储。
2. 恢复演练必须验证 `vmbr1` 的差异：pve0 上 `vmbr1` 是 **OVS bridge**，pve1 上 `vmbr1` 是 **Linux bridge**。名称相同不表示类型、成员和转发行为相同。
3. 在 pve1 上逐项核对 bridge 类型、物理成员接口及 carrier 链路状态；尤其确认连接 `vmbr1` 的实际网卡存在且链路正常。pve1 曾因 CX-4 更换 CX-3 造成接口改名、`vmbr1` 失去物理端口和 `.51` 失联，MAC 固定规则不能覆盖更换成不同 MAC 的网卡。无法确认网络/存储条件时先停止，不要启动业务 VM/CT。

### pve1 只读就绪检查脚本

恢复前可在 pve1 上手工运行，或经 SSH 在 pve1 上运行：

```bash
bash /path/to/IaC/scripts/pbs/pve-cold-standby-ready.sh
```

脚本默认从仓库根目录读取 `ansible/inventory/host_vars/pve1.yml`，并读取 pve1 的 `/etc/pve/storage.cfg`。若只把脚本复制到节点而没有完整仓库，应同时提供 C1 的 `pve1.yml`，并显式传入 `--host-vars /path/to/pve1.yml`。脚本仅用 Bash 与 awk 读取冻结结构中的 `pve_host_bridges`，不依赖 Ansible 或 PyYAML；桥名、类型和物理端口均来自该 host_vars，不在脚本中另写一份。更换主机网卡或桥端口后，应先更新并评审对应 host_vars，再运行检查。

脚本只执行只读查询：包括 `ip` / `bridge` / `ovs-vsctl`、`pvesm status`、`pvesm list --content backup`、`pvecm status`、QDevice 状态、版本/内核查询及 `/boot/vmlinuz-*` 检查；同时只读 `/etc/pve/corosync.conf` 核对 qnetd 配置目标必须为 `192.168.1.53`。比较 pve0 时仅经 SSH 运行 `pveversion` 和 `uname -r`。脚本不会写文件、改变网络/存储/服务状态，也不会触发备份或 PBS 验证。pve0 关闭时应看到集群预期票数 3、当前票数 2、quorum 2、`Quorate: Yes`，并确认 QDevice 已连接；现场格式以脚本实际输出为准。

`storage.cfg` 中 `nodes` 排除 pve1 的存储会报告 `UNKNOWN`，输出存储 ID 与 `nodes` 值，并提示人工确认恢复目标存储映射；它不会被误报为 pve1 可用，也不代表已经自动确认了 pve0 到 pve1 的目标存储映射。恢复前仍需按实际容量和存储配置人工选定目标存储。

输出状态与退出码固定为：`0` 全部 PASS；`1` 至少一项 FAIL；`2` 有 UNKNOWN 且没有 FAIL；无效命令行参数返回 `64`（usage error，不是检查结果）。任何 UNKNOWN 都不是通过；例如 pve0 不可达时，版本/内核比较明确显示 `未知：pve0 不可达`。如有 FAIL 或 UNKNOWN，应先排查/人工确认，不得把退出码 2 当作恢复授权，也不得用 `pvecm expected` 绕过仲裁。

### 4. 按恢复清单从 PBS 恢复

按下表的批次人工恢复并逐项验收，不恢复清单外服务：

| 批次 | VM/CT / 服务 | 操作要点 |
|---|---|---|
| 第一批 | 监控 VM（规划 8 GiB，当前尚未创建） | 只有 VM 创建并有可用 PBS 备份后才可恢复。 |
| 第一批 | HA VM 114 | 恢复到 pve1，确认网络、存储及服务状态后再继续。 |
| 第一批 | RemoteCC VM 116 | 恢复到 pve1，确认网络、存储及服务状态后再继续。 |
| 第二批（基础设施） | mcp-gateway VM 109 | 第一批验收后恢复并验证依赖服务。 |
| 第二批（基础设施） | Jenkins CT 107 | 第一批验收后恢复并验证服务状态；按现有维护安排操作。 |
| 第二批（基础设施） | Caddy CT 105 | 确认目标存储容量与 WebDAV 数据可恢复（约 96 GiB）后再开始。 |
| 条件恢复，最后启动 | Immich VM 101 | pve1 上设为 6 GiB，并先暂停 ML 任务；pve1 加内存后才能恢复正常内存规格。 |
| 不恢复 | Hindsight CT 118 及其余服务 | 不纳入本次接管。 |

每恢复一项，先确认 VM/CT 身份、恢复点时间、启动所接入的 bridge/网段、存储可用性及该服务自身健康，再进入下一项。若出现 VM/CT 身份冲突、网络未通、存储不完整或服务数据需要人工决策，停止后续批次并保留现状供排查。Immich 是最后启动项，不得因其他项已完成就提前启动。

### 5. 验收与运行记录

- 确认没有 pve0/pve1 双跑；仲裁仍为 quorate。
- 按恢复清单记录每台 VM/CT 的 PBS 恢复点、目标存储、启动时间、bridge/网络验证和服务级验收结果。
- 由服务使用者确认关键功能可用。仅有 VM/CT `running` 状态不等于应用恢复成功。
- 不把此次人工恢复结果标记成自动 HA 已验证；后续恢复演练需单独记录实际验证范围和未覆盖项。

## 回切原则

回切时以 **pve1 上的最新数据为准**，而不是回到 pve0 故障前或更早的旧实例/备份状态。回切前先安排服务写入停止窗口，确认 pve0 已恢复且目标网络、存储和仲裁稳定，再按各服务适用的受控数据迁移/同步流程将 pve1 最新状态交给 pve0。只有在最新数据已核验且 pve1 旧实例已停止后，才可在 pve0 启动对应服务，避免反向双跑或覆盖新数据。

本阶段没有定义服务级复制或数据同步工具，也没有定义自动回切流程；如果某服务无法证明其 pve1 最新数据已安全交付给 pve0，就保持服务在 pve1 运行并另行制定经确认的回切方案。不得仅恢复较旧 PBS 快照来替代最新数据。

## 内核升级回退注意事项

pve1 和 pve2 当前都不能依赖一次性内核回退。pve1 的 GRUB `grub-reboot` 已观察到不生效：`grubenv` 位于 LVM 上，启动后 `next_entry` 未被清除；pve2 同样被报告为不具备一次性回退能力，但原因未报告。pve0 上的 `proxmox-boot-tool kernel pin --next-boot` 仍是待评估项，不代表已经验证可用。升级前按[架构文档](../architecture/2026-12-17-pve-cold-standby-architecture.md#一次性回退限制)确认该节点实际回退边界，不能把一次性回退当作默认保障。

本指南不授权对任何主机进行操作；所有恢复、升级、回切均需由有权限的操作者在获准的维护窗口内执行。
