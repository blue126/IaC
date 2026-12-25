# Gitea 主仓库运维手册

> 主仓库 `homelab/IaC` 的日常操作、GitHub 镜像、令牌轮换和灾难恢复。架构说明见 [CI/CD 架构](../architecture/cicd-architecture.md)，规则见 [CI-only 执行架构](../architecture/ci-only-execution-architecture.md)（AD-3、AD-9、AD-11、AD-13）。

## 本地仓库设置

`origin` 指向 Gitea，`github` 只读：

```bash
git remote rename origin github
git remote set-url --push github DISABLED
git remote add origin http://192.168.1.119:3000/homelab/IaC.git
git fetch origin
git branch --set-upstream-to=origin/main main
gt auth login --host http://192.168.1.119:3000
gt auth setup-git --host http://192.168.1.119:3000
```

## PR 日常操作

```bash
git push -u origin <branch>
gt pr create
gt pr checks <编号> --watch
gt pr merge <编号> --squash --match-head-commit <SHA>
```

- 必须通过的两项检查是 `pr/repo-validation/pipeline/pr-main` 和 `pr/claude-review/pipeline/pr-main`。
- 落后于 `main` 不妨碍合并。放了很久的 PR，或与刚合入的改动相关的 PR，合并前先运行 `gt pr update-branch <编号>`，让检查在最新的 `main` 上重跑。
- 评审内容由 `claude-review` 发在 PR 页面的一条评论里，重新评审后更新同一条；先核对评论里的提交 SHA 是不是当前 head。没有评论时，看 Jenkins 构建的 `review-summary.md` 和 Comment 阶段的日志。
- `gt pr merge --admin` 会绕过检查，只用于应急或已核实的误报，并在 PR 里写明理由；agent 每次使用都要单独授权。

## GitHub 镜像

CT119 的 `gitea-github-mirror.timer` 每分钟把 `main` 和标签推到 `blue126/IaC`，不强推。密钥是 `/etc/gitea/github-mirror-ed25519`，对应 GitHub 仓库的可写部署密钥；GitHub 规则集只允许部署密钥写入。

```bash
ssh root@192.168.1.119 systemctl list-timers gitea-github-mirror.timer
ssh root@192.168.1.119 journalctl -u gitea-github-mirror.service -n 20
```

推送连续失败满 10 分钟，CT119 会向手机发 Bark 通知，之后每 4 小时重复一次，恢复时再发一条。短暂的网络故障不通知。定时器停了、CT119 关机或 Bark 本身不可用时，不会有通知。

`mirror-check` 每 15 分钟比对两边的 `main`，失败时：

- **落后**：看上面的日志，常见原因是网络、部署密钥被删或规则集变化。
- **分叉**：停用定时器，人工判断哪边是对的。不要强推任何一边。

**轮换部署密钥**：删除 CT119 上的密钥文件，重跑 `deploy-gitea.yml`，把输出的新公钥加到 GitHub（勾选写权限），删除旧的，再手动启动一次 `gitea-github-mirror.service`。

## 轮换 webhook 令牌

令牌的原件是 Ansible Vault 的 `vault_jenkins_gitea_webhook_token`。

1. 更新 Vault。
2. 更新 Jenkins 全局凭据 `gitea-webhook-token`。
3. 更新 Gitea 仓库推送 webhook 的 Authorization 头，值为 `Bearer <令牌>`。
4. 验证：不带令牌和令牌错误的 POST 都不触发构建，再从 Gitea 重新投递一次，应能触发。

## 评审评论的令牌

`claude-review` 是没有密码的 Bot 用户，不加入任何仓库或组织；公开仓库的读权限加上 `write:issue`，就能新建评论和修改自己的评论。令牌只存在 Jenkins `pr` 文件夹的凭据里，丢了重新签发，不需要备份。

首次创建时，先在 CT119 上建账号：

```bash
ssh root@192.168.1.119 "runuser -u git -- env HOME=/home/git GITEA_WORK_DIR=/var/lib/gitea /usr/local/bin/gitea --config /etc/gitea/app.ini admin user create --user-type bot --username claude-review --email claude-review@noreply.invalid"
```

签发令牌，直接放进 Mac 的剪贴板，不在终端显示：

```bash
ssh root@192.168.1.119 "runuser -u git -- env HOME=/home/git GITEA_WORK_DIR=/var/lib/gitea /usr/local/bin/gitea --config /etc/gitea/app.ini admin user generate-access-token --username claude-review --token-name jenkins-pr-comment --scopes write:issue --raw" | tr -d '\n' | pbcopy
```

在 Jenkins 的 `pr` 文件夹 → Credentials 里新建 **Secret text**，ID 填 `claude-review-gitea-token`，值从剪贴板粘贴，然后清空剪贴板。

轮换时换一个 `--token-name` 签发新令牌，更新这个 Jenkins 凭据，再由管理员删除旧令牌。令牌失效不影响检查结果，只是 PR 上不再更新评论。

## 灾难恢复

按 AD-9 记录操作者、命令、目标、原因和结果。

### 只丢了 Gitea（CT119）

1. 停止合并。用最近一次整机备份恢复 CT119（pve0 本地每天 03:30，本地没有时用 PBS 副本）。
2. **先不要让它写入**：停用 `gitea-github-mirror.timer`，禁用仓库的 webhook。
3. 在 Mac 上对账，只许快进：

   ```bash
   git fetch origin && git fetch github
   git merge-base --is-ancestor origin/main github/main && echo "Gitea 落后，可以快进"
   ```

   - 两边相同：不动。
   - Gitea 是 GitHub 的祖先：临时放开管理员推送，把 GitHub 的 `main` 和标签推到 Gitea，推完立即关闭。
   - 分叉：停下，人工判断。
4. 恢复定时器和 webhook，手动启动一次镜像，确认 `mirror-check` 通过。
5. 备份之后新增的 PR、评论和检查结果会丢失；未合并的分支从各人的本地重新推送。

### CT107 也丢了

先从 GitHub 镜像或已核对的本地副本取得代码，按[迁移设计](../planning/2026-12-18-iac-gitea-primary-migration.md) §6.3 的顺序重建，再做上面的对账。恢复 Jenkins 后，重新验证 webhook 会拒绝没有令牌的请求。

### 恢复演练

把备份恢复成一台不联网的临时容器，核对后销毁，不影响正在运行的 CT119。

- `pct restore` 会沿用备份里的网卡和 IP，`--net0` 参数不生效。**启动前必须先删除网卡**：`pct set <临时编号> --delete net0`。
- 核对内容：Gitea 服务和版本、SQLite 完整性、仓库 `git fsck`、仓库、用户、issue 和 PR 的数量。

| 日期 | 备份 | 结果 |
|------|------|------|
| 2026-12-24 | 当天 03:34 的本地整机备份 | 通过。约 22 秒恢复；Gitea 28.5.0 正常启动，数据库完整，两个仓库 `fsck` 无错误，数量与备份时刻一致；临时容器已销毁 |
