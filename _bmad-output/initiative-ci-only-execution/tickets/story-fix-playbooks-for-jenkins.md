---
id: 9
type: story
title: "修好五个 playbook，改归 Jenkins"
parent: initiative-ci-only-execution
covers: [R7]
after: [8]
refined: false
hitl: true
risk: high
---

# 修好五个 playbook，改归 Jenkins

## Description

caddy、homepage、rustdesk、局域网的 anki 和 netbox 要由 Jenkins 部署，但现在有的会在日志里打印密码，有的服务坏了也能通过 Verify。本票修好这些问题，并在清单里把它们改归 Jenkins。用户要做的步骤：核对 anki 的同步账号，合并前看 dry run 结果。

## Requirements

1. **部署日志里没有密码** (R7)
   **Given** 完整运行 `deploy-netbox.yml`
   **When** 查看输出
   **Then** 没有 NetBox 管理员密码

2. **服务坏了，Verify 就失败** (R7)
   **Given** 五个服务分别处于下面的状态
   **When** 运行各自的 Verify
   **Then** rustdesk 的中继（21117）没有运行时失败
   **And** anki 同步服务的 `/health` 不返回 200 时失败；Anki 桌面还在启动时会重试，不误报失败
   **And** homepage 的 `/api/validate` 返回配置错误时失败
   **And** caddy 的任一站点 TLS 或证书有问题时失败；只是后端返回 502、503 或 504 时不算 caddy 失败，但要列出来

3. **失败后重试，不会把没生效的改动当成功** (R7)
   **Given** 上一次部署改了文件，但在重启服务或构建完成之前失败
   **When** 再次部署同一个提交
   **Then** 要么新内容真正生效，要么构建失败
   **And** caddy 新下载的程序先通过检查，才替换正在使用的文件

4. **平时部署不登录 pve0** (R7)
   **Given** 容器里已经有 `/dev/net/tun`，也能 SSH
   **When** 部署 caddy、homepage 或 anki
   **Then** 不在 pve0 上执行任何任务
   **And** 重建容器时，操作员仍能从 Mac 运行这些准备步骤

5. **改归 Jenkins** (R7)
   **Given** 每个 playbook 的 `--check --diff` 结果已由用户看过
   **When** PR 合并
   **Then** 清单里这五个 playbook 归 Jenkins，写明主机，委派目标为空

## Boundaries

- 不做：固定 caddy、pnpm、rustdesk 和 anki 的版本；出站放行（归 7）；重写 unified-proxy。
- Must not change: 服务现有的数据、域名和端口，以及 CT107、CT110 不加入 tailnet。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements
- predecessor — _bmad-output/initiative-ci-only-execution/tickets/story-peer-deploy-scope-selection.md, Requirements 1、4
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-1、AD-7

## Notes

- 高风险，额外检查：改动合并后，CT107 现行流水线会请求部署这些服务，也就是真实部署。合并前要逐个 dry run。
- 第 4 条的原因：能以 root 登录 pve0，就等于能控制 CT107 和 CT110，而 AD-1 只允许操作员从 Mac 改这两台。2026-12-26 查过，这三个容器都已有 `/dev/net/tun`。
- anki 第一次部署会改写同步服务的 unit 并重启，账号取自 Vault。现场的 unit 比 Vault 里的旧，两边不一致时客户端会无法同步，所以部署前由用户核对，不打印内容。
- netbox 第一次部署会加入 tailnet，需要 Vault 里的 Tailscale auth key 仍然有效；失效时部署会停在这一步，NetBox 继续运行。加入后，这台 VM 的 DNS 会改用 tailnet 的解析器。
- 第 3 条的通用部分可以在 `ansible.cfg` 里设 `force_handlers = True`，但它管不到主机掉线和构建中止，所以 caddy 和 homepage 还要各自检查。
- Decision: 2026-12-26 用户同意 caddy、homepage、rustdesk 和局域网的 anki 归 Jenkins，并允许 netbox 加入 tailnet。
