# 2026-12-19 删除 CT107 上的旧 Gitea（AD-9 记录）

| 项 | 内容 |
|---|---|
| 操作者 | 仓库所有者授权，Claude Code 从 Mac 经 SSH 以 root 在 CT107 上执行 |
| 依据 | [Gitea 搬迁设计](../planning/2026-12-19-gitea-off-ct107.md) §8 第 5a 步、决定 G5 |
| 时间 | 07:07:55～07:07:56 UTC |

## 删除前核对

- CT107 的 `gitea` 已是 inactive、disabled；119 的 Gitea 28.2.0 `/api/healthz` 正常。
- 旧实例只有 `admin/n8n-rental` 一个仓库，它的全部分支和 PR refs 在 119 上都存在且提交相同；只有 `main` 不同，旧的是新的祖先。
- 回滚包 `/root/gitea-cutover-20261219/gitea-data.tar.gz`（含数据库、仓库和 `app.ini`）的 SHA-256 校验通过。

## 执行

`systemctl disable --now gitea`；删除 `/etc/systemd/system/gitea.service` 并 `systemctl daemon-reload`；删除 `/usr/local/bin/gitea`、`/var/lib/gitea`、`/etc/gitea`；`userdel -r git`（`git` 组随之删除）。

## 验收

- `systemctl status gitea` 为 not-found；上述路径、`git` 用户和组都不存在。
- CT107 不再监听 3000、2222；从 Mac 访问 `http://192.168.1.107:3000` 连接被拒绝。
- Jenkins 为 active，登录页返回 200；119 健康检查通过，`n8n-rental` 的 `main` 可读。

## 保留与回退

CT107 上保留 `/root/gitea-cutover-20261219`、`/root/gitea-backup-20261020`。CT107 已无旧实例，回退只能按设计第 5a 步的回滚列从 119 反向搬迁。
