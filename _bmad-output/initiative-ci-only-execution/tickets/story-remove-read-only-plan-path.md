---
id: 1
type: story
title: "去掉只读 plan 路径和 iac-plan 身份"
parent: initiative-ci-only-execution
covers: [R1, R3]
after: []
refined: true
hitl: false
risk: medium
---

# 去掉只读 plan 路径和 iac-plan 身份

## Description

把 2026-11-06 决定第 16、19 项落到代码上：删除只读 plan job、`iac-plan` 身份，以及从 HCP 取 state 再投影源码的 plan 快照路径。这条路径从未上线（job 清单里 `enabled: false`），HCP 自 2026-12-09 停用后也无法运行。agent 上只留 `iac-deploy`、`iac-apps` 两个身份，满足 initiative R1 的身份要求和 R3 的“没有独立的只读 plan job”。runner、admission、watchdog 本身不在本票范围，只去掉它们对 plan 和 `iac-plan` 的引用。

## Requirements

1. **没有只读 plan job** (R3)
   **Given** 仓库的 Jenkins job 清单和流水线文件
   **When** 读取 job 清单、controller 预期 job 集合和交接证据收集的 job 集合
   **Then** 三处都不含只读 plan job，仓库里也没有它的流水线文件
   **And** 清单里任何 job 引用不存在的流水线文件、节点或 profile 时，CI 失败

2. **agent 只有两个身份** (R1)
   **Given** controller 节点配置、agent 部署、TLS 材料校验和各控制脚本里的身份集合
   **When** 检查这些集合
   **Then** 每一处都恰好是 `iac-deploy`、`iac-apps`
   **And** 给出含第三个身份（含 `iac-plan`）的输入时，现有校验照常拒绝

3. **没有 HCP plan 快照和源码投影** (R3)
   **Given** 仓库代码、gateway role 和 `ci/` 下的策略文件
   **When** 查找从 HCP 读取 state 用于 plan 的代码、Terraform 源码投影代码及其审核哈希策略
   **Then** 都不存在，gateway role 不再部署 plan 服务及其文件
   **And** admission 和 runner 收到 `plan` profile 的请求时拒绝，不会落到已删除的代码上

4. **验证照常通过**
   **Given** 本票改动
   **When** 在 Linux CI 上跑 repo-validation（含 `tests/ci/` 下 Jenkins 契约测试和 ansible syntax-check、ansible-lint）
   **Then** 全部通过；删掉的只是只针对 plan 或 `iac-plan` 的测试用例，其余用例保留且不放宽

## Boundaries

- Must not change: `Jenkinsfile`（CT107 上现行的 IaC-Homelab-Pipeline）和 `Jenkinsfile-peer` 的行为。
- Must not change: `iac-deploy`、`iac-apps` 的 deploy、apps-publish、apps-validation profile 和它们的校验。
- Must not change: Webhook-Router 及其 peer 版本。
- Touch point: runner、admission、watchdog、isolation-probe 只删 plan 与 `iac-plan` 分支；整体移除属于后续 story（决定第 18 项、Watchdog 一节）。
- Must not change: 任何部署、apply 或 controller 配置写入；本票只改仓库。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements
- decision — _bmad-output/initiative-ci-only-execution/decisions-2026-11-06.md, 结构决定（第 8、16 行）与第 19 项
- architecture — docs/architecture/ci-only-execution-architecture.md

## Notes

- Decision: 2026-12-15 用户决定本票只删 plan 部分；runner、admission、watchdog 另开票。
- Decision: 2026-12-15 用户决定本票直接挂在 initiative 下（initiative 因此只列 story，不再分 epic）。
- Decision: 2026-12-15 用户确认：合并后下一次运行 deploy-jenkins / deploy-jenkins-agent 才会让 controller 和 CT110 上的 `iac-plan` 节点与服务消失；已部署的残留（节点、systemd 单元、目录）本票不清理，部署时单独授权处理。
- Source conflict: initiative Constraints“每个 Terraform root 只对应一个 HCP workspace”与架构文档 AD 中“HCP Terraform stores state” — 与 #350 之后的现状（proxmox、oci 均为本地 state）不符；本票不改，需另行 REPLAN。
- 涉及位置（供实现参考）：`Jenkinsfile-plan`、`ci/agent-jobs.yml`、`ci/proxmox-plan-policy.json`、`scripts/jenkins/` 下 plan-snapshot、plan-task、plan-gateway、proxmox-projection、update-projection-policy 及 admission、job-entry、job-runner、runner-client、isolation-probe、watchdog、validate-materials、controller-maintenance、collect-handoff-evidence；`ansible/roles/jenkins`、`jenkins-agent`、`jenkins-plan-gateway`；`deploy-jenkins.yml`、`deploy-jenkins-agent.yml`；`ansible/tests/`；`tests/ci/` 下 jenkins 相关测试。`ci/agent-provider-schema.json` 若无其他使用者一并删除。
