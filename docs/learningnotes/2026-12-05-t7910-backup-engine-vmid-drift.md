# T7910 备份流程停摆排查：VMID 改号与仓库外的隐形依赖

完成时间：2026-12-05。相关 PR：#320（起因）、#323（收编进 IaC）、#326（加固）。

## 概要

2026-11-30 合并的 PR #320 把 pve2 上 PBS 的 VMID 从 100 改成 249。之后 Home Assistant 每周驱动 T7910 开机备份的流程连续报错，备份一直停到 12-05 才恢复。直接原因有两个，都不在仓库里：

1. HA 上运行的引擎 `/config/scripts/t7910_engine.py` 写死了 `qemu/100`。
2. pve2 上给 HA 的 API 权限是按 VMID 逐个授予的，授权还留在 `/vms/100` 上。

PR #320 改号时，仓库里没有任何东西知道这两处依赖，CI 和 Terraform plan 都无从报警。

## 关键概念

- **T7910 / pve2**：一台平时断电的独立 Proxmox 主机，PBS（Proxmox Backup Server）以 VM 形式跑在上面。
- **备份引擎**：HA 自动化每分钟调用一次的 Python 脚本，负责插座上电 → 等待 T7910 和 PBS 就绪 → 触发 pve0 的 vzdump 和网关备份 → PBS prune/GC/verify → 关机断电。
- **无状态 tick**：引擎本身不保存任何状态。HA 把各个 `input_*` helper 的当前值作为命令行参数传进去，引擎只推进一步，输出 JSON，再由自动化写回 helper。HA 重启或某一次调用失败，下一分钟都能接着做，也不需要给引擎配 HA 的 API 凭据。
- **PVE ACL**：Proxmox 的权限是“路径 + 角色 + 用户或 token”的组合。`/vms/100` 这种路径绑定的是 VMID，VM 改号后，授权不会跟着走。
- **drift（漂移）**：线上实际状态和仓库声明不一致。这次的问题本质上是仓库根本没有声明，所以连漂移都检测不到。

## 排查过程

1. **HA 通知**：一条是“引擎连续报错 rc=1”，另一条是“备份流程失败：socket state unavailable”。
2. **engine.log** 从 12-04 20:50 起每分钟报 `HTTP 500: Configuration file 'nodes/pve2/qemu-server/100.conf' does not exist`，在仓库历史里对上了 PR #320 的改号。
3. **“插座 unavailable”是旧状态，不是现在的问题**：插座实体当时是 `on`，那条失败原因是 11-28 那轮留下的。之后每轮新的 tick 都在查 VM 100 时崩掉，状态写不回 HA，所以 helper 里一直显示旧的失败原因。日志和 helper 状态要分开看。
4. **止血一**：备份 HA 上的脚本，把 `qemu/100` 改成 `qemu/249`。下一分钟换成了新的报错：`403 Permission check failed (/vms/249, VM.Audit)`。
5. **止血二**：`pveum acl list` 显示 `ha@pve` 和 token `ha@pve!homeassistant` 的授权还在 `/vms/100–103` 上，改号 runbook 漏了迁移授权这一步。把授权迁到新 VMID 后，下一个 tick 流程就进入了 `ready → backup_running`。
6. **根因**：引擎、package 和 pve2 授权都不在 IaC 里。

## 修复

- **收编（PR #323）**：引擎和两个 package 放进 `homeassistant/`。PBS 的 VMID 集中成一个常量，用 CI 合约测试钉住它和 `terraform/proxmox/pbs.tf` 一致。pve2 的 HA 角色和授权用 import 交给 Terraform 管理，授权路径引用 PBS 的 VM 资源。新增 `scripts/ha-t7910-sync.sh`：`check` 只读比对，`deploy` 先备份、再用临时文件加 mv 替换，遇到未提交的改动会拒绝执行。
- **最小权限**：HA 只管它服务的那台 PBS VM，其他 guest 的授权全部删除。曾考虑直接授权整个 `/vms`，好处是改号不会再断，但 HA 就能开关所有 guest，最后被否决。
- **加固（PR #326）**：
  - 所有 helper 参数都去掉单引号，避免参数拆错。HA 渲染带模板的 shell_command 时用 `shlex.split` 拆参数，不经过 shell，所以这不是注入漏洞。
  - 断电阶段插座状态 `unavailable` 或 `unknown` 时不再当成已断电，改为继续等待，30 分钟后仍读不到就报失败并通知。
- **清理**：HA 上另有一套从未启用的重写版（10-10 在 IaC 分支里开发，停在 D2 验证阶段）。同一天另一条工作线直接在 HA 上写了现在用的简化版，覆盖了重写版的接线。两套实现并存近两个月。本次已放弃并清理重写版，HA 上留有归档。

## 教训

- **改号或改名之前，先找出所有引用者，包括仓库外的**：HA 自动化、外部脚本、按 ID 授予的 ACL。只在仓库里 grep，发现不了“只存在于线上”的依赖。
- **线上能跑的代码必须有一份在版本控制里**：只存在于设备上的脚本，迟早会被一次看似无关的改动打断。
- **用 CI 钉住跨系统的不变量**：比如“引擎 VMID = Terraform vm_id”这种关系，用一个合约测试表达，就能在 PR 阶段拦下。
- **授权尽量引用资源，而不是写字面 ID**：Terraform 里用 `proxmox_virtual_environment_vm.pbs.vm_id` 拼路径，改号时 plan 会自动显示授权要替换。
- **区分“当前错误”和“遗留状态”**：helper 里显示的失败原因可能是很多天前的，以日志里最新的报错为准。
- **“不可读”不等于“关了”**：设备状态 `unavailable` 应当按“未知”处理，等待或报警，不能用来推断安全状态。

## Q&A

**Q：为什么只修了 VMID，流程还是没往下走？**
A：VMID 修好后 API 返回 403。HA 的 token 只在 `/vms/100` 上有 `VM.Audit` 权限，新的 VM 249 没有授权。改号会同时打断“代码里写死的 ID”和“按 ID 授予的权限”两处。

**Q：为什么引擎要每分钟跑？**
A：引擎是无状态的状态机，状态都存在 HA 的 helper 里。每次 tick 只推进一步，HA 重启或调用失败都能自动接上。空闲时每次只检查有没有新的备份请求就退出，开销很小。

**Q：为什么会出现两套功能重复的实现？**
A：重写版偏重安全设计（journal、默认关闭的读写开关、写之前先记录意图），但卡在“没法安全地做端到端验证”。另一条线先在 HA 上做了能用的简化版，之后两条线没有合并，简化版也没进仓库。这一点没有找到决策记录，是根据时间线做的推断。

**Q：插座在什么情况下会短暂 `unavailable`？**
A：插座是通过 HA 的 Matter 集成接入的。HA 重启、Matter Server 加载项重启或更新、插座掉 Wi-Fi、插座重启或升级固件时都会出现。11-28 那轮备份就是因为开机阶段插座 `unavailable` 才失败的。

**Q：以后再给 PBS 改号要做什么？**
A：按 `docs/deployment/pve2-vmid-renumber.md` 的检查项：
1. Terraform apply，plan 里会看到两条 PBS 授权被替换。
2. 用 `pveum acl list` 确认只剩新 VMID 的授权。
3. 修改引擎里的 `PBS_VMID`，CI 合约测试会核对它和 `pbs.tf` 是否一致。
4. 合并后执行 `scripts/ha-t7910-sync.sh deploy`，再用 `check` 确认三个文件都是 `in_sync`。
