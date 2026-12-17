# 私有 n8n 作业的 peer 接入契约

此文件交给授权的应用所有者执行。本库不保存私有 Jenkinsfile、发布 helper 或 inline 修复 bundle。应用入口保持旧配置，直到所有者交回调度、凭据范围和完整清理证据；`ci/agent-jobs.yml` 中两个应用入口默认未启用。

已核实输入来自本任务先前对 CT107 的只读元数据调查：

| 对象 | 固定版本/摘要 |
| --- | --- |
| n8n-rental main | `a1fd564534a7ec991b5b7fb0c0a13e71bad3fe8a` |
| 原 Jenkinsfile SHA256 | `d892389ccd4d5f71b17dd390159032a39dc9e4f87fe3f042f619c0f3c42f0166` |
| ci/deploy-model-maintenance.sh SHA256 | `6041616a290f72e1c141646d3b8cf1badc47391510674a7779c84813279d4706` |
| inline validation script SHA256 | `faf60182d107aea9ac2185495d6b0f546c25c589b85fbf56b40c4f736b786b13` |
| inline bundle SHA256 | `dc24da1c7fdc60d5b3950c2d5f49bc60184163dc4eec1d86efa79d3cc10208ba` |
| repair commit | `662b89f160cdee4554e614264a181ab05bd7e101` |

validation 作业保留原 bundle 和测试 SHA；它的输入不是 main。测试体仍需应用所有者审计，本记录不等于代码审核结论。

> 2026-12-17 更新：CT110 已改为标准 Jenkins agent 流程（runner、admission、profile 均已删除），本契约按 `Jenkinsfile-peer` 的写法重写了第 1、2、6、7 条。

所有者的补丁必须只调整 CI 身份、锁、审批和清理：

1. 将发布与 validation 的 `agent { label 'iac-apps' }` 都指向 `iac-apps`（单 executor）。checkout、Python、rsync、SSH 和 clasp 都以 `iac-apps` 用户直接在 agent 上运行；关闭 lightweight checkout，并设置 `disableResume()`、`disableConcurrentBuilds()`。
2. 发布作业固定从 `main` 取源码，并检查实际 checkout 的 SHA 与解析出的 `origin/main` 一致；validation 固定为原 repair SHA 和 bundle 摘要，不接受任意 ref、命令或环境参数。作业默认 `enabled: false`。
3. 继续使用锁定 Node `22.23.3`、clasp `2.4.2` 和 `ci/agent-toolchain.lock.json` 中的完整 npm 锁。调用预装 `clasp`，Google stage 的运行时 `npx --yes` 改为预装路径。依赖只从已验证的离线 kit 提供。
4. 保留现有发布逻辑：本地 Python、rsync、SSH；Docker 在 CT106 执行。CT110 禁止安装 Docker 或接入 Docker/socket。Gitea SCM 只读身份与 CT106 发布身份分别保存。
5. 发布 scope 与 IaC `deploy-n8n.yml` 同时声明 `service:n8n`。整个作业放进 `lock('iac-global')`，与 IaC 部署互斥；锁覆盖源码检查、发布、验证和清理。
6. 在锁内、绑定任何凭据前，检查 `/var/lib/jenkins-agent-markers/{iac-deploy,iac-apps}/in-progress` 都不存在（目录不可读也视为有运行），再用 noclobber 写入 `iac-apps/in-progress`。发布 SSH（`ct106-publish-ssh`）和 Google clasp（`google-clasp`）分别放在各自 stage 的 `withCredentials` 里，每个 stage 前有 `input submitter: 'iac-approvers'`；validation 不绑定任何发布秘密。
7. 每次 run 使用独立的 HOME、TMPDIR 和 workspace。`finally` 里证明清理完成：`@tmp/secretFiles` 下没有残留，本次 run 的子进程已全部退出，然后才删除 marker；无法证明时保留 marker、作业失败，等人工处理。

交回证据须包含：补丁 commit、原/新 Jenkinsfile 版本和审核记录；scope、网络与凭据版本；实际 node 与非 root UID；发布与 validation 的成功、abort、断线重连后的清理；Node/clasp 版本；与 IaC 的并发互斥；实际 CT106 发布及 Google stage 的分别授权、结果。保留应用源码和 bundle 在所属私有仓库。缺任一应用验收证据时 controller 不能归零。

## validation repair 对象准备

应用所有者必须在受信 bare source 中准备原 repair commit `662b89f160cdee4554e614264a181ab05bd7e101`。从所属私有配置还原原 bundle，在私有环境核对 bundle SHA256 `dc24da1c7fdc60d5b3950c2d5f49bc60184163dc4eec1d86efa79d3cc10208ba`，执行 Git bundle verify 后导入专用 reviewed ref；不得把 bundle 或应用源码复制进本库。确认 `git cat-file -e <repair-sha>^{commit}`，并计算 `git ls-tree -r --full-tree <repair-sha>` 原始输出的 SHA256。把 repair SHA 与 tree 摘要写死在 validation 作业的 Jenkinsfile 里，作业开始时检查对象存在、SHA 与 tree 摘要都一致；缺失或不符直接失败，不回退 main。
