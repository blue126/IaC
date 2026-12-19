---
id: 4
type: story
title: "定义 Gitea LXC 119，deploy-gitea 改为针对它"
parent: initiative-ci-only-execution
covers: [R11]
after: []
refined: true
hitl: false
risk: medium
---

# 定义 Gitea LXC 119，deploy-gitea 改为针对它

## Description

把 `docs/planning/2026-12-19-gitea-off-ct107.md` §8 第 0～1 步（PR-1）落到代码上：用 Terraform 定义独立的 Gitea LXC（VMID 119，`192.168.1.119`），产生 `gitea` 主机组；`deploy-gitea.yml` 改为针对它，不再碰 CT107。role 里的 `gitea_version` 现在是 `1.23.7`，而现场是 `28.2.0`，任何一次 `deploy-gitea.yml` 运行都会降级 CT107 的 Gitea，所以版本钉住与主机改向必须在同一个提交里。这是 R11 的第一步；数据迁移、地址切换、备份和删除 CT107 上的旧 Gitea 不在本票。

## Requirements

1. **Gitea LXC 有声明** (R11)
   **Given** `terraform/proxmox/`
   **When** 在 Jenkins 上对合并后的代码做 plan
   **Then** 只新增一个 LXC（pve0，VMID 119，`192.168.1.119/24`，1 vCPU、1024 MiB、512 MiB swap、`vmdata` 8G、非特权 `nesting=1`、Debian 12 模板）和一个 `ansible_host`（`gitea`，组 `pve_lxc`、`gitea`）
   **And** VMID 显式写 119，不依赖 `/cluster/nextid`

2. **deploy-gitea 不再针对 CT107** (R11)
   **Given** `deploy-gitea.yml` 和 inventory
   **When** 读取两个 play 的 `hosts` 和 roles
   **Then** 都是 `hosts: gitea`，不含 `tailscale` role
   **And** `host_vars/gitea.yml` 给出 `proxmox_node: pve0`、`proxmox_vmid: 119`

3. **不会降级** (R11)
   **Given** role `gitea` 的默认值
   **When** 读取 `gitea_version`
   **Then** 等于现场版本 `28.2.0`
   **And** verify play 断言 `/api/v1/version` 返回的版本等于 `gitea_version`，不等时失败

4. **文档与决定同步**
   **Given** `docs/architecture/gitea-role.md` 和设计文档 §10
   **When** 阅读
   **Then** role 文档写的是独立主机 `gitea`、版本 28.2.0、`hosts: gitea`
   **And** 设计 §10 的 G3 记为已决定：验收构建在 n8n 发布审批处中止

5. **验证通过、不碰现场**
   **Given** 本票改动（单个提交，Draft PR）
   **When** 运行 `terraform fmt`/`validate`（`init -backend=false`）、`deploy-gitea.yml --syntax-check`、`scripts/ci/validate-repository.sh origin/main HEAD`
   **Then** 全部通过
   **And** 过程中没有 `terraform apply`、对真实主机的 `ansible-playbook`，没有 Gitea、Jenkins、PVE 改动

## Boundaries

- 不做：数据迁移、webhook 和 Jenkins 作业改指向、CT110 出站（PR-2）、备份作业加 119、README 服务表、AD-11 改写（PR-3）、删除 CT107 上的 Gitea、Gitea 升级。
- 合并会让 controller 流水线 plan 出 LXC 119 并选中 `deploy-gitea.yml`；两处人工审批是否批准由用户在合并时决定，本票不批准。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, R11
- design — docs/planning/2026-12-19-gitea-off-ct107.md §3、§8 第 0～1 步、§10
- architecture — docs/architecture/ci-only-execution-architecture.md AD-11

## Notes

- Decision: 2026-12-19 用户决定 G1（规格、VMID/IP 119）、G3（验收构建在发布审批处中止）、G5（只用 `deploy-gitea.yml` 部署，验收后手工删除 CT107 上的旧 Gitea）。
- Decision: 2026-12-19 用户要求 PR-1 用 BMAD 驱动，范围与约束不变：单提交、Draft PR、不碰现场、合并前问用户。
