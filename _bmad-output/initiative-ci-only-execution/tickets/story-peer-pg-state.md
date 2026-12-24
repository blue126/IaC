---
id: 6
type: story
title: "peer 流水线使用 pg state"
parent: initiative-ci-only-execution
covers: [R3, R6, R7]
after: [2, 3]
refined: false
hitl: false
risk: high
---

# peer 流水线使用 pg state

## Description

`Jenkinsfile-peer` 现在遇到本地 state 就拒绝运行，刷新 inventory 时还会去读 CT107。本票让它在 pg 上安全地 plan、apply 和刷新 inventory。只改仓库：作业保持禁用，`terraform/proxmox` 的 backend 也不在这里切换，否则 CT107 会立即无法部署。

## Requirements

1. **只有登记的写入方能写 state** (R6)
   **Given** `terraform/proxmox` 处于 pg 阶段
   **When** 写入方、backend、数据库或 lineage 与登记表不符，或 serial 倒退
   **Then** 流水线在绑定 Proxmox 凭据之前拒绝

2. **审批前能看到真实 plan** (R3)
   **Given** state 在 pg 上
   **When** 流水线到达 Apply 审批
   **Then** 审批的就是随后要执行的那一份 plan
   **And** 写入凭据只在 plan 和 apply 两个阶段绑定，等待审批期间不绑定

3. **拒绝改动自己的宿主** (R6)
   **Given** plan 涉及 CT107 或 CT110
   **When** 流水线检查 plan
   **Then** 在请求审批之前拒绝，并提示从 Mac 执行

4. **从 pg 取得 inventory** (R7)
   **Given** Apply 已完成
   **When** 刷新 inventory
   **Then** 用只读角色从 pg 取得快照，写到 Terraform 目录之外
   **And** 整个过程不连接 CT107
   **And** 快照取不到或不是有效 JSON 时，在请求部署审批之前失败

## Boundaries

- 不做：按改动选择 playbook（归 8）。
- 不做：切换 `terraform/proxmox` 的 backend、修改写入方登记、网关和 CT110 的现场改动、启用作业（都在 7）。
- 不做：`terraform/oci` 交给 Jenkins、维护模式（import、destroy、force-unlock 等）。
- Must not change: CT107 上现行 `Jenkinsfile` 的部署行为，以及 Mac 上读取 inventory 快照的方式。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-1、AD-4、AD-5、AD-7、AD-16

## Notes

- 高风险，额外检查：在 CT110 的隔离环境里，对临时 pg 数据库完整跑一次 plan、apply 和刷新，不碰真实 state。
- Decision: 2026-12-23 用户同意先补齐 peer，再在 Gitea 切换之后单独移交部署；同日同意把原来的 6 拆成 6（pg state）和 8（部署范围）。
