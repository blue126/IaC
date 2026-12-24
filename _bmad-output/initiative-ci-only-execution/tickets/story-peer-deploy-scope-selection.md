---
id: 8
type: story
title: "peer 流水线按改动选择部署范围"
parent: initiative-ci-only-execution
covers: [R7]
after: [6]
refined: false
hitl: false
risk: high
---

# peer 流水线按改动选择部署范围

## Description

`Jenkinsfile-peer` 现在固定只部署 `deploy-n8n.yml`。本票让它按改动选出要部署的 playbook，具备接替 CT107 上 `Jenkinsfile` 的能力。只改仓库，作业保持禁用。

## Requirements

1. **按改动选择部署范围** (R7)
   **Given** 一份随仓库版本化的执行清单，列出每个 playbook 的归属、允许的主机组和委派目标
   **When** `main` 上有新的改动
   **Then** 流水线只选中清单里归 Jenkins 的 playbook，并在审批页列出 playbook 和主机
   **And** 未匹配、共用或影响范围大的改动不会自动部署，日志写明原因
   **And** 清单漏掉任何一个 playbook 时，CI 失败

2. **失败的改动不会丢** (R7)
   **Given** 上一次构建被拒绝、超时或部署失败
   **When** 下一次构建开始
   **Then** 上次没有验证通过的范围仍被选中
   **And** 缺少上次验证位置的记录时，流水线拒绝运行，不猜测范围

## Boundaries

- 不做：pg state 和 inventory 刷新（归 6）；现场改动和启用作业（归 7）。
- 不做：`terraform/oci` 的选择、维护模式。
- Must not change: CT107 上现行 `Jenkinsfile` 选择 playbook 的规则。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-1、AD-6、AD-7

## Notes

- 高风险，额外检查：用最近几次真实的 `main` 改动，对比新选择结果与 CT107 上现行规则的结果，逐条解释差异。
- Decision: 2026-12-23 用户同意先补齐 peer，再在 Gitea 切换之后单独移交部署；同日同意把原来的 6 拆成 6（pg state）和 8（部署范围）。
