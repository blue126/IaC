# Planning 索引

路线图、改进提案与已实现记录（合并自原 `improvement/`）。

## 路线图

- **[PLANNING.md](./PLANNING.md)** — 项目路线图与阶段规划。

## 提案

- **[2026-10-30-hapi-control-plane-phase-one.md](./2026-10-30-hapi-control-plane-phase-one.md)** — VM500统一HAPI接入与控制面实施计划，含现场只读盘点、代码／凭据清单、验收与回退；保留初始计划，统一入口与单Hub后续已部署，当前维护见[统一入口](../guides/hapi-unified-entry.md)。

- **[employee-workspace-self-service.md](./employee-workspace-self-service.md)** — 无需 GitHub 账号的网页申请、一次批准与 CD 自动开户/私密完整项目领取方案；暂缓至下周，当前手动开户交付。

- **[employee-workspace-browser-auth-change.md](./employee-workspace-browser-auth-change.md)** — Browsh实际交互失败后的个人授权入口调整提案，待批准。
- **[employee-workspace-agent-onboarding.md](./employee-workspace-agent-onboarding.md)** — 员工本机 Agent 执行 bootstrap 的独立仓库设计草案。
- **[inventory-and-document-sync-via-cicd.md](./inventory-and-document-sync-via-cicd.md)** — 变更驱动的文档自动同步提案。
- **[2026-12-18-iac-gitea-primary-migration.md](./2026-12-18-iac-gitea-primary-migration.md)** — IaC 主仓库迁到 Gitea、GitHub 改为只读镜像、PR 验证与审查迁到 Jenkins 独立验证 LXC 的迁移设计，含 DR、切换与回滚；待批准。
- **[2026-12-19-gitea-off-ct107.md](./2026-12-19-gitea-off-ct107.md)** — Gitea 搬出 CT107、迁入独立 LXC（VMID 119）的搬迁设计（迁移设计 P0-0），含数据迁移、地址切换、备份与 AD-11 影响；待批准。
- **[2026-12-19-jenkins-pr-validation-lxc.md](./2026-12-19-jenkins-pr-validation-lxc.md)** — Jenkins PR 验证 LXC `jenkins-pr-agent`（VMID 121）的设计（迁移设计 P0 第 3 步）：三个非 root 身份、两层出站、rootless Podman 跑需要 root 的测试、凭据放置与调度隔离；待批准。

## 待部署验收


## 已实现

- **[implemented/cloudflare-tunnel-webhook.md](./implemented/cloudflare-tunnel-webhook.md)** — Cloudflare Tunnel Webhook 触发实现。
- **[implemented/proxmox-provider-migration.md](./implemented/proxmox-provider-migration.md)** — Proxmox provider 迁移记录。
