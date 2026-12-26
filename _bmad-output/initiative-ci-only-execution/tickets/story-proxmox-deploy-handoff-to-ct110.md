---
id: 7
type: story
title: "proxmox 的部署由 CT110 执行"
parent: initiative-ci-only-execution
covers: [R1, R4, R6, R10]
after: [6, 8, 9]
refined: false
hitl: true
risk: high
---

# proxmox 的部署由 CT110 执行

## Description

把 `terraform/proxmox` 和相关 Ansible 部署从 CT107 移交给 CT110。每份 state 只能有一个写入方，所以迁移 state、启用新作业和停用旧作业必须在同一个维护窗口完成。用户要做的步骤：授权网关和 Jenkins 的改动、把写入密码录入 Jenkins、在窗口内审批第一次真实部署。

## Requirements

1. **前提没满足就不开始** (R4)
   **Given** 准备开始维护窗口
   **When** Gitea 切换还没验收通过、6、8 或 9 没有完成，或没有 CT107 和 state 的已验证备份
   **Then** 不做任何现场改动

2. **CT110 只能访问声明的目标** (R1)
   **Given** 出站规则已更新
   **When** 从 `iac-deploy` 探测
   **Then** Gitea HTTP、pg 和每台已移交部署目标的 SSH 都能连通
   **And** 其他内网地址仍被拒绝，`iac-apps` 和 `iac-validate` 的规则不变

3. **state 只迁一次，且内容不变** (R6)
   **Given** CT107 上的作业已停用，没有构建在跑
   **When** 把 state 迁到 `tfstate_proxmox`
   **Then** 迁移前后的 lineage 和资源清单相同，紧接着的 plan 没有变更
   **And** 登记表、backend、主机保护检查和 pg 的允许来源都改为 CT110
   **And** CT107 不能再写这份 state

4. **一次推送只触发新作业** (R4)
   **Given** peer 作业已启用
   **When** 连续两次真实推送 `main`，以及一次失败构建之后再推送
   **Then** 每次只在 CT110 上触发一次构建，部署和 verify 通过
   **And** CT107 上的旧作业没有触发器，也没有部署凭据

5. **能退回 CT107** (R6)
   **Given** 新作业在第一次 apply 之前失败
   **When** 决定回退
   **Then** 先停用 peer 作业和 pg 写入权限，再恢复 CT107 的作业和 state，任何时刻都只有一个写入方
   **And** 已经在 pg 上 apply 过之后，不再用旧的本地 state 回退，只能从 pg 导出最新 state

6. **规则文档与现场一致** (R10)
   **Given** 移交验收通过
   **When** 阅读 `AGENTS.md`、CI/CD 文档和执行架构
   **Then** 都写明 proxmox 的 state 在 pg、由 CT110 部署

## Boundaries

- 不做：`terraform/oci` 交给 Jenkins、controller executor 归零、删除 CT107 上的旧 state 文件（留作备份）。
- Must not change: `n8n-rental` 作业、`terraform/oci` 的写入方，以及 PR 检查作业。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-1、AD-4、AD-9、AD-10、AD-11、AD-16，Consistency Conventions 的 Entry cutover
- design — docs/planning/2026-12-18-iac-gitea-primary-migration.md, §7 P2、P3 和 §8

## Notes

- 高风险，额外检查：窗口开始前，在 `tfstate_acceptance` 上用 state 副本演练一次迁移和回退。
- Unknown: 移交时一次放行现有全部部署目标的 SSH，还是分批放行、未放行的先从 Mac 部署？建议一次放行局域网内的全部目标：`iac-deploy` 只运行 `main`，分批会让一部分服务暂时失去 Jenkins 部署。OCI 主机要走公网 SSH，而 CT110 的公网只放行 443，需要另行决定。
- Open question: 移交后，涉及 CT107 或 CT110 的 Terraform 改动由谁写 state？AD-1 要求从 Mac 执行，AD-4 又规定写入密码只在 CT110 手里、pg 也只允许它连接，两条不能同时满足。建议按 AD-9 临时把写入方换成 Mac，做完换回；细化本票时由用户决定。
- Open question: proxmox 的 state 在网关之外的备份放哪里？oci 每次 apply 后由 Mac 备份，proxmox 目前只有 pg 里的历史表，和 state 在同一台机器上。AD-5 又不允许在 agent 上长期保存 state 备份。建议由 Mac 用只读角色定期导出；细化本票时由用户决定。
- 窗口里要把 proxmox 的 lineage 写进登记表，否则 6 的检查会拒绝运行。Jenkins 里除了写入密码，还要录入 6 刷新 inventory 用的 `tf_reader` 凭据。
- 窗口里要写入 8 的验证位置记录，只写 Terraform 的提交（CT107 上最后一次成功 apply 之后的位置）。服务不写，移交后的第一次构建会把归 Jenkins 的服务各部署一次。
- 窗口里还要验证 8 留下的三项：审批被拒绝、审批超时、一台部署目标关机；没通过的服务，验证位置不前移。
- 按 8 和 9 的归属，需要放行 SSH 的是 11 台：n8n（已放行）、gitea、immich、mcp-gateway、fileserver、proxmox-datacenter-manager、caddy、homepage、rustdesk、anki、netbox。不放行 pve0 的 SSH，原因见 9；OCI 也不在内。上面 Unknown 里的建议按这个范围考虑。
- 涉及 CT107 或 CT110 的 Terraform 改动会让整批停止，后面的服务也部署不了，直到有人处理。所以上面“由谁写 state”必须在启用前解决。
- 现状：pg 的 `tf_proxmox_writer` 目前只允许从 CT107 连接，要改为 CT110。这是网关改动，需要单独授权。
- Decision: 2026-12-23 用户同意 Gitea 切换时部署仍由 CT107 执行，移交在切换之后单独做。
