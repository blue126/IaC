---
id: 3
type: story
title: "CT110 出站只拦内网，toolchain 按 BOM 钉版本，从 Mac 安全更新"
parent: initiative-ci-only-execution
covers: [R1, R2]
after: [2]
refined: true
hitl: false
risk: high
---

# CT110 出站只拦内网，toolchain 按 BOM 钉版本，从 Mac 安全更新

## Description

接着第 2 张票，补上 CT110 在接收真实凭据之前必须具备的主机侧边界，对应 2026-11-06 决定第 21 项、Watchdog 一节和中等问题 R-09：
- `iac-deploy`、`iac-apps` 由 per-user nftables 守住内网出站；
- 标记目录的权限要防得住另一个身份篡改；
- agent 更新改为从 Mac 运行的 `control-plane` 操作，先排空再更新；
- 流水线用到的插件和 CT110 上的工具都按 BOM 钉版本。

本票只改仓库，CT110 不部署。

## Requirements

1. **出站只拦内网** (R1, AD-10, 决定第 21 项)
   **Given** 每个身份声明的内网目标清单，每项写到 IP、协议和端口
   **When** CT110 启动或部署
   **Then** 规则用 `table inet`，按 UID 同时管 IPv4 和 IPv6；在两个 agent 服务启动之前加载，CT 重启后仍在；规则没加载时，agent 服务不启动
   **And** agent 服务的 unit 允许 IPv6 套接字，出站由 nftables 管，不再靠 unit 的地址族限制
   **And** 每个身份只能连到自己声明的内网目标；其他私有网段一律拒绝，IPv4 私有段和 IPv6 的 `fc00::/7`、`fe80::/10` 都算
   **And** 公网 HTTPS 放行；DNS 只放行到声明的解析器；本票不放行到 OCI 主机的 SSH

2. **出站规则分两层验证** (R1, AD-10)
   **Given** 规则模板和声明清单
   **When** 仓库 CI 运行，包括只改了本票相关文件的 PR
   **Then** 渲染出的规则集通过 `nft -c` 检查，契约测试确认两个身份各自的放行目标和拒绝网段
   **And** 部署 playbook 的 Verify 用对应身份分别实测：每个身份一个放行目标、一个被拒的内网目标

3. **标记目录只能各写各的** (AD-4, AD-10)
   **Given** agent 上的标记目录
   **When** 部署或校验 CT110
   **Then** 顶层目录属 root；每个身份一个子目录，只有它自己能写，两个身份都能读，CT110 上的其他账户不能读

4. **agent 更新从 Mac 运行，先排空** (R2, AD-1, AD-11)
   **Given** `deploy-jenkins-agent.yml`，归属 `control-plane`，由操作者在 Mac 上运行
   **When** 更新一个已经激活的 CT110
   **Then** 没有显式的维护确认时，playbook 在改动主机之前（包括 `common` role 之前）拒绝；这个确认的意思是 controller 已经 quiet-down，并且已有经过验证的备份（AD-11）
   **And** 任一身份留有标记，或者 agent JVM 之外还有属于这两个身份的进程时，playbook 同样在改动主机之前拒绝
   **And** 不再依赖 watchdog 的隔离文件和待维护文件，也不再有基于 runner 的分阶段激活逻辑
   **And** Verify 检查账户、目录权限、服务状态、标记目录和 nftables 规则

5. **toolchain 和插件按 BOM 钉版本** (R1, AD-10, 中等问题 R-09)
   **Given** `ci/toolchain-bom.yml` 和 `ci/agent-toolchain.lock.json`
   **When** 部署 CT110 或运行 CI
   **Then** 流水线要用的工具和 agent.jar 按 BOM 和锁文件的版本、摘要安装，不一致时部署失败，不会悄悄升级；通用系统包不纳入
   **And** peer 流水线用到的每个插件都在 BOM 里有版本钉，包括 Lockable Resources，已有的条目（如 Mailer）直接复用；缺钉时 CI 失败
   **And** 新加的插件钉不改变 CT107 上现行 `jenkins` role 的收敛结果，它的测试照常通过

6. **验证照常通过**
   **Given** 本票改动
   **When** 在 Linux CI 上跑 repo-validation
   **Then** 全部通过

## Boundaries

- Must not change: 第 2 张票定下的 peer 流水线行为和 job 清单。
- Must not change: CT107 上的 Jenkins 插件、配置和 `jenkins` role 的行为；本票不升级 controller。
- Must not change: 仓库整体的 ansible-core 版本；BOM 保持现有的 2.19.12，升到 2.19.15（决定第 4 项）另开票。
- Must not change: 任何部署、凭据和 controller 配置；本票只改仓库。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements R1、R2
- predecessor — _bmad-output/initiative-ci-only-execution/tickets/story-ct110-standard-agent-flow.md
- decision — _bmad-output/initiative-ci-only-execution/decisions-2026-11-06.md, Watchdog 一节，逐项第 21 项，中等问题 R-09
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-1、AD-4、AD-10、AD-11

## Notes

- Decision: 2026-12-16 CT110 这次不放行到 OCI 的出站，OCI 交给 Jenkins 时另开票。
- Decision: 2026-12-16 经 agy 审核后，用户决定把原来的一张票拆成第 2、3 张。
- Extra check (high risk): 在一次性的 Debian 12 容器或 netns 里加载渲染出的规则，各身份实测一个放行目标、一个被拒目标。
- Decision: 2026-12-16 用户批准本票时同意：内网目标清单在实现时按 inventory 核一次，初稿如下：
  - `iac-deploy`：CT107 的 Jenkins 8080、pve0 和 pve2 的 Proxmox API 8006（`terraform/proxmox/provider.tf` 有 pve2 provider）、VM106（n8n，192.168.1.106）的 SSH 22
  - `iac-apps`：CT107 的 Jenkins 8080、CT107 上 Gitea 的 3000 和 2222、VM106 的 SSH 22
  - DNS 解析器以 CT110 实际的 resolv.conf 为准
- Decision: 2026-12-16 维护确认用 playbook 变量，由操作者人工确认，不接 controller API。
