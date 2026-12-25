# PVE 主机漂移检查与网卡固定方案

**状态**：C3 实现了只读检查与手工 `.link` 配置角色；未对任何 PVE 主机运行 playbook。本指南的网卡方案和定时调度建议均待 Will 决策。

## 只读漂移检查

入口为仓库根目录下的 `ansible/playbooks/check-pve-host-drift.yml`，目标组为 `proxmox_cluster`。调用时须使用已批准的 Ansible inventory 和凭据渠道；例如：

```bash
ansible-playbook -i path/to/approved-inventory.yml ansible/playbooks/check-pve-host-drift.yml
```

该 playbook 不含配置模块；它读取接口、bridge、`.link`、启动与 systemd 状态，并在 Ansible controller 内汇总判断。检查项如下：

- 从 `ip -d -j link show` 核对 host_vars 中每个 `pve_host_nics` 的接口名和 MAC；MAC 匹配排除声明的 bridge 和带 `linkinfo.info_kind` 的虚拟接口，避免 bridge 继承成员口 MAC 时误报；
- 对 Linux bridge 用 `ip` 检查成员，对 OVS bridge 用 `ovs-vsctl` 检查成员；每个声明的物理成员口必须存在，并且接口 flags 含 `UP`、`operstate` 为 `UP`；
- 对 `manual-link` 比对每个 host_vars 路径的 `.link` 文件内容；对 `native` 检查 host_vars 中声明的 glob 是否有匹配文件，并逐个核对其 `[Match] MACAddress` / `[Link] Name` 与 NIC 事实；`none` 不管理任何 pinning 文件；
- 报告三节点 `pveversion` 与运行内核版本差异，但版本差异本身不导致失败、不锁定版本，也不设置 apt hold；
- 根据 `/var/run/reboot-required` 以及当前运行内核与 `/boot` 下最新已安装内核的比较，报告是否等待重启；若通过 `proxmox-boot-tool` 有意 pin 旧内核，当前检查不会识别该意图，仍会将其报告为等待重启，需人工确认；
- 读取 `systemctl --failed`；
- 从 `proxmox-boot-tool status`、UEFI/GRUB 文件事实、根文件系统和 `/boot` 挂载来源推导 loader、root_fs、boot_on_lvm，并与 host_vars 比较。

有漂移时输出节点名和差异，并以非零状态结束。host_vars 中 `null` 的事实不会被猜测：会列为 `unverified`，不作为已确认漂移；若 bridge 类型未知但成员列表已知，检查仍会从运行时区分 Linux/OVS 并检查该成员列表，只跳过类型与 host_vars 的比较。当前已知 pve2 bridge 物理成员映射未知，故相应检查会明确提示未验证。`.link` 与成员口检查相互补充：例如期望 `enp1s0`、实际变成 `enp1s0f0np0` 时，会报告接口名/MAC 对应不符；若 `vmbr1` 仍引用旧口，也会报告成员口不存在或非 UP。MAC 固定无法识别换成不同 MAC 的新网卡。

本地离线测试覆盖判断逻辑，但不替代 Ansible syntax-check 或受控环境中的首次人工执行。C3 未运行此 playbook、check mode、SSH、Terraform、生产命令或凭据读取。

## 每周调度建议（待 Will 决策）

仓库有 Jenkins 流水线，但检查后没有与基础设施只读巡检同类的每周 cron 定义；仓库 GitHub Actions 中的定时任务用途是 collections 缓存维护，不是 PVE 巡检。因此 C3 不新增或启用调度定义，只记录建议：Will 批准后，可建立专用 Jenkins Pipeline，每周调用上述 playbook，例如 Declarative Pipeline 使用 `triggers { cron('H H * * 1') }`（每周一的 Jenkins 哈希时刻）。在启用前需由 Will 确认 Jenkins 时区/实际运行时刻、执行节点、inventory 与凭据身份、失败通知接收者，以及是否先做一次人工基线执行；凭据继续由 Jenkins 的批准渠道提供，不提交到仓库。

## NIC 固定方案比较与建议

当前策略保持分节点，不在 C3 改名：pve1 按现有 MAC 与名称维护手工 `.link`；pve0 的 `method: none` 继续不动；pve2 的 PVE 原生 pinning 继续不动。冻结结构把 NIC 与文件路径分开放在两个列表中，故本实现按列表顺序一一配对，并在列表数量不一致时拒绝部署。`configure-pve-hosts.yml` 只在 `method: manual-link` 时管理 `.link`，以 host_vars 中当前名称写 `Name=`，在部署前要求对应 MAC 出现在目标主机 Ansible facts 的同名接口下；文件变化后调用 `update-initramfs -u`，不会改写 `/etc/network/interfaces` 或重启。

| 方案 | 优点 | 风险 / 成本 |
|---|---|---|
| 手工 systemd `.link` 按 MAC 固定现有名称 | 维持 `eno1` / `enp1s0` 等当前命名和现有网络配置；变更面较小，不改写 `/etc/network/interfaces`；可以按每台主机逐项审阅。 | 只匹配当前 MAC，换卡后旧规则不适用于新硬件；需要同步维护接口事实、文件路径和 bridge 成员口；名称不统一。 |
| PVE 原生 `pve-network-interface-pinning` | 使用 PVE 支持的管理方式，按 `nicN` 形成统一的命名映射，便于集中维护。 | 会将接口改名为 `nicN` 并改写 `/etc/network/interfaces`，不只是加一条别名；生产网桥及其引用必须一起迁移。pve0 的 `vmbr1` 是 OVS，成员口引用需要特别核对；pve1 的 `/boot` 在 LVM，现有观察表明 GRUB 一次性回退不生效，不能把它当作可快速撤销的改名方案；需要本地/带外控制台、维护窗口、变更前配置备份与逐节点验证。 |

**建议（由 Will 决定）**：短期保留分节点现状，不为追求形式统一而把 pve0/pve1 转成原生 pinning；pve1 继续使用当前手工 `.link`，pve0 在 Will 决定前保持 `none`，pve2 保持原生且不在 C3 修改。理由是本次事故的直接防护重点是发现接口名或 bridge 成员口失配，而不是引入一次生产接口重命名；漂移检查已经覆盖名称、MAC、bridge 类型/成员/UP。若 Will 决定将 pve0/pve1 统一改为原生方案，应另行安排逐节点迁移设计，先评估 OVS 引用和回退路径，准备控制台访问并选择维护窗口；本卡不执行该变更。

### 待 Will 决策

1. pve0/pve1 是否长期继续当前手工 `.link` / `none` 分策略，或另行批准统一到 PVE 原生 `nicN` pinning；任何改名须另定迁移、回退和维护窗口。
2. 是否建立每周 Jenkins 调度；如建立，确认时区/运行时刻、runner、批准的 inventory/凭据身份和失败通知对象。
