---
id: 6
type: story
title: "peer 流水线使用 pg state"
parent: initiative-ci-only-execution
covers: [R3, R6, R7]
after: [2, 3]
refined: true
hitl: false
risk: high
---

# peer 流水线使用 pg state

## Description

`Jenkinsfile-peer` 现在遇到本地 state 就拒绝运行，刷新 inventory 时还会去读 CT107。本票让它在 pg 上安全地 plan、apply 和刷新 inventory。只改仓库：作业保持禁用，`terraform/proxmox` 的 backend 也不在这里切换，否则 CT107 会立即无法部署。

## Requirements

1. **登记不符时，不绑定任何凭据就拒绝** (R6)
   **Given** 写入方登记表和 `terraform/proxmox` 的 backend 声明
   **When** 流水线开始 Terraform 阶段
   **Then** 只有这几项同时成立才继续：阶段是 `pg`，写入方是 `jenkins-agent`，数据库是 `tfstate_proxmox`，写入角色是 `tf_proxmox_writer`，backend 声明是 `pg`，目录里没有本地 state 文件
   **And** 任何一项不符、缺失或读不出来都拒绝，并说明是哪一项
   **And** 按仓库现状（`local` 阶段、CT107 写入）运行时，在这一步被拒绝

2. **state 身份不对时，不绑定 Proxmox 凭据就拒绝** (R6)
   **Given** 登记已核对，本阶段绑定了 pg 写入凭据
   **When** 读取 pg 上的当前 state
   **Then** state 为空、lineage 与登记不符，或 serial 小于本流水线上次记录的值时，拒绝
   **And** 上次记录缺失或读不出来时也拒绝，不自动重建；初始记录由移交窗口（7）写入
   **And** 记录只含 lineage 和 serial，保存在 `iac-deploy` 私有的持久目录，构建清理不会删掉它

3. **执行的就是审批过的那份 plan** (R3)
   **Given** plan 有变更，等待审批
   **When** 审批通过
   **Then** apply 之前重新核对登记、lineage、serial、plan 文件摘要，以及架构里 Plan manifest 要求的其余各项，与审批时一致才执行保存的 plan
   **And** 审批页写明 SHA、plan 摘要、state serial 和增、改、删的数量
   **And** 审批被拒绝或超时，不执行 apply，也不进入后面的部署

4. **没有变更就不要求审批** (R3)
   **Given** plan 成功且没有变更
   **When** plan 阶段结束
   **Then** 跳过 Terraform 审批和 apply，仍然刷新 inventory
   **And** plan 出错不会被当成没有变更

5. **拒绝改动自己的宿主** (R6)
   **Given** 一份有变更的 plan
   **When** 其中任何创建、修改、替换、删除、移动或接管涉及 VMID 107 或 110，或这两台主机的 inventory 条目
   **Then** 在请求审批之前拒绝，列出相关资源地址，并提示这属于 AD-1 的 control-plane 操作，要从 Mac 执行
   **And** 按改动前和改动后的值判断，资源改名、换模块或改 VMID 都绕不过去
   **And** plan 内容解析不了，或出现无法判断的 VMID 时，同样拒绝

6. **apply 失败后能安全继续** (R6)
   **Given** apply 已经开始
   **When** 它中途失败
   **Then** 构建失败，不进入 Ansible 阶段，已写入 pg 的部分结果保留
   **And** 无论成功或失败，都用 pg 上的实际 serial 更新第 2 条的记录；更新不了就让构建失败
   **And** 下一次构建从 pg 的最新 state 重新 plan，不重用旧 plan
   **And** 如果 Terraform 没能把 state 写回 pg，留下了 `errored.tfstate`：把它移到 `iac-deploy` 私有的持久目录，只有本身份可读，保留运行标记并让构建失败；日志写明文件位置和人工恢复步骤。标记清除之前，后面的构建都拒绝运行，也不会删掉这个文件

7. **从 pg 取得 inventory** (R7)
   **Given** apply 完成，或 plan 没有变更
   **When** 刷新 inventory
   **Then** 用 `tf_reader` 从 pg 取得快照，写到所有 Terraform 目录之外，只有本身份可读
   **And** 整个过程不连接 CT107
   **And** 快照为空、不是有效 JSON、不含任何主机，或 lineage、serial 与当前 state 不符时，在请求部署审批之前失败
   **And** 部署审批页写明快照的 serial 和 SHA-256；Ansible 只读这一份，开始前核对摘要，不回退到 Terraform 目录里的 state 副本

8. **凭据只在需要的那一步存在** (R6)
   **Given** 流水线和作业登记表
   **When** 静态检查它们
   **Then** pg 写入凭据和 Proxmox 凭据只在 plan 和 apply 阶段绑定，`tf_reader` 只在刷新 inventory 时绑定，都不跨审批；Ansible 阶段没有任何 pg 凭据
   **And** 连接 pg 时校验服务器证书和主机名，数据库密码不出现在命令行参数和日志里
   **And** 作业登记表按阶段列出这些凭据，多绑或少绑都让 CI 失败
   **And** 清理证明覆盖保存的 plan、解析用的 plan 内容、state 快照和连接信息；任何一项没清掉，标记就留着，构建失败

9. **验证照常通过**
   **Given** 本票的改动
   **When** PR 检查运行
   **Then** `pr/repo-validation` 通过，第 1 到第 8 条的每个拒绝条件都有反例测试
   **And** `IaC-Homelab-Pipeline` 的 peer 入口仍是 `enabled: false`

## Boundaries

- 不做：按改动选择 playbook、审批页列出 playbook 和主机（归 8）。本票里仍固定部署 n8n。
- 不做：切换 `terraform/proxmox` 的 backend、修改写入方登记、录入凭据、写入初始 serial 记录、网关和 CT110 的现场改动、启用作业（都归 7）。
- 不做：`terraform/oci` 交给 Jenkins、维护模式（import、destroy、force-unlock 等）。
- Must not change: CT107 上现行 `Jenkinsfile` 的部署行为。
- Must not change: Mac 和 CT107 上读取 inventory 快照的方式，以及 `terraform/oci` 的写入和备份脚本。
- Must not change: peer 流水线已有的标记、锁、来源 SHA 和漂移检查。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements
- predecessor — _bmad-output/initiative-ci-only-execution/tickets/story-ct110-standard-agent-flow.md, Notes 里 2026-12-16 关于 pg 那张票的决定
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-1、AD-4、AD-5、AD-7
- research — _bmad-output/initiative-ci-only-execution/research-self-hosted-terraform-state-backend/research-self-hosted-terraform-state-backend.md, T1 至 T4

## Notes

- 高风险，额外检查：在 Mac 的 Docker 里用临时 Postgres（同版本、同样的角色和权限）和 Linux 版 Terraform 1.16.0，完整跑一次 plan、apply、中途失败再继续、刷新 inventory，并逐个触发第 1、2、5 条的拒绝，再模拟一次 apply 途中 pg 断开、留下 `errored.tfstate`。不连网关，不碰真实 state。
- Decision: 2026-12-25 用户同意：额外检查从原定的 CT110 改到 Mac 的 Docker。CT110 上没有 Postgres 和 Docker，出站规则也不放行 pg；PR 检查运行在 CT110 上，所以这项检查不进 CI，结果记在计划文件里。
- Decision: 2026-12-25 用户同意：CT110 作为写入方，在登记表里叫 `jenkins-agent`，与现有的 `jenkins-controller`、`mac` 对应。
- Decision: 2026-12-25 用户同意：serial 只和本流水线自己的记录比。写入角色读不到 pg 的历史表，CT110 上也没有 `psql`，为此加权限或装软件不值得。
- Decision: 2026-12-25 用户同意：没有变更时跳过审批，与 CT107 上现行流水线一致。
- 说明：AD-4 写的是 lineage、serial 不符时在绑定凭据之前拒绝，但不连 pg 就读不到这两个值。所以第 2 条先绑定 pg 写入凭据，在绑定 Proxmox 凭据之前拒绝，与 `scripts/tf-oci.sh` 的做法一致。
- Decision: 2026-12-25 用户同意：保留 `errored.tfstate` 是 AD-5“state 备份随构建清理”的例外，因为它可能是新建资源的唯一记录；人工恢复后删除。
- Decision: 2026-12-23 用户同意先补齐 peer，再在 Gitea 切换之后单独移交部署；同日同意把原来的 6 拆成 6（pg state）和 8（部署范围）。
