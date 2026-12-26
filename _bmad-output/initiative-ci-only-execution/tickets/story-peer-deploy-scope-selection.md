---
id: 8
type: story
title: "peer 流水线按改动选择部署范围"
parent: initiative-ci-only-execution
covers: [R7]
after: [6]
refined: true
hitl: false
risk: high
---

# peer 流水线按改动选择部署范围

## Description

`Jenkinsfile-peer` 现在每次都部署 n8n，改了别的服务却从不部署。本票让它按 `main` 上的改动选出要部署的服务，没有验证通过的改动下次再选，一个服务出问题不影响其他服务。只改仓库，作业保持禁用。

## Requirements

1. **清单写明每个 playbook 归谁** (R7)
   **Given** 一份随仓库版本化的执行清单
   **When** PR 检查运行
   **Then** 每个 playbook 都有且只有一个归属；不归 Jenkins 的写明原因；归 Jenkins 的写明允许的主机和委派目标
   **And** 漏登记、登记了不存在的文件、归 Jenkins 却指向 CT107 或 CT110、归 Jenkins 却没有 Verify，或用到的角色认不出来时，CI 都失败，并指出是哪个 playbook

2. **只选改动涉及的服务，并选全** (R7)
   **Given** `main` 上有新的改动
   **When** 流水线计算范围
   **Then** 归 Jenkins 的 playbook，只要它自身、用到的角色（清单标为共用的除外）、对应主机的变量或清单登记的其他文件有改动，就被选中；一个文件可以选中多个 playbook
   **And** `terraform/proxmox` 或它使用的模块有改动时才做 plan
   **And** 只改文档时，不绑定凭据、不请求审批，构建成功结束；只改 Ansible 时不做 plan，也不绑定 Proxmox 凭据；只改 Terraform 时不请求 Ansible 审批

3. **没有部署的改动写明原因** (R7)
   **Given** 改动属于不归 Jenkins 的 playbook、清单标为共用的路径，或没有匹配到任何服务
   **When** 流水线计算范围
   **Then** 这些改动不触发部署，日志逐个写明文件和原因，构建描述写明有几项要人工处理
   **And** 没有登记到任何服务的 `terraform/proxmox` 文件也列出来；文档等清单标为不涉及部署的路径只记日志，不计入人工处理

4. **每个服务单独记录验证位置** (R7)
   **Given** 同一批选中了几个服务
   **When** 其中一部分部署并验证通过，另一部分失败
   **Then** 通过的服务前移到本次提交，下次不再重复部署；失败的保持原位，下一次构建再次选中，即使那次推送只改了文档，或原改动已被撤销
   **And** Terraform 单独记录，apply 成功或 plan 没有变更后就前移，不等服务验证；审批被拒绝、超时、构建中止或 agent 掉线，都不会让没验证的服务前移

5. **一个服务失败不挡住其他服务** (R7)
   **Given** 批准部署两个服务，先部署的那台主机连不上
   **When** 部署运行
   **Then** 另一个照常部署并验证，构建结果为失败，写出失败的服务名
   **And** Terraform 失败、被拒绝或超时时，本次不部署任何服务

6. **审批时看得到、也选得了范围** (R7)
   **Given** 选中了几个服务
   **When** 请求 Ansible 审批
   **Then** 页面列出提交、inventory 快照的 serial，以及每个服务的主机和委派目标，默认全选，审批人可以取消其中几个；会取用没有固定版本内容的服务，标明本次可能顺带升级
   **And** 被取消的服务本次不部署，验证位置不变，下次再问；流水线只运行勾选的，不接受清单以外的名字

7. **主机与清单不符时不部署** (R7)
   **Given** inventory 已刷新
   **When** 某个选中的 playbook 实际对应的主机为空，或比清单多、比清单少
   **Then** 构建在请求 Ansible 审批之前失败，列出两边的主机，不改动任何主机

8. **记录不可信时不猜** (R7)
   **Given** 验证位置的记录文件缺失、损坏，或里面的提交不在 `main` 的历史上
   **When** 构建开始
   **Then** 流水线在绑定任何凭据之前失败，日志写明原因和恢复步骤，不自动重建
   **And** 记录文件完好、只是没有某个服务时，视为从未验证，选中它一次；Terraform 没有记录时拒绝运行
   **And** 服务改为不归 Jenkins 期间，它的记录保留；改回来后，期间的改动会被选中

9. **与现行规则的差异都有解释** (R7)
   **Given** 固定的一段历史：33c92127 到 d38f6582
   **When** 用今天的清单和 CT107 的现行规则分别选择
   **Then** 每个结果不同的提交都写明原因
   **And** PR 检查通过，每个拒绝条件都有反例测试，peer 入口仍是 `enabled: false`

## Boundaries

- 不做：首次写入记录、出站放行、录入凭据、启用作业，以及在真实 Jenkins 上验证拒绝、超时和主机关机（都归 7）。
- 不做：`terraform/oci` 的选择、维护模式、手动选择范围。
- 不做：修复 playbook。caddy、homepage、rustdesk、局域网的 anki 和 netbox 由 9 修好后改归 Jenkins。
- Must not change: CT107 上现行 `Jenkinsfile` 选择 playbook 的规则。
- Must not change: 6 已有的 state、plan、inventory 检查和清理证明。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-1、AD-4、AD-6、AD-7
- predecessor — _bmad-output/initiative-ci-only-execution/tickets/story-peer-pg-state.md, Requirements

## Notes

- 高风险，额外检查：第 9 条的历史对比由人逐条看过，结果记在计划文件里。重放时用今天的清单，因为历史提交里没有。
- Decision: 2026-12-26 用户同意：移交时归 Jenkins 的共 11 个。本票先登记不用修改的 6 个：n8n、gitea、immich、fileserver、mcp-gateway、proxmox-datacenter-manager；caddy、homepage、rustdesk、局域网的 anki 和 netbox 由 9 修好后再改归属。
- Decision: 2026-12-26 用户同意：PBS 归人工运行。它在 pve2 上，而 pve2 按需开关；归 Jenkins 的话，关机期间每次推送都会失败。
- Decision: 2026-12-26 用户同意：unified-proxy 归人工，继续由它自己仓库的 GitHub Actions 部署。当天查明这个 playbook 已经过时：它要复制的 `server.js` 已从上游删除，完整运行必定失败；它的 Caddy 模板还指向旧端口 3456，而现在的服务在 8317。
- OCI 上的 anki 归人工：CT110 还不能 SSH 到 OCI，它的“端口未公开”检查从 CT110 运行也总会通过。bookorbit 会在工作区留下明文令牌；container-lab 平时关机；pnetlab 不在 inventory 里。
- Decision: 2026-12-26 用户同意：没有固定版本不再是归人工的理由，改为在审批页标明，以后逐个固定。AD-7 要同步修改。
- Decision: 2026-12-26 用户同意：改了共用角色、共用变量或 Vault 后，仍不自动部署。要让某个服务用上，就在 PR 里改一行它的 playbook 注释，写明日期和原因，它就会被选中。
- 要同步的架构规则：AD-6 去掉 `dirty` 标记（范围逐个提交计算，撤销过的改动仍在范围内）；部分失败时只有 Terraform 失败才停止整批；Terraform 的位置不等服务验证就前移；记录文件完好但缺某个服务时选中一次，不拒绝；移交时只写入 Terraform 的位置；主机按主机名核对，因为 `pve_lxc` 组里有 CT107 和 CT110；委派目标由清单声明并在评审时核对。依赖关系图等 `terraform/oci` 交给 Jenkins 时再做。AD-1 的 control-plane 名单补上 `upgrade-jenkins-security`。
- 主机按整个 playbook 汇总核对。proxmox-datacenter-manager 的 `pdm` 组在运行时才创建，静态解析为空；它的 `localhost` 单独登记。
- 本票登记的 6 个，委派目标都为空。n8n 用到的 tailscale 角色里有登录 pve0 的步骤，但只对 LXC 执行，而 n8n 是 VM。
- 完整运行 playbook 已包含 Verify，不再单独跑第二次。
- 作业保留的构建从 10 次改为架构要求的 200 次，因为没有部署的改动只写在日志里。
- Decision: 2026-12-23 用户同意先补齐 peer，再在 Gitea 切换之后单独移交部署；同日同意把原来的 6 拆成 6（pg state）和 8（部署范围）。
