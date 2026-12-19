# 2026-12-19 CT110 工具链升级到 Terraform 1.16.0、Java 25.0.5（AD-9 记录）

| 项 | 内容 |
|---|---|
| 操作者 | 仓库所有者授权，Claude Code 从 Mac 执行 |
| 代码 | `origin/main` 78cd3c0（含 #391 Terraform 1.16.0、#393 dry run 修复、#394 Java 25.0.5） |
| 原因 | BOM 已升级，CT110 仍是 Terraform 1.14.4、Java 25.0.4.1 |

## 过程（UTC）

| 时间 | 动作 | 结果 |
|---|---|---|
| 07:46 | `deploy-jenkins-agent.yml --check --diff` | rc=0；只有 BOM、工具链 lock 两个文件和随之触发的 agent 重启 |
| 07:46～07:48 | Jenkins quiet-down；中止停在 Ansible 审批的 `IaC-Homelab-Pipeline` #278（它要跑的就是本 playbook） | #278 ABORTED，未部署。quiet-down 会暂停流水线收尾，所以短暂解除后重新 quiet-down |
| 07:48～07:49 | 停 Jenkins，归档 `JENKINS_HOME` 到 CT107 `/root/jenkins-backup-20261219-ct110-toolchain`，再启动并 quiet-down | SHA-256 校验通过，归档与现场文件一致。方法与当天通过恢复演练的备份相同 |
| 07:50 | CT110：备份旧工具链和 control 目录、移走旧离线包，都放在 `/root/toolchain-rollback-20261219`；换上新离线包（914 个文件校验通过） | 完成 |
| 07:50～07:52 | `deploy-jenkins-agent.yml`（带维护确认和安装授权两个 `-e`） | rc=0，changed=4，Verify 全部通过 |
| 07:52 | 重跑 | 失败：离线包清单包含 npm 日志，安装时被 npm 轮转掉一个。安装本身不受影响 |
| 07:54 | 补回该日志文件（哈希与清单一致）后重跑，解除 quiet-down | rc=0，changed=0 |
| 07:54 | 重新构建 `main`（#280） | SUCCESS。#279 因停 Jenkins 被打断而失败，只含文档改动 |

## 验收

- `iac-deploy`、`iac-apps` 两个身份下：Terraform 1.16.0、ansible-core 2.19.12、Node 22.23.3、Java 25.0.5.1。
- 两个 agent 在线，出站探针与预期一致。

## 回退

在 CT110 上用 `/root/toolchain-rollback-20261219` 恢复 `/opt/jenkins-toolchain` 和 `/var/lib/jenkins-agent-kit`，`dpkg -i` 旧离线包里的 `temurin-25-jre`，并用升级前的提交重跑 `deploy-jenkins-agent.yml`。
