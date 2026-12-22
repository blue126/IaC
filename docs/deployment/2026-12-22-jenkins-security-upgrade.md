# 2026-12-22 Jenkins 控制器安全升级到 LTS 2.580.3（AD-9 记录）

| 项 | 内容 |
|---|---|
| 操作者 | 仓库所有者授权，Claude Code 从 Mac 执行（`control-plane`，AD-11 控制器变更） |
| 代码 | `origin/main` 06a6ff6（#417） |
| 目标 | CT107（192.168.1.107，pve0） |
| 原因 | 关闭 [P0 安全公告清单](../planning/2026-12-21-gitea-migration-p0-advisories.md) 中 CT107 上的已修复漏洞；设计见 [升级方案](../planning/2026-12-22-jenkins-controller-security-upgrade.md) |
| 结果 | 核心 2.568.3 → 2.580.3，11 个插件到目标版本，未触发回滚 |

## 过程（UTC）

| 时间 | 动作 | 结果 |
|---|---|---|
| 01:29 前 | 用合并后的代码重跑 `upgrade-jenkins-security.yml --check --diff --skip-tags verify` | rc=0，changed=0；计划为核心 2.568.3 → 2.580.3 加 11 个插件，无漂移 |
| 01:29 前 | 确认无构建在跑（`busyExecutors=0`，无 flyweight 执行器，即无停在审批的流水线），两个 agent 在线；Jenkins quiet-down | `quietingDown=true` |
| 01:29～01:31 | pve0 上 `vzdump 107 --storage pbs --mode snapshot` | OK，`pbs:backup/ct/107/2026-12-22T01:29:38Z`（增量，1 分 29 秒） |
| 01:31～01:32 | 停 Jenkins；`tar` 归档 `var/lib/jenkins` 和 `etc/systemd/system/jenkins.service.d` 到 CT107 `/root/jenkins-backup-20261222-security-upgrade/jenkins-home.tar.gz` | SHA-256 `79bf71ecd28a8dd18c99c643e651909867b19593704048dbc1e9b5bd47d3927d`；`sha256sum -c` 通过，`tar --compare` 与现场一致，35880 个条目 |
| 01:32～01:35 | `upgrade-jenkins-security.yml`，带 `jenkins_security_upgrade_authorized=true`、`authorization_id=20261222-lts-2.580.3` 和上述备份路径与摘要 | rc=0，changed=9，内置验证全部通过；旧插件备份在 `/var/lib/jenkins-security-upgrade/20261222-lts-2.580.3/plugin-backup` |
| 01:34:46 | Jenkins 2.580.3 启动完成（deb 安装后先自启一次，playbook 再重启一次） | fully up and running |
| 01:34:58 | CT110 `jenkins-agent@iac-deploy`、`jenkins-agent@iac-apps` 重连 | `INFO: Connected` |
| 01:35～01:49 | `deploy-jenkins.yml --tags verify` | rc=0，ok=11，failed=0（核心版本断言通过） |
| 01:49 | 确认已不在 quiet-down（重启后自动解除）；重新构建 `main`（`IaC-Homelab-Pipeline` #306） | SUCCESS，`Skipped: docs/non-IaC changes only`，未到审批 |

## 验收

- `dpkg-query` 与 `X-Jenkins` 头均为 2.580.3，服务 active。
- 11 个插件文件的 SHA-256 与 BOM `jenkins.security_upgrade` 一致，均未禁用：email-ext、generic-webhook-trigger、git、git-client、github-branch-source、gradle、mcp-server、pipeline-input-step、script-security、workflow-cps、workflow-scm-step。
- 新进程（本次 systemd 调用）日志：无 `SEVERE`、无 `Failed Loading plugin`。仅有的插件警告是 `pipeline-utility-steps.hpi` 文件名不规范，该文件 2026-02 安装，升级前已存在。
- Manage Jenkins 页只剩两条既有提示（内置节点执行器、CSP 建议），无安全告警；插件更新列表无安全修复项。
- 四个任务都能加载：IaC-Homelab-Pipeline、n8n-rental、n8n-rental-clasp-validation（已禁用）、Webhook-Router。

## 回退

未使用。按升级方案的回退顺序：

1. 恢复 `plugin-backup` 中的旧插件，`apt install` `jenkins=2.568.3`（允许降级），重启。
2. 停 Jenkins，用 `/root/jenkins-backup-20261222-security-upgrade/jenkins-home.tar.gz` 恢复 `JENKINS_HOME`，再按第 1 步降级核心。
3. 用 `pbs:backup/ct/107/2026-12-22T01:29:38Z` 整机恢复 CT107。
