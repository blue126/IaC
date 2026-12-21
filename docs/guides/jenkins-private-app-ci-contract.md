# 私有 n8n 作业的 peer 接入契约

此文件交给授权的应用所有者执行。本库不保存私有 Jenkinsfile、发布 helper 或应用源码。应用入口保持旧配置，直到所有者交回调度、凭据范围和完整清理证据；`ci/agent-jobs.yml` 中的 `n8n-rental` 入口默认未启用。

> 2026-12-17 更新：所有者已在私有仓库交回 `Jenkinsfile-peer`（n8n-rental PR #15），本契约改用新的基线。`n8n-rental-clasp-validation` 已退役：它验证的 clasp 部署路径在 main 上已不再使用。该 Jenkins 作业在 controller 上停用，也不再有 peer 入口。

> 2026-12-18 更新：首次 peer 运行（#28）证明 Jenkins 不提供加载 pipeline 时的 `GIT_COMMIT`（`skipDefaultCheckout` 下为空；git 插件 5.10.1 和 `readTrusted` 都会重新解析分支）。第 2 条改为与触发构建的 Gitea 推送 SHA 比对（n8n-rental PR #17），清理检查会等待 durable-task 的轮询进程退出。IaC 自己的 `Jenkinsfile-peer` 采用同样的检查（迁移设计 D4），源码地址为 `http://192.168.1.119:3000/homelab/IaC.git`。

> 2026-12-18 启用：controller 上的作业已切到 peer。#30 在 CT110 上以 `iac-apps` 发布成功并证明清理，#29 审批超时 abort 后也证明了清理。`ci/agent-jobs.yml` 以点名例外把 `n8n-rental` 设为 `enabled: true`（其他 peer 作业仍须为 false）。尚欠：agent 断线重连后的清理、与 IaC 部署的锁互斥，以及 Google stage 的实际运行。

> 2026-12-21 更新：Gitea 搬到 LXC 119 后，`SOURCE_URL` 改为 `http://192.168.1.119:3000/admin/n8n-rental.git`（n8n-rental PR #18），基线随之更新为 `cf45efc`，与 `ci/agent-jobs.yml` 的 `source_baseline` 一致。验收构建 #31、#32 见 `ci/agent-jobs.yml` 的 `evidence`。

> 2026-12-21 断线重连证据：#34 停在发布审批时，在 CT110 上停止 `jenkins-agent@iac-apps` 约 2 分钟。离线期间构建未结束，`iac-global` 仍由 #34 持有，marker 保留。agent 重连（新 JVM）后中止审批，`finally` 在新 JVM 上一次通过清理检查，marker 由流程删除，锁释放；CT110 只剩 agent JVM，workspace、TMPDIR 和 `@tmp/secretFiles` 为空，CT106 容器未重启（未发布）。下一次构建 #35 正常走到审批，中止后同样清理通过。未覆盖 sh 步骤执行中断线（审批前的 sh 只有数秒，发布阶段会触及生产）。

> 2026-12-21 锁互斥证据（同一时段的真实构建日志）：IaC-Homelab-Pipeline #297 进入 Deploy 的 `lock('iac-global')` 时记录 "locked by build n8n-rental #34"，等 #34 于 11:37:25 释放后才取得锁并开始 Terraform Plan；n8n-rental #35 于 11:51:44 记录 "locked by build IaC-Homelab-Pipeline #297"，#297 中止后于 11:53:03 取得锁，之后才写 marker、绑定凭据。两边都没有发布。IaC 主 pipeline 在 controller 上运行、不写 `iac-deploy` marker，所以这证明的是 `iac-global` 的双向互斥；双 marker 互斥要等 IaC 的 peer 作业启用后再证明。尚欠：Google stage 的实际运行。

| 对象 | 固定版本/摘要 |
| --- | --- |
| n8n-rental main（含 peer pipeline） | `cf45efcadfce93009f4f9c3b25b9a38ac79085fc` |
| 现行 `Jenkinsfile` SHA256（在 controller 上运行） | `cca50f5dd58d6ba038de5a936675a5233e40024a604571752b28a24ebd2ffdb1` |
| `Jenkinsfile-peer` SHA256 | `c6b5c57fbcc2cfa54fdbcf124f67948670f2d1882d74783ee80c1ee9952dea70` |

所有者的补丁只能调整 CI 身份、锁、审批和清理：

1. 发布作业用 `agent { label 'iac-apps' }`（单 executor）。checkout、Python、rsync 和 SSH 都以 `iac-apps` 用户直接在 agent 上运行。关闭 lightweight checkout，并设置 `disableResume()`、`disableConcurrentBuilds()`。
2. 作业固定从 `main` 取源码。检查实际 checkout 的 SHA 与解析出的 `main` 一致，也与触发本次构建的 Gitea 推送 SHA（webhook 的 `$.after`，作业变量 `webhook_after`）一致。pipeline 在推送之后加载，取源码时 `main` 仍指向该 SHA，说明期间没有新推送，pipeline 与源码来自同一提交。没有推送 SHA 的构建（手动构建）一律拒绝。前提是 `main` 只前进、不被强推回旧提交。源码和 pipeline 都通过匿名 HTTP 从 Gitea 只读读取（`http://192.168.1.119:3000/admin/n8n-rental.git`），不绑定 SCM 凭据。不接受任意 ref、命令或环境参数。
3. 工具只用 agent 上预装的 `/opt/jenkins-toolchain`（锁定 Node `22.23.3`、clasp `2.4.2` 和 `ci/agent-toolchain.lock.json`），运行时不下载。Google stage 用 `python3 ci/deploy-model-maintenance.py` 直接调用 Apps Script API，不需要 clasp。
4. 保留现有发布逻辑：
   - 本地 Python 调 n8n REST API。`https://n8n.willfan.me` 在内网解析到 `192.168.1.105:443`，`iac-apps` 的出站规则已放行这个地址。
   - 用 rsync 和 SSH 发布到 CT106，Docker 在 CT106 上执行。CT110 不得安装 Docker，也不得接入 Docker 或其 socket。
   - Gitea 只读 SCM 不用凭据，与 CT106 发布身份分开。
5. 发布 scope 为 `service:n8n`，与 IaC 的 `deploy-n8n.yml` 相同。整个作业放进 `lock('iac-global')`，与 IaC 部署互斥。锁覆盖源码检查、发布、验证和清理。
6. 在锁内、绑定任何凭据之前，检查 `/var/lib/jenkins-agent-markers/{iac-deploy,iac-apps}/in-progress` 都不存在（目录不可读也视为有运行），再用 noclobber 写入 `iac-apps/in-progress`。`n8n-api-key`、发布 SSH（`ct106-publish-ssh`）和 Google（`google-clasp`）分别放在各自 stage 的 `withCredentials` 里。n8n 与 CT106 发布前、Google stage 前，各有一次 `input submitter: 'iac-approvers'`。
7. 每次 run 使用独立的 HOME、TMPDIR 和 workspace。`finally` 里要证明清理完成：`@tmp/secretFiles` 下没有残留，本次 run 的子进程已全部退出，然后才删除 marker。无法证明时保留 marker、作业失败，等人工处理。

交回证据须包含：
- 补丁 commit，原、新 Jenkinsfile 的版本和审核记录；
- scope、网络与凭据版本；
- 实际运行的 node 与非 root UID；
- 发布成功、abort、断线重连三种情况下的清理；
- Node 和 clasp 版本；
- 与 IaC 部署的并发互斥；
- 实际 n8n/CT106 发布和 Google stage 各自的授权与结果。

应用源码留在所属的私有仓库。缺任何一项应用验收证据，controller 都不能归零。

切换步骤（所有者在 controller 上执行）：
1. 作业 `n8n-rental` 的 SCM 改为上面的匿名 HTTP 地址；
2. scriptPath 改为 `Jenkinsfile-peer`，lightweight 设为 false；Generic Webhook Trigger 增加变量 `webhook_after`（JSONPath `$.after`）；
3. 在 CT110 上重新应用 `deploy-jenkins-agent.yml`，出站规则才会包含 `192.168.1.105:443`。
