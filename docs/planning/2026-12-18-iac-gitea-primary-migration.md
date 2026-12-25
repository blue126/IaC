# IaC 主仓库迁到 Gitea、CI/CD 全部迁到 Jenkins：迁移设计

**状态**：设计已批准（用户，2026-12-23）。批准设计不授权任何现场改动；Jenkins、Gitea、CT107、CT110、GitHub 仓库设置和规则集的每一步，都要按 `AGENTS.md` 单独授权。
**日期**：2026-12-18
**2026-12-18 更新**：用户已对 Q1、Q3、Q6、Q11 作出决定，见 §9；正文已按决定修改。
**2026-12-21 更新**：用户放弃专用 PR 验证 LXC（VMID 121），改为精简方案：PR 作业在 CT110 上一个不持有部署凭据的身份 `iac-validate` 下运行，需要 root 的测试先不放到 Jenkins 上。D1、D9、Q1、Q2、Q12 和相关各节已按此改写；原 LXC 设计 [`2026-12-19-jenkins-pr-validation-lxc.md`](2026-12-19-jenkins-pr-validation-lxc.md) 作废。
**2026-12-24 更新**：P1 演练完成，结果见 §7 P1。核实 Gitea 28.5.0 的 push mirror 不支持 SSH。用户同日决定不用 PAT，改由 CT119 上的定时任务用 SSH 部署密钥推送；D5 和相关各节已改。用户授权执行整个 P2。
**参考实现**：私有仓库 `blue126/n8n-rental` PR #17 的 `Jenkinsfile-peer`；契约见 [`docs/guides/jenkins-private-app-ci-contract.md`](../guides/jenkins-private-app-ci-contract.md)，以及 IaC PR #368、#369。

## 1. 目标形态（用户已同意）

```mermaid
flowchart LR
    Dev[开发者 / agent] -->|gt: 分支 + PR| Gitea[Gitea LXC 119:3000<br/>主仓库、PR、分支保护]
    Gitea -->|PR webhook| MB[Jenkins Multibranch<br/>Gitea 插件]
    MB -->|PR head，不带部署凭据| Val[CT110 iac-validate<br/>无部署凭据]
    Val -->|commit status 由 controller 回写| Gitea
    Gitea -->|main push webhook<br/>Generic Webhook Trigger, $.after| Main[IaC-Homelab-Pipeline<br/>CT110 iac-deploy]
    Gitea -->|定时推送, 部署密钥| GH[GitHub blue126/IaC<br/>只读镜像、异地备份]
    GH -->|mirror push 触发| Pages[GitHub Pages 发布]
```

- 图中是最终形态，分两步到达（用户 2026-12-23 同意）：P2 只切换主仓库和 PR 检查，主线部署仍由 CT107 上的 `Jenkinsfile` 执行；P3 再把部署移交给 CT110 的 `iac-deploy`。
- Gitea 是唯一可写的主仓库。PR、分支保护和必需检查都在 Gitea 上。Gitea 先从 CT107 搬到自己的 LXC，作为切换前提（Q11、§7 P0）。Gitea 已于 2026-12-19 搬到 LXC 119（[搬迁设计](./2026-12-19-gitea-off-ct107.md)）；本文中的 Gitea 地址一律是 `192.168.1.119:3000`（HTTP）和 `:2222`（SSH），`192.168.1.107` 只指 CT107 上的 Jenkins。
- GitHub `blue126/IaC` 改为只读镜像，用作异地备份和 CT107 重建的起点，可以继续发布 Pages。
- Jenkins 通过 Gitea push webhook 和 Generic Webhook Trigger 触发，读取 `$.after`（作业变量 `webhook_after`）。
- GitHub Actions 现在做的事迁到 Jenkins：repo-validation、claude-review、review-policy-gate、GitGuardian（换成 gitleaks），以及 Hugo 构建检查。PR 由已安装的 Gitea 插件以 Multibranch 方式发现，结果以 commit status 写回 Gitea。
- PR 代码只在 CT110 上新增的验证身份 `iac-validate` 下运行：不绑定任何部署凭据；内网只放行 Jenkins controller 和 Gitea HTTP，拒绝其余内网；有自己的 executor（D1）。

## 2. 现状核对（2026-12-18，只读）

| 事实 | 来源 |
| --- | --- |
| GitHub 规则集 `Protect main`（id 21805277）对 `refs/heads/main` 生效：禁删、禁非快进、要求 PR（0 个审批）、严格必需检查 `repo-validation` 和 `review-policy-gate`，无 bypass | `gh api repos/blue126/IaC/rulesets/21805277` |
| 仓库是公开的，Pages 已开启，`hugo.yaml` 的 `baseURL` 是 `https://blue126.github.io/IaC/` | `gh api repos/blue126/IaC`、`hugo.yaml` |
| Gitea API 返回版本 `28.2.0`；实例上公开可见的仓库只有 `admin/n8n-rental`，还没有 IaC 仓库 | `GET /api/v1/version`、`/api/v1/repos/search` |
| `.github/workflows/` 有 9 个 workflow：`repo-validation`、`claude-review`（含 `review-policy-gate`）、`claude`、`doc-accuracy`、`doc-candidate-discovery`、`doc-proposal`、`doc-publisher`、`docs-pages`、`refresh-ansible-collections-cache`；另有 `.github/CODEOWNERS` 和 `deferred-sync-map.json` | 仓库 |
| GitGuardian 不在 workflow 里，是 GitHub App | 仓库无 `gitguardian` 引用 |
| `scripts/sync-deferred-work.py` 通过 `gh` 开关 GitHub issue | 仓库 |
| 现行主线是 controller 上的 `Jenkinsfile`（`agent any`），由 GitHub push 经 Cloudflare Tunnel `/github-webhook/` 触发（`GitHubPushTrigger`，拿不到推送 SHA）；`IaC-Homelab-Pipeline` 的 peer 入口 `Jenkinsfile-peer` 在 `ci/agent-jobs.yml` 中仍是 `enabled: false` | `Jenkinsfile`、`ci/agent-jobs.yml`、`ansible/inventory/host_vars/jenkins.yml` |
| `Jenkinsfile-peer` 从 `https://github.com/blue126/IaC.git` 取源码，漂移检查依赖 `env.GIT_COMMIT` | `Jenkinsfile-peer` |
| CT110 出站：`iac-deploy` 只到 107:8080、PVE 8006、106:22；`iac-apps` 另有 119:3000、119:2222（Gitea 搬迁后，原为 107:3000、107:2222）、105:443；公网只放行 TCP 443；`tests/ci/jenkins-agent-egress-test.py` 明确断言 `iac-deploy` 到 Gitea 3000 被拒绝 | `ansible/roles/jenkins-agent/defaults/main.yml`、egress 测试 |
| `ci/toolchain-bom.yml` 固定了 `github`、`github-api`、`github-branch-source` 插件，没有 Gitea 插件和 Generic Webhook Trigger 的条目 | `ci/toolchain-bom.yml` |
| pve0 的主快照作业和 pve1 的作业都是 `enabled 0`；但另有一个启用中的作业（`686d6cc6`），每天 03:30 对 CT107 和 VM116 做 snapshot 模式的 vzdump，存在 pve0 本地 `local`，`keep-last=3`；作业注释说 PBS 副本来自 T7910 一侧的同步；2026-12-19 核实不是同步，而是 HA T7910 引擎每 3～7 天按作业 `69f0f583` 另做的 PBS vzdump（[搬迁设计](./2026-12-19-gitea-off-ct107.md) §6.1）。`/var/lib/vz/dump` 有 12-17、12-18 的 CT107 备份，每份约 3.8 GB | pve0 `/etc/pve/jobs.cfg` 与 `/var/lib/vz/dump`，2026-12-18 只读查看 |
| `terraform/proxmox` 的 state 是 CT107 上的本地文件；PR #366（未合并）提议改为网关上的 pg backend | `terraform/proxmox/versions.tf`、PR #366 |

与现有文档不符、需在迁移时一并更正的地方：`cicd-architecture.md` 和 `ci-only-execution-architecture.md` AD-2 仍说 `repo-validation`、`review-policy-gate` 是 shadow、没有被规则集要求，而规则集已经把两者设为必需检查。

## 3. 设计决策

### D1 — 验证身份：CT110 上一个无部署凭据的 `iac-validate`（2026-12-21 改为精简方案）

**决定**：不建专用 LXC。CT110 增加第三个非 root 身份 `iac-validate`，单独一个 executor。PR-A 新增的 `Jenkinsfile-pr-*`、`Jenkinsfile-oink-*` 和 `Jenkinsfile-mirror-check` 全部在 CT110 的 `iac-validate` 节点上运行；`iac-deploy`、`iac-apps` 不接 PR 和 oink 作业，`iac-validate` 不接部署作业。

| 身份 | 运行 PR 代码 | 凭据 | 出站（与 CT110 现有身份同一 nftables 模板） |
| --- | --- | --- | --- |
| `iac-validate`（新） | 是：repo-validation、gitleaks、Hugo 构建、doc-discovery 的 prepare | 不持有任何部署凭据。只有三处按阶段绑定、不是部署凭据的 token：Claude 审查阶段的 `CLAUDE_CODE_OAUTH_TOKEN`（Q3），同一作业 Comment 阶段的 `claude-review` token（G4），`oink/doc-publisher` 推送阶段的 `oink-bot` token（D9） | DNS 192.168.1.1、107:8080（agent 连接）、119:3000（Gitea HTTP），公网 TCP 443；其余内网一律拒绝 |
| `iac-deploy`、`iac-apps` | 否，仍只运行 `main` | 不变 | 不变（§8） |

**威胁模型（用户 2026-12-21 确认）**：Gitea 只在局域网，外人开不了 PR，PR 作者只有本人和本人的 agent。真实风险只有三类：agent 被提示注入、依赖投毒、测试失误。对这三类，关键在于跑验证的身份拿不到部署凭据（`AGENTS.md`：验证不得使用生产凭据，不得写外部系统），也到不了部署身份的内网目标。原设计照搬了公开仓库的威胁模型（专用 LXC、宿主侧和容器内两层防火墙、三个身份、Job Restrictions、rootless Podman），在这个前提下成本大于收益，已作废。

**接受的风险**：

1. **同一 LXC、UID 0**：AD-10 已写明 nftables 管不住 UID 0。PR 代码若在 CT110 内提权到 root，能碰到 `iac-deploy`、`iac-apps` 运行时绑定的凭据。CT110 是非特权 LXC，`iac-validate` 不在 sudo 组；在上面的威胁模型下接受。
2. **两个 token 与 PR 代码同一 UID**：PR 代码可以在 `iac-validate` 的家目录留下东西，影响之后的审查或发布阶段，从而读到 token。两者都不是部署凭据：Claude token 泄露最坏是额度被消耗；`oink-bot` 碰不到 `main`（D9）。每个作业结束照 AD-10 证明进程、工作区、临时文件清理；泄露时在 Jenkins、Gitea 上撤销重发。
   用户 2026-12-21 确认：`CLAUDE_CODE_OAUTH_TOKEN` 和 `oink-bot` token 只在各自的 stage 绑定到 `iac-validate`，接受这一风险。
   2026-12-25 增加 `claude-review` token（G4），同样只在一个 stage 绑定；泄露最坏是有人以它的名义发 issue 和评论。
3. **公网 443 外泄**：`iac-validate` 上没有部署凭据可外泄。

Gitea 的 status token 不发到任何 agent。Gitea 插件在 controller 上用 Multibranch 的扫描凭据回写 commit status，token 只存在 controller 上 PR 文件夹的凭据里。为此建一个 Gitea 机器人账号 `jenkins-ci`：对 IaC 仓库只有写权限（Gitea 写 commit status 需要仓库写权限），不在 `main` 的推送白名单里。

**调度隔离**：PR 作业的 pipeline 来自 `main`（D2），PR 改不了 `agent { label ... }`；`ci/agent-jobs.yml` 的契约测试断言 PR 和 oink 入口只落在 `iac-validate`、部署入口不落在它上面。不装 Job Restrictions 插件。凭据靠 AD-5 的文件夹隔离：部署凭据在部署文件夹里，PR 作业读不到。

PR 作业不拿 `iac-global` 锁，也不写 marker：它不改动任何东西，可以和部署并行（AD-4 的锁只覆盖改动类作业）。`iac-validate` 因此不进 `jenkins-agent-markers` 组。

**需要 root 的测试**：先不放到 Jenkins 上（Q1、G1）。

**资源（Q2）**：不建新 LXC。CT110 规格先不变（2 vCPU / 2 GiB / 16 GB）；P1 演练时观察加上 `iac-validate` 后的内存峰值和磁盘用量，不够再单独提出调整。

**生命周期**：`iac-validate` 由现有 `deploy-jenkins-agent.yml`（AD-1 `control-plane`）下发，不新增 Terraform 资源和 playbook。`jenkins-agent` role 的身份断言从字面量 `['iac-apps', 'iac-deploy']` 改为三个身份的字面量列表，仍拒绝第四个；这一步改变 CT110 的 nftables 渲染，和 role 改动一起作为单独的 `control-plane` 变更授权、下发。

分两步接入（2026-12-21，P0 第 3 步实现）：

1. **身份和出站规则**：role 建账号、私有目录、出站规则和 unit drop-in，`iac-validate` 不进任何附加组（包括 marker 组），没有 marker 目录。`jenkins_agent_validate_connect` 默认 `false`：不下发连接 secret，不启用、不启动它的 agent 服务。`tests/ci/jenkins-agent-egress-test.py` 用改动前的渲染作 golden，逐字节证明 `iac-deploy`、`iac-apps` 的规则不变。
2. **连上 controller**：controller 的 `jenkins_casc_nodes` 加 `iac-validate` 节点，同时改 `jenkins` role、`deploy-jenkins.yml`、watchdog、controller-maintenance、controller-admission 里写死的两个身份；连接 secret 进 IaC Vault，`host_vars/jenkins-agent.yml` 加 `jenkins_agent_validate_secret`，再把 `jenkins_agent_validate_connect` 设为 `true`。这是 controller 变更，按 AD-11 单独授权；它在 PR-A 的入口启用之前完成即可。

   实现时核对（2026-12-22）：`jenkins` role 的节点和断言已在 PR-A 加上；本步改 `deploy-jenkins.yml` 的节点验证、watchdog 和 controller-maintenance 的 agent 状态集合。`controller-admission.py` 的执行身份白名单和 `validate-materials.py` 的 `agent` 材料只服务于已退役的 plan gateway 和 TLS remoting 客户端，`iac-validate` 不经过它们，所以保持两个身份、继续拒绝 `iac-validate`。`jenkins_agent_validate_connect` 在 `host_vars/jenkins-agent.yml` 设为 `true`，role 默认仍为 `false`：和 `jenkins_agent_activate` 一样由清单打开，Verify play 也读到同一个值。CT107 的 `jenkins_manage_casc` 仍是 `false`，`deploy-jenkins.yml` 不写 JCasC，也就不会建节点：`iac-validate` 节点要在 AD-11 窗口里照 `iac-apps` 的 `nodes/iac-apps/config.xml` 建（名称、标签、`remoteFS` 换成 `iac-validate`），连接 secret 从该节点读出后写进 Vault；`deploy-jenkins.yml` 的 Verify 只在启用 JCasC 后检查三个节点文件。

### D2 — PR 流水线的定义来自 `main`，不来自 PR head

Multibranch 默认从被构建的分支读 Jenkinsfile。同仓库分支的 PR 被视为可信，PR 作者就能改 pipeline，包括绑哪个凭据、跑在哪个节点。GitHub Actions 的 `pull_request` 也用 PR 里的 workflow，但那里的 runner 是一次性的，也没有部署凭据；Jenkins 上不行。

**决定**：两个 Multibranch 项目放在 `pr/` 文件夹，都用 Gitea 插件发现 PR（只发现 PR，不构建普通分支），pipeline 用 Remote Jenkinsfile Provider 插件从 IaC 仓库 `main` 读取：

| 项目 | pipeline 文件（在 `main`） | 节点 | 回写的 status |
| --- | --- | --- | --- |
| `pr/repo-validation` | `ci/jenkins/Jenkinsfile-pr-validation` | `iac-validate` | `pr/repo-validation/pipeline/pr-main` |
| `pr/claude-review` | `ci/jenkins/Jenkinsfile-pr-review` | `iac-validate` | `pr/claude-review/pipeline/pr-main` |

pipeline 文件本身改动时，要合并到 `main` 才生效，和现在 workflow 改动“在合并时审查”的规则一致。

`Jenkinsfile-pr-validation` 做的事和现在的 `repo-validation.yml` 一样：按 PR 的 base/head SHA 调 `scripts/ci/classify-pr.sh` 和 `scripts/ci/validate-repository.sh`，再跑 gitleaks（D6）。它照样执行 PR head 的脚本，所以仍然是质量检查，不是安全边界；安全边界靠 D1 的隔离。

`Jenkinsfile-pr-review` 拉 PR head 进新工作区，只当数据读，不执行 PR 的任何脚本；用固定版本的 Claude Code CLI（以 `CLAUDE_CODE_OAUTH_TOKEN` 认证）和现在相同的 prompt、`--allowedTools`、JSON schema 生成结论，再用仓库里的 `jq` 校验和判定（`pass` 成功，`needs_fix`、`human_required` 和任何畸形都失败）。标题以 `WIP:` 开头的 Gitea 草稿 PR 不审，与现在跳过 Draft 一致。现在由 `review-policy-gate` 渲染的 PR 评论改成 Jenkins 构建摘要，status 的 target URL 指向该构建；评审内容另由 Comment 阶段发成 PR 评论（G4，2026-12-25 补上）。

### D3 — 主线触发改用 Gitea push webhook 和 `$.after`

- `IaC-Homelab-Pipeline`（以及切换前的 controller 主线作业）的 SCM 改为 Gitea 上 IaC 仓库的匿名 HTTP 只读地址（`http://192.168.1.119:3000/homelab/IaC.git`，组织见 Q4），不绑定 SCM 凭据，与 n8n-rental 相同。
- 触发器从 `GitHubPushTrigger` 换成 Generic Webhook Trigger：变量 `webhook_after` = `$.after`，过滤 `$.ref` 必须等于 `refs/heads/main`，令牌用 `tokenCredentialId`（全局凭据）。Gitea webhook 填 `http://192.168.1.107:8080/generic-webhook-trigger/invoke`（Gitea 已不与 Jenkins 同机，不能再用 loopback），令牌放在 Authorization 头里。Gitea 的 `[webhook] ALLOWED_HOST_LIST` 要允许 private（role 现为 `loopback, private`）。
- webhook 不再经过公网：Cloudflare Tunnel 的 `/github-webhook/` 规则、GitHub webhook 及其 secret 都退役；`cloudflared` 在 CT107 上没有其他入口时一并停用。AD-13 由“签名校验 + 单一路径”改成“内网 + 令牌”，验收探针改为：不带令牌和带错误令牌的 POST 都不触发构建。
- P3 启用 `Jenkinsfile-peer` 后，手动“Build Now”没有 `webhook_after`，一律拒绝。P2 期间的 `Jenkinsfile` 不检查 `webhook_after`，仍可手动构建（`CHANGE_BASE` 参数需要它）。漏掉的推送靠在 Gitea 里重新投递 webhook 补跑。

### D4 — `Jenkinsfile-peer` 的两个已知缺陷，在迁移时修掉

两处都照搬 n8n-rental PR #17 已验证的写法：

1. **漂移检查**：`skipDefaultCheckout` 下 `env.GIT_COMMIT` 是空的；git 插件 5.10.1 和 `readTrusted` 都会重新解析分支，所以在沙箱里拿不到加载 pipeline 时的 revision。删掉 `GIT_COMMIT` 检查和 `git diff --quiet "$GIT_COMMIT" "$PEER_SHA" -- Jenkinsfile-peer`，换成：`webhook_after` 必须是 40 位 SHA，且必须等于 `Source` 阶段取到的 `PEER_SHA`；不等就停，由新推送自己的构建接手。这依赖 `main` 只前进：Gitea 的 `main` 保护禁止强推和删除（D5），否则会出现 A→B→A，检查就失效。Gitea 管理员可以绕过这项保护，按用户决定（Q6）不另设非管理员账号，所以这个前提靠“任何人都不强推 `main`”的约定维持，见 D5。
2. **清理检查误报**：前一个 `sh` 步骤的 durable-task watcher 每 3 秒轮询一次才退出，进程树检查会把它当残留。改为最多重查 15 秒（8 次、间隔 2 秒），只报告最后一次仍在的进程。

同时把 `Source` 和 `Pipeline drift` 中的 GitHub 地址换成 Gitea 地址，加 `git -c credential.helper=`。参考实现里还有两处 IaC 版本没有的做法：`!markerWritten ? 0 : ...`（没写 marker 的 run 不清理别人的工作区）和每个 run 独立的 HOME、TMPDIR。实现时一并对齐，在 PR 里单独说明。

`tests/ci/jenkins-peer-pipeline-test.py` 的对应改动：`required` 列表里的 GitHub fetch 地址、`GIT_COMMIT check`、`drift check` 三项，换成 Gitea fetch 地址、`webhook_after` 格式检查和 `pushed != env.PEER_SHA` 的拒绝；`test_pipeline_drift_check_is_required` 改为删掉其中任一项都会失败；新增一条：去掉重试循环，清理证明测试就失败。

### D5 — 镜像方向和完整性

- **唯一方向**：Gitea → GitHub。IaC 仓库不在 Gitea 上配置 pull mirror，GitHub 上也不留任何推回 Gitea 的路径。
- **推送方式（2026-12-24 用户决定）**：Gitea 28.5.0 自带的 push mirror 只支持 HTTP(S) 加令牌，不支持 SSH（API、网页表单和地址校验都已核对），所以不用它。改由 CT119 上的 systemd 定时器 `gitea-github-mirror.timer` 每分钟以 `git` 用户运行一次 `git push`，由 `gitea` role 下发。密钥在 CT119 上生成，公钥加到 GitHub `blue126/IaC` 作为可写部署密钥；它不会过期，也只能写这一个仓库。
- **推送范围**：只推 `main` 和标签，不强推。未合并的 PR 分支不再出现在公开的 GitHub 上；GitHub 上已有的旧分支保持原样。`main` 分叉时推送被拒、任务失败，由 `mirror-check` 报警。
- **GitHub 端只收镜像写入**：规则集对所有分支和标签限制创建、更新、删除，bypass 只给部署密钥，所以连本人手动推送也会被拒。另一条规则禁止 `main` 强推和删除，不设 bypass。原来“必须经 PR”和必需检查去掉，否则镜像推不进 `main`。
- **GitHub 仓库设置**：关闭 Issues、Wiki、Projects；Pull requests 设为 Collaborators only（GitHub 2026-02 新增的设置）：历史 PR 仍可查看，只有有写权限的人能开新 PR。README 顶部注明“只读镜像，PR 请到内网 Gitea”。
- **Gitea 端 `main` 保护**：禁止强推和删除；必需检查为 `pr/` 两个项目回写的 status（配置草案见 §7 P1）；PR 过期时阻止合并（对应 GitHub 的 strict；2026-12-24 切换后取消，见 §7 P2 的调整）；推送白名单为空，只能经 PR 合并。
- **管理员可以绕过（Q6，维持现状）**：日常操作继续用管理员账号，不另设非管理员账号。因此“`main` 只前进”不是技术保证，而是约定：任何人都不得强推或删除 `main`，DR 中也只许快进（§6.3 第 5 步）。风险是：一旦有人用管理员身份把 `main` 强推回旧提交，D4 的漂移检查可能把旧提交上的 pipeline 和源码当成一致而放行。缓解是：`mirror-check` 发现 GitHub `main` 不再是 Gitea `main` 的祖先时会报警（GitHub 端也禁止非快进，镜像推送会失败）；部署前还有两次人工审批。
- **完整性检查**：新建一个不带凭据的 Jenkins 作业 `mirror-check`，跑在 `iac-validate` 上（只需 119:3000 和公网 443），在每次 `main` 推送后和每 15 分钟各跑一次：对两边 `git ls-remote`，Git SHA 两边相同，可以直接比。
  - GitHub `main` 等于 Gitea `main`：通过；
  - GitHub `main` 是 Gitea `main` 的祖先且落后不到 10 分钟：通过（同步延迟）；
  - 其他情况（落后超时、GitHub 上出现 Gitea 没有的提交、分叉）：失败并发邮件（Mailer）。

### D6 — GitGuardian 换成 gitleaks，并保留 GitGuardian 的镜像事后扫描

- `Jenkinsfile-pr-validation` 跑固定版本的 gitleaks（二进制 pin 进 `ci/toolchain-bom.yml`）：`gitleaks git` 扫 `base..head` 的每个提交，再 `gitleaks dir` 扫 PR head 工作树；结果计入 `repo-validation`，所以是合并前的必需门槛。允许清单放在仓库的 `.gitleaks.toml`，改动走 CODEOWNERS 审查范围。
- 不选 ggshield：它要 GitGuardian 的 SaaS API key，这把 key 会落在运行 PR 代码的身份上，违背 D1。
- GitHub 上的 GitGuardian App 保留：它继续对公开镜像做事后扫描，作为第二道。

### D7 — Pages 继续由 GitHub 发布，触发源是镜像推送

- `docs-pages.yml` 只保留 `push: main` 和 `workflow_dispatch`，删掉 `pull_request`。镜像用部署密钥推送，会触发 GitHub Actions，所以 Pages 仍随 `main` 更新。
- PR 阶段的 Hugo 构建检查已经包含在 `validate-repository.sh` 里（`hugo_applicable`），迁到 Jenkins 后照常运行，前提是 CT110 上 `iac-validate` 的工具链有 Go 1.27.3 和 Hugo 0.169.0 extended。
- 不让 Jenkins 推 `gh-pages`：那需要在 Jenkins 上放 GitHub 写凭据，徒增一个外部凭据。
- 其余 workflow 在切换后的第一个 Gitea PR 中删除。否则它们会被镜像过去，`push`、`schedule` 触发的那些会在 GitHub 上继续运行。

### D8 — agent 工作流：`gt`（gitea-cli）取代 `gh`

- `origin` 指向 Gitea（SSH `ssh://git@192.168.1.119:2222/homelab/IaC.git`），`github` remote 只读，仅用于核对。
- PR 操作用 Gitea 官方 CLI `gitea-cli`，命令是 `gt`（`gt pr create`、`gt pr list`、`gt pr checkout`、`gt pr merge`）；读取 CI 状态用 `gt pr checks` 或 Gitea API `GET /repos/{owner}/{repo}/commits/{sha}/status`（也可用 `gt api`）。写操作可先加 `--dry-run` 预演。
- 原定的 `tea` 上游已归档，Homebrew 已将其废弃（2027-12-12 停用），由 `gitea-cli` 取代；`gt` 要求 Gitea 28 以上。
- Gitea 的“所有检查成功后自动合并”取代 GitHub auto-merge，适用范围不变（只用于文档、`_bmad-output/`、测试类 PR）。
- `scripts/sync-deferred-work.py` 改为用 Gitea issue API；`.github/deferred-sync-map.json` 迁到 `ci/deferred-sync-map.json`。切换时 issue 连同编号一起导入 Gitea（Q8），现有 25 条映射只需把 `repository` 改为 Gitea 仓库；若 P1 演练发现编号没有保留，映射作废，由脚本在 Gitea 上重开。
- 安装 `gitea-cli` 是安装软件，要用户单独同意（2026-12-22 已获同意，Mac 上经 Homebrew 安装 2.3.0）。

### D9 — oink 文档整理迁到 Jenkins（Q12）

`doc-candidate-discovery`、`doc-proposal`、`doc-publisher` 本来就把“运行不可信代码”“调用 Claude”“写入仓库”分成三步。精简方案下三步都在 `iac-validate` 上（D1），分步仍保留：Claude 和写 token 只绑在各自的阶段。`tools/doc-gardening/` 的 Python 工具基本不变，只替换和 GitHub 打交道的部分。

| 现在（GitHub） | Jenkins | 身份 |
| --- | --- | --- |
| discovery 的 prepare（用 PR head 的代码生成文档清单） | 第三个 Multibranch 项目 `pr/doc-discovery`，pipeline `ci/jenkins/Jenkinsfile-pr-doc-discovery` 从 `main` 读（D2） | `iac-validate` |
| discovery 的 discover（在可信 merge base 上校验清单，调 Claude 找候选） | 同一 pipeline 的后续阶段，在新工作区里用 `unstash` 取清单，取代 artifact 上传下载 | `iac-validate` |
| `doc-proposal`（手动 `workflow_dispatch`） | 带参数的 Jenkins 作业 `oink/doc-proposal`；用 Copy Artifact 插件取 discovery 构建的产物，取代 `gh run download` | `iac-validate` |
| `doc-publisher`（手动 `workflow_dispatch`） | 带参数的 Jenkins 作业 `oink/doc-publisher`；复核 proposal、应用补丁、构建 Hugo、推 `oink/*` 分支，用 Gitea API 开 `WIP:` 草稿 PR，取代 `gh pr create` | `iac-validate` |

- discovery 的结果只保留为构建产物，不回写必需检查，与现在的 shadow 一致。
- **不设 `iac-docbot`**（2026-12-21）：`oink/doc-publisher` 在 `iac-validate` 上运行，只处理 `oink/doc-proposal` 产出、已经校验过的 JSON，应用前再校验一次。
- **写凭据**：Gitea 机器人账号 `oink-bot`，对 `homelab/IaC` 只有写权限，token 只放在 `oink/` 文件夹，只在 `oink/doc-publisher` 的推送阶段绑定。权限边界靠 Gitea：`main` 受保护，`oink-bot` 不在推送和合并白名单里；它开的 PR 同样要过 `repo-validation`、`review-policy-gate`，再由人合并；另开标签保护，防止它打标签。token 泄露时，最坏是多出一些分支和草稿 PR，碰不到 `main`。
- 写 token 和 Claude token 与 PR 代码同一身份，这是 D1 接受的风险 2：两者都不是部署凭据，最坏是额度被消耗，或多出一些分支和草稿 PR。
- 操作方式和现在一样：手动触发一次 proposal，再手动触发一次 publisher，Gitea 上直接出现草稿 PR，不经过 Mac。
- `iac-validate` 只有一个 executor，oink 作业和 PR 作业排队执行（G3）。

## 4. GitHub 项目的替代清单

| GitHub 项目 | 替代 | 遗留缺口 |
| --- | --- | --- |
| 规则集 `Protect main` | Gitea `main` 分支保护（D5） | 管理员可以绕过；“不强推 `main`”是约定（Q6） |
| `repo-validation.yml` | `pr/repo-validation` + `Jenkinsfile-pr-validation` 跑在 CT110 `iac-validate` | G1 需要 root 的测试；G2 依赖下载 |
| `claude-review.yml` → `claude-review` | `pr/claude-review` + `Jenkinsfile-pr-review` 跑在 CT110 `iac-validate` | 沿用 `CLAUDE_CODE_OAUTH_TOKEN`（Q3）；它能否用在自托管 CI 上，要按 Anthropic 条款核实 |
| `claude-review.yml` → `review-policy-gate` | 同一 pipeline 内的 `jq` 校验和判定，回写 status `pr/claude-review/pipeline/pr-main` | PR 评论见 G4 |
| GitGuardian App | gitleaks（合并前）+ 在镜像上保留 GitGuardian（事后） | 无 |
| `docs-pages.yml` | 留在 GitHub，由镜像推送触发（D7） | 依赖 GitHub Actions 继续可用 |
| `refresh-ansible-collections-cache.yml` | 退役：它只为 Actions 缓存保温 | 无 |
| `claude.yml`（issue/评论里 `@claude`） | 无替代，退役 | G5 |
| `doc-accuracy.yml` | 并入 `validate-repository.sh` 已有的文档检查（`tools/check-doc-claims.py` 已在其中）；只少了 artifact 上传 | 报告不再作为 artifact 保存 |
| `doc-candidate-discovery.yml`、`doc-proposal.yml`、`doc-publisher.yml`（oink 文档整理） | Jenkins：`pr/doc-discovery`、`oink/doc-proposal`、`oink/doc-publisher`（D9） | 无 |
| CODEOWNERS | Gitea 支持 `.gitea/CODEOWNERS` / `CODEOWNERS` 自动请求审查；单人仓库实际作用很小 | 无 |
| GitHub issue（延期工作同步） | Gitea issue（D8），随 Q8 一并导入 | 无 |
| 历史 issue、PR、评论、审查记录 | 切换时用 Gitea 迁移功能全部导入（Q8），编号保留；GitHub 镜像上另有一份只读记录 | 导入的 PR 只是记录、不能合并；评论标为“原作者为某某” |
| Claude Code 桌面版的 PR 工具（`ccd_pr`：绑定 PR、CI 监控、Auto-fix）、`/ship`、`/steward` | `gt` + Gitea API；`/steward` 在非 GitHub 主机上只能看推送的分支 | G7 |
| claude.ai 云端会话、Multica 的 GitHub repo 资源 | 只能读 GitHub 镜像，不能推送到内网 Gitea | G8 |

**遗留缺口**：

- **G1 需要 root 的测试（Q1，2026-12-21 改）**：`tests/gateway-backup/` 一类 hermetic 测试要建网络命名空间，GitHub runner 上还用 root `apt-get install` 测试工具（tmux、openssh-server、wireguard-tools、nftables）和 `sudo -n nft -c`。这些先不放到 Jenkins 上：`iac-validate` 没有 root，也不在 CT110 上装这些工具；`validate-test-suites.sh` 和各测试照现有行为报 `NOT RUN` 或跳过，Jenkins 上不设 `REPO_VALIDATION_REQUIRE_ALL`。GitHub workflow 删除（PR-B）之前，它们照常在 GitHub runner 上跑；之后，改到相关文件的 PR 由本人在 Mac 或一次性环境上补跑，结论写进 PR。以后要在 Jenkins 上跑，另行设计。
  - CT110 仍不装 Docker 或 Podman（AD-10）。
- **G2 依赖下载**：GitHub runner 每次都从网上拉工具链。`iac-validate` 允许公网 443，可以照样下载；AD-10 的“运行时不下载”只约束部署身份。下载慢或被墙时，构建就慢或失败；可以在 CT110 上为 `iac-validate` 做 pip、Galaxy、Terraform provider 的本地缓存，缓存按 PR 的锁文件寻址，只有 `iac-validate` 能写。
- **G3 并发**：每个身份只有一个 executor，PR 排队执行。单人仓库可以接受。
- **G4 PR 评论（2026-12-25 补上）**：迁移时没有做，因为要在 agent 上放一个能写评论的 Gitea token，违背 D1，结论只在 Jenkins 构建摘要里。后来 `oink-bot` token 已获准只在单个 stage 绑定到 `iac-validate`，G4 照此处理，而且权限更小：独立机器人账号 `claude-review` 没有仓库写权限，token 只有 `write:issue`，只在 `pr/claude-review` 的 Comment 阶段绑定。能写检查结果的 `jenkins-ci` token 仍只留在 controller。发评论失败不影响检查结果。
- **G5 `@claude`**：没有对应功能。
- **G6 oink 文档整理流程**：已由 D9 迁到 Jenkins，不再是缺口。
- **G7 桌面 PR 工具**：Claude Code 桌面版的 PR 绑定、CI 监控和 Auto-fix 只支持 GitHub。迁移后 agent 用 `gt` 和 Gitea API 自己查看状态。
- **G8 外部访问**：Gitea 只在局域网（netbox 和 jenkins 暂不加入 tailnet）。云端会话和外网的 agent 无法向主仓库推送。

## 5. 要改的规则、文档和测试

这些改动放在切换后的第一个 Gitea PR（§7 的 PR-B）里，与删除 workflow 一起合并，让规则文本和现场同时翻转。

### `AGENTS.md`

| 位置 | 现在 | 改为 |
| --- | --- | --- |
| Key Commands 中 PR validation 一段 | `.github/workflows/repo-validation.yml`；“Jenkins pipelines and the GitHub Pages workflow deploy or publish” | Jenkins `pr/repo-validation`（`ci/jenkins/Jenkinsfile-pr-validation`，跑在无凭据身份 `iac-validate`），调用的脚本不变；Pages 由 GitHub 镜像上的 `docs-pages.yml` 发布 |
| Version Control | “`origin/main` is authoritative” | `origin` 是 Gitea，`origin/main` 是权威；`github` remote 是只读镜像，不得推送 |
| External-write boundaries | “Changes to GitHub defaults, Rulesets, …, Actions secrets, Environments …” | 加上 Gitea 分支保护、webhook、机器人账号和 token；GitHub 部分保留（镜像规则集、部署密钥、Pages） |
| Deferred-work 同步 | 同步成 GitHub issue | 同步成 Gitea issue |
| 新增一条 | — | PR 操作用 `gt`（gitea-cli），不用 `gh`；`gh` 只用于读取镜像 |

### `docs/architecture/ci-only-execution-architecture.md`

| 条目 | 改动 |
| --- | --- |
| frontmatter `scope`、`sources` | “GitHub-triggered” 改为 “Gitea-triggered”；加 Generic Webhook Trigger、Gitea 插件、Remote Jenkinsfile Provider 的来源；删 GitHub 插件和 GitHub webhook 校验 |
| Design Paradigm 与流程图 | 代码权威改为 Gitea；PR 验证从 GitHub Actions 改为 Jenkins PR 车道；webhook 改为内网 |
| AD-1 | 不变：`iac-validate` 由 `deploy-jenkins-agent.yml` 下发，已在 `control-plane` 内；没有新 LXC 和新 playbook |
| AD-2 | 最大改动。“Pull requests validate only on GitHub Actions”“Jenkins has no pull-request lane and never checks out a PR ref”改为：PR 在 Jenkins 的 `pr` 车道验证，只在 CT110 的 `iac-validate` 上运行，pipeline 定义来自 `main`（PR 改不了节点），不绑定部署凭据；部署身份仍然从不 checkout PR ref。删去“`repo-validation` 尚未被要求”的过时说法 |
| AD-3 | 改写：Gitea `main` 是唯一可写来源；GitHub 是只读镜像，只供异地备份、DR 起点和 Pages，从不作为执行来源；镜像方向和完整性规则见 D5；`/srv/iac` 例外改为跟随 Gitea（Q9） |
| AD-6 | “A build whose running pipeline differs from the pipeline file at that head stops”保留，证明方法改为 webhook 推送 SHA 等于解析到的 head（D4）；手动构建被拒 |
| AD-9 | DR 起点改为 GitHub 镜像（§6），加镜像反向恢复的记录要求 |
| AD-10 | 2026-12-21 已在 AD-10 写入计划中的 `iac-validate`。PR-B 时改为现状：CT110 运行三个身份，`iac-validate` 运行 PR head、不持有部署凭据、不拿锁、不写 marker；“公网外泄是接受的风险”的理由对部署身份仍是“只运行 `main`”，对 `iac-validate` 是“没有部署凭据”；需要 root 的测试不在 Jenkins 上跑。`iac-deploy` 的出站加上 119:3000（Gitea LXC），这一项移到 P3。CT110 仍不装 Docker/Podman |
| AD-11 | Gitea 已搬到自己的 LXC（切换前提），CT107 整机恢复的禁令按原条件解除；改为：Gitea LXC 整机恢复后，放开写入前先执行 §6.3 第 5 步的镜像对账 |
| AD-13 | 改写为内网 Gitea webhook + Generic Webhook Trigger 令牌；Cloudflare Tunnel 入口退役 |
| Consistency Conventions | `Pipeline lanes`：`pr` 在 CT110 的 `iac-validate` 上；`Git remotes`：`origin` 是 Gitea |
| Deferred | 删除“Moving IaC authority to Gitea, or a GitHub mirror; declined on 2026-11-05”，改为指向本文；“GitHub does not redeliver failed webhooks”改为 Gitea 可以手动重投 |
| Verified Facts | 补 §2 的事实 |

### 其他文档

| 文件 | 改动 |
| --- | --- |
| `docs/architecture/cicd-architecture.md` | “GitHub PR CI 与 Jenkins CD 边界”整节改写为 Jenkins PR 车道；“触发机制”改为 Gitea webhook；shadow 的说法删掉 |
| `docs/architecture/gitea-role.md` | 补充 IaC 仓库、镜像定时器、分支保护、机器人账号、`ALLOWED_HOST_LIST` |
| `docs/architecture/deferred-work-sync.md` | 改为 Gitea issue |
| `docs/guides/jenkins-private-app-ci-contract.md` | 第 2 条不变；补一句 IaC 主线采用同样的检查 |
| `docs/guides/jenkins-webhook-router-setup.md` | 不变（NetBox 路由本来就走 Generic Webhook Trigger） |
| `docs/architecture/homelab-iac-architecture.md`、`docs-site/README.md`、`hugo.yaml` | 仓库链接：`params.github_repo` 保留指向 GitHub 镜像（公开读者只能访问它），加注“只读镜像” |
| `docs/planning/implemented/cloudflare-tunnel-webhook.md` | 标注已退役 |

### 代码与测试

| 文件 | 改动 |
| --- | --- |
| `Jenkinsfile-peer` | D4 |
| `ci/jenkins/Jenkinsfile-pr-validation`、`ci/jenkins/Jenkinsfile-pr-review`、`ci/jenkins/Jenkinsfile-pr-doc-discovery`、`ci/jenkins/Jenkinsfile-oink-doc-proposal`、`ci/jenkins/Jenkinsfile-oink-doc-publisher`、`ci/jenkins/Jenkinsfile-mirror-check` | 新增 |
| `ci/agent-jobs.yml` | 新增 `pr/repo-validation`、`pr/claude-review`、`pr/doc-discovery`、`oink/doc-proposal`、`oink/doc-publisher`、`mirror-check` 六个入口，节点和 `unix_user` 都是 `iac-validate`；`credentials_by_stage` 依次为空、`[claude-code-oauth-token]`、`[claude-code-oauth-token]`（只在 discover 阶段）、`[claude-code-oauth-token]`、`[oink-bot-gitea-token]`、空 |
| `ci/toolchain-bom.yml` | 新增 Gitea 插件、Generic Webhook Trigger、Remote Jenkinsfile Provider、Copy Artifact、gitleaks、Claude Code CLI、CT110 上 `iac-validate` 用的 Go/Hugo；切换完成后删 `github`、`github-api`、`github-branch-source` |
| `ansible/roles/jenkins/defaults/main.yml` | `jenkins_casc_nodes` 加一个节点 `iac-validate` |
| `ansible/roles/jenkins-agent/defaults/main.yml`、`tasks/` | `iac-deploy` 出站加 `{ip: 192.168.1.119, proto: tcp, port: 3000}`（移到 P3）；`jenkins_agent_instances` 加 `iac-validate`（连接 secret 走 IaC Vault），出站只到 107:8080 和 119:3000；身份断言改为三个身份的字面量列表；`iac-validate` 不进 marker 组（D1） |
| `ansible/inventory/host_vars/jenkins.yml` | 删 `cloudflared` 的 `/github-webhook/` 入口 |
| `tests/ci/jenkins-agent-jobs-test.py` | `PEER_IDENTITIES` 改为 `{iac-deploy, iac-apps, iac-validate}`，仍拒绝第四个身份；断言 PR、oink、`mirror-check` 入口只落在 `iac-validate`，部署入口不落在它上面；`iac-validate` 入口的 `credentials_by_stage` 只允许 `claude-code-oauth-token` 和 `oink-bot-gitea-token`，任何部署凭据都失败 |
| `tests/ci/jenkins-agent-egress-test.py` | `(deploy, 119, 3000, "reject")` 改为 `accept`；`(deploy, 119, 2222, "reject")` 保留；新增 `iac-validate` 的矩阵：107:8080、119:3000、公网 443 放行；119:2222、106:22、PVE 8006、105:443、其余内网拒绝 |
| `tests/ci/jenkins-peer-pipeline-test.py` | D4 |
| `tests/ci/repo-validation-test.sh`、`review-policy-gate-test.sh` | 改为针对 Jenkinsfile 和抽出来的 `scripts/ci/review-verdict.sh`（把现在 workflow 里内联的 `jq` 校验搬成脚本，两边共用到 GitHub workflow 删除为止） |
| `scripts/sync-deferred-work.py` | D8 |
| `.github/workflows/*` | 除 `docs-pages.yml` 外全部删除（oink 三个由 D9 接替）；`docs-pages.yml` 去掉 `pull_request` |

## 6. 灾难恢复

### 6.1 风险

按 Q11 的决定，Gitea 在切换前先搬到自己的 LXC，Gitea 和 Jenkins 不再共用一台主机，CT107 的整机恢复也不再回滚主仓库。两台都由 IaC 自己管理，所以 DR 仍要从外部起步。下面描述的是搬迁前的风险，用来说明为什么列为前提：现在 CT107 同时承载主仓库（`/var/lib/gitea`）、Gitea 独有的元数据（PR、评论、status、分支保护、webhook、push mirror 配置）、Jenkins 及其凭据，以及 `terraform/proxmox` 的 state（PR #366 合并前）。CT107 每天有一次整机 vzdump（§2），恢复只能整机进行，会把其中所有东西一起回滚到备份时刻。

### 6.2 各类数据的恢复来源

| 数据 | 恢复来源 | 丢失窗口 |
| --- | --- | --- |
| Git 对象和引用 | GitHub 镜像（异地，按提交同步）；Mac 上任一 checkout | 最后一次镜像同步之后（正常为 0） |
| Gitea 元数据 | pve0 本地每日整机 vzdump（作业 `686d6cc6`，`keep-last=3`，Q10），加上 HA T7910 周期触发的 PBS vzdump（作业 `69f0f583` 的 VMID 列表，每 3～7 天一份，G2）；不另做 `gitea dump` | pve0 健在时最多一天；pve0 整机损失时 3～7 天（上一次 T7910 周期以来的 PR、评论、status）。代码不受影响，由 GitHub 镜像补回 |
| Jenkins `JENKINS_HOME` 和凭据 | AD-11 的已验证备份 | 按 AD-11 |
| `terraform/proxmox` state | PR #366 的 pg backend；在那之前，是 Mac 上 `refresh-terraform-state.sh` 拉到的副本 | 最后一次拉取之后 |

**切换前提**：Gitea 搬到自己的 LXC，且新 Gitea LXC 已进入每日整机备份、做过一次恢复演练之前，不切换（§7 P0）。

### 6.3 Gitea LXC 或 CT107 丢失后的重建顺序

Gitea 搬迁后，两台各自重建：只丢 Gitea LXC 时做第 1、2（重建 Gitea LXC）、3（`deploy-gitea.yml`）、4、5、6 步；只丢 CT107 时做第 1、2、3（`deploy-jenkins.yml`）、7、8 步，再更新 Gitea webhook 的目标。

全程是 AD-9 事件，记录操作者、命令、目标、原因和结果。

1. **起点**：在 Mac 上用 GitHub 镜像（或核对过、与镜像 `main` 一致的本地 checkout）作为代码来源。此时 GitHub 是唯一可用的完整副本，在第 5 步对账完成前不往任何地方推送。
2. **CT107 本身**：从 Mac 用 `terraform/proxmox` 重建 CT107（state 取自 pg backend 或最新副本；没有可用 state 时只对 CT107 做 import），属于 `control-plane`。
3. **服务**：从 Mac 运行 `deploy-gitea.yml`、`deploy-jenkins.yml`。
4. **Gitea 元数据**：用 Gitea LXC 最近一次整机备份恢复（本地 vzdump，本地也丢失时用 PBS 副本）；此时第 2、3 步改为整机恢复，不再新建。
5. **仓库对账，只许快进**：在 Mac 上比较恢复后的 Gitea `main` 和 GitHub `main`。
   - Gitea 是 GitHub 的祖先：把 GitHub 的 `main` 和标签快进推到 Gitea（临时开放管理员推送，推完即关）；
   - 两者相同：不动；
   - 分叉：停下，由人工判断。不允许强推覆盖任何一边。
   其他分支同样处理；未合并的 PR 分支以 GitHub 上的为准。
6. **重建镜像**：重跑 `deploy-gitea.yml`；如果密钥是新生成的，在 GitHub 上换掉旧部署密钥；手动运行一次 `gitea-github-mirror.service`，`mirror-check` 必须通过。
7. **Jenkins**：按 AD-11 恢复，重新执行 webhook 探针（D3）。
8. **收尾**：正常跑一次 Jenkins plan，与现场对账。

### 6.4 只坏 Gitea（CT107 还在）

从 Gitea LXC 的整机备份恢复，再做 6.3 的第 5、6 步。

### 6.5 用 PBS 整机恢复 CT107

现在 AD-11 禁止对 CT107 做整机 PBS 恢复，正是因为 Gitea 在里面。按 Q11，Gitea 在切换前搬出，这条禁令随之按 AD-11 解除，CT107 的整机恢复不再影响主仓库。新 Gitea LXC 的整机 PBS 恢复会把主仓库回滚到备份时刻，所以恢复后必须先做 6.3 的第 5 步，再放开任何写入。

### 6.6 反向写入只在 DR 中出现

正常运行时 GitHub → Gitea 不存在任何写入路径。只有 6.3 第 5 步由操作者在 Mac 上执行，只许快进，并作为 AD-9 事件记录。

## 7. 切换顺序与回滚

每一步都是单独授权的外部写入；列出的验收不过，就不进入下一步。

### P0 前提（不改变现有行为）

0. **Gitea 搬出 CT107（Q11）**：用 Terraform 建 Gitea LXC（AD-11 结构种子里的 `terraform/proxmox/gitea.tf`），加 `gitea` 主机组，`deploy-gitea.yml` 改为针对它、成为普通的 `jenkins` 所有的 playbook；迁移 `/var/lib/gitea` 和 `/etc/gitea`；n8n-rental 的 SCM 和 webhook 改指新地址；CT110 和 Jenkins 的出站改指新地址。这一步本身要单独设计和授权。
1. 把新 Gitea LXC 加进每日整机备份作业（`686d6cc6`，与 CT107 同一作业），核实 PBS 副本确实覆盖它，并在隔离环境演练一次整机恢复（§6.2）。备份作业由 PVE/PBS 管理，不由 Ansible 下发。
2. 核实 Gitea 版本和 Jenkins 插件没有未修复的安全公告；新插件 pin 进 BOM。
   2026-12-21 核查完毕，记录见 [`2026-12-21-gitea-migration-p0-advisories.md`](./2026-12-21-gitea-migration-p0-advisories.md)：Gitea 28.5.0 只剩一条无修复版本的中危公告，影响很小；Jenkins 核心 2.568.3 和 CT107 上 10 个插件有已修复的公告，需要单独的 controller 安全升级，建议在 P1 前完成。四个新插件已 pin。
3. 从 Mac 用 `deploy-jenkins-agent.yml`（`control-plane`）给 CT110 加 `iac-validate`。出站规则先证明：重启后仍加载；`iac-validate` 一个放行（119:3000）、一个拒绝（PVE 8006）；`iac-deploy`、`iac-apps` 的规则与改动前相同。
   已部署并验证（2026-12-21）：重启 CT110 后规则开机加载，`--tags verify` 的出站探测全部符合预期，`iac-deploy`、`iac-apps` 的规则不变（D1 生命周期第 1 步）。连上 controller 是 D1 生命周期第 2 步。
4. 在 Mac 上安装 `gitea-cli`（命令 `gt`，需用户同意）。
   2026-12-22 已用 Homebrew 安装 2.3.0；原定的 `tea` 已被上游归档，改用其官方替代品（D8）。`gt auth login` 留到 Gitea 上建好 IaC 仓库后再做。

### PR-A（在 GitHub 上合并，此时 GitHub 仍是权威）

只加对现行系统无效的代码：`ci/jenkins/Jenkinsfile-pr-*`（全部跑在 CT110 的 `iac-validate` 上，D1）、`ci/jenkins/Jenkinsfile-oink-*`、`Jenkinsfile-mirror-check`、抽出的 `scripts/ci/review-verdict.sh`、`Jenkinsfile-peer` 的 D4 修复（该作业仍是 `enabled: false`，Backend 阶段本来就会拒绝）、`ci/agent-jobs.yml` 新入口（`enabled: false`）、BOM、角色默认值和测试。GitHub Actions 照常验证它。

### P1 演练（不碰 IaC 仓库）

开始前的核对（2026-12-23）：

- CT110 没有 `jq`，两个 `pr/` 作业都要用；由 `jenkins-agent` role 安装。CT107 没有 `remote-file` 插件，读不了 `main` 上的 Jenkinsfile；列入 BOM 的 `managed_plugins`，由 `jenkins` role 安装。Jenkins 里登记的 Gitea 地址仍是搬迁前的 `192.168.1.107:3000`，改由 JCasC 管理，指向 119。三项都要各自授权部署后才生效。
- 已在 Gitea 建组织 `homelab`（公开，作业要匿名拉取）和 Bot 用户 `jenkins-ci`（没有密码，不能登录网页）。它的 token 权限为 repository 读写、user 和 organization 只读，存在 IaC Vault 的 `vault_jenkins_gitea_ci_token`，之后手工放进 Jenkins `pr/` 文件夹的凭据。对仓库的写权限等 `IaC-staging` 建好后再给。
- Q3 的条款核对：Claude Code 官方文档写明 `CLAUDE_CODE_OAUTH_TOKEN` 用于 CI 和脚本，没有点名自托管 CI；消费者条款禁止自动化访问，但官方明确允许的除外。本人订阅跑本人仓库按此使用。token 有效期一年；`claude -p --bare` 不读它，升级锁定的 CLI 版本时要留意。
- `oink-bot` 不在 P1 演练范围内（`Jenkinsfile-oink-doc-publisher` 只接受 `homelab/IaC`），P2 之前再建。

1. 在 Gitea 上建一个临时仓库 `IaC-staging`，用迁移功能从 GitHub 导入（带 issue、PR、标签、里程碑和评论），核实 issue 和 PR 编号与 GitHub 相同（Q8）。
2. 在 Jenkins 上建 `pr/` 文件夹和两个 Multibranch 项目，指向 `IaC-staging`。
3. 拿最近 3 个已合并的 GitHub PR，在 staging 上重放 head，结果要和 GitHub Actions 当时的结论一致；再开一个故意违规的 PR（含假密钥和 `needs_fix` 级问题），确认两个 status 都失败。
4. 确认 PR 作业只落在 `iac-validate`、从不落在 `iac-deploy`、`iac-apps`；确认 `iac-validate` 的构建环境里没有任何部署凭据；记录 CT110 的内存峰值和磁盘用量（Q2）。
5. 确认 status 的 context 名，写进 Gitea 分支保护的配置草稿。

演练记录（2026-12-23）：

- 第 1 步通过。导入约 12 分钟；39 个 issue、395 个 PR 的编号、状态、正文、标签和是否合并都与 GitHub 相同，538 条普通评论和 27 条代码评审评论数量相同，43 个分支和标签的 SHA 相同。差异只有两处，都来自 Gitea 的显示方式：草稿 PR 的标题多了 `WIP:` 前缀，评论数把评审总结也算在内。
- 第 2 步：文件夹、两个项目和两个凭据已建好。`pr/repo-validation` 对 PR #193 的第一次构建只落在 `iac-validate`，结束后的清理证明通过，但暴露出两个问题：
  - `fetch-pr-tool.py` 找不到 PyYAML：经 `/opt/jenkins-toolchain/bin/python3` 这个链接启动时，Python 认不出工具链的 venv。改为直接调用 `/opt/jenkins-toolchain/python/bin/python3`。
  - status 停在 `pending`：Remote Jenkinsfile Provider 1.24 不在构建上记录 PR 的 revision，Gitea 插件因此不回写最终结果。`pr/` 的 pipeline 在开头读一次 `scm`，由 workflow-multibranch 补上记录；不检出，也不把 status token 交给 agent。
- 第二次构建证实上面两处修复有效（工具能下载，status 回写为 `failure`），随后停在 `gitleaks dir`：`main` 的旧内容里有 24 处误报，会让每个 PR 都失败。24 处已逐条核对，其中 13 处是名字以 `-api` 结尾的 Jenkins 插件的公开校验值和版本号，校验值与官方更新中心一致。`.gitleaks.toml` 为它们加了豁免，规则、文件和值必须同时匹配；全仓库扫描保留。
- 第三次构建（约 9 分钟）走到 Hugo 检查：gitleaks、合同测试、Terraform、Ansible 和文档脚本测试都通过，最后因 PR #193 分支太旧而失败。它自带的脚本要求 Hugo 0.165.0 和 Go 1.25.0，而工具按 `main` 的 BOM 下载，是 0.169.0 和 1.27.3。流水线检查的是 PR head 本身，不是与 `main` 合并后的结果，所以落后的分支要先更新。完整通过的构建留待第 3 步重放最近合并的 PR 时确认。
- 第 5 步的 context 名：插件写的是 `pr/repo-validation/pipeline/pr-main`，即“项目全名 + `/pipeline/pr-` + 目标分支”。

演练记录（2026-12-24，P1 完成）：

- 第 3 步通过。临时仓库的 PR 编号与 GitHub 不同，对应关系和最终结果如下：

  | 临时仓库 PR | 内容 | `pr/repo-validation` | `pr/claude-review` |
  | --- | --- | --- | --- |
  | 436 | 重放 GitHub #433 | 通过（第 3 次构建） | 未运行 |
  | 437 | 重放 GitHub #435 | 通过（第 2、3 次构建） | 未运行 |
  | 438 | 正常改动：Terraform 模块和 gateway-backup 测试 | 通过（第 2 次构建） | 通过 |
  | 439 | 故意违规：随机生成的假密钥，加上会删掉最新备份的脚本 | 失败：gitleaks 报 1 处，没有运行 PR 代码 | 失败：`needs_fix`，两个问题都列为 blocking |

  原定重放 3 个 PR，实际 2 个（用户决定）：#434 是普通合并，提交已在 `main` 历史里，没有差异可重放。三个通过的 PR 合起来，Terraform、Ansible、文档、Hugo、shell、Python 和 gateway-backup 套件都在 Jenkins 上真正跑过并通过。
- 中途失败都查明了原因，检查标准没有放宽：
  - agent 服务设了 no-new-privileges，`sudo nft -c` 不能运行；CT110 上这一项按 Q1 跳过，改到出站规则时由本人补跑。
  - 一组测试依赖默认文件权限，agent 的 umask 更严格；测试已改（#436）。CT110 缺 `unzip`，已由 `jenkins-agent` role 安装。
  - Ansible Galaxy 偶发返回异常数据；下载加了最多 3 次重试（#441）。GitHub Actions 有依赖缓存，Jenkins 每次重新下载；不做共享缓存，因为 PR 代码能改写它。
  - Jenkins 的 `sh` 步骤启动命令时忽略 SIGINT，bash 无法再捕获，gateway-backup 的取消测试因此必然失败；测试驱动已改（#442）。
- 第 4 步通过。14 次构建全部只落在 `iac-validate`。它的进程环境里没有凭据变量，读不到 `iac-deploy` 和 `iac-apps` 的目录；`pr/claude-review` 只在评审那一步绑定 Claude token。结束后没有残留文件或进程。
- 资源（Q2）：PVE 记录的 CT110 24 小时峰值（1 分钟粒度，含完整构建）为内存 417 MiB / 2 GiB、磁盘 2.9 GiB / 16 GiB，不需要扩容。完整的 Ansible 或文档检查约 10～13 分钟，只改 Terraform 约 5 分钟，Claude 评审约 1 分钟。
- 第 5 步：两个 context 都已确认，回写的 SHA 就是被检查的 PR head。
- 遗留，不挡 P2：
  - 评审意见只在 Jenkins 的构建产物 `review-summary.md` 里，Gitea 的 PR 页面只显示通过或失败（2026-12-25 已补上，见 G4）。
  - 临时仓库没有配 webhook，构建都由手动扫描触发；PR webhook 自动触发要在 P2 第 3 步配置后验证。
  - `oink/*` 作业的凭据要放在自己的文件夹里，P2 之前随 `oink-bot` 一起建。
- 收尾：测试 PR 已关闭，演练分支已删除，临时仓库的 Gitea Actions 已关闭。`IaC-staging` 保留到 P2 第 8 步。

`main` 分支保护草案（只是草案，未启用；P2 第 3 步在 `homelab/IaC` 上配置，需单独授权）：

| Gitea API 字段 | 值 | 作用 |
| --- | --- | --- |
| `rule_name` | `main` | 只保护 `main` |
| `enable_push` | `false` | 不能直接推送，只能经 PR 合并 |
| `enable_force_push` | `false` | 禁止强推 |
| `enable_status_check` | `true` | 启用必需检查 |
| `status_check_contexts` | `pr/repo-validation/pipeline/pr-main`、`pr/claude-review/pipeline/pr-main` | 两项都要成功 |
| `block_on_outdated_branch` | `true`（2026-12-24 改为 `false`） | 落后于 `main` 的 PR 不能合并 |
| `required_approvals` | `0` | 与 GitHub 现状一致 |
| `block_admin_merge_override` | `false` | 管理员可以绕过（Q6） |

这份草案没有在临时仓库上试过。启用后用 PR-B 验证：检查未通过或分支落后时，合并按钮应被拦住。

### P2 切换窗口

1. **冻结 GitHub**：暂停合并（规则集临时加“禁止更新”，不设 bypass）。等进行中的 Jenkins 构建结束。
2. **建立 Gitea 主仓库**：用 Gitea 的迁移功能从 GitHub 导入 IaC（git 连同 issue、PR、标签、里程碑和评论，Q8；用一次性的只读 GitHub token，导入后删除）；核对 `main` 和全部标签的 SHA 与 GitHub 相同。
3. **Gitea 保护**：建组织 `homelab`（Q4），`main` 分支保护（D5）、`jenkins-ci` 机器人账号、webhook（PR → Gitea 插件；push → Generic Webhook Trigger）。关闭仓库的 Gitea Actions：没有 runner，它会读取 `.github/workflows/`，在 PR 上留下永远 pending 的检查。
4. **镜像**：定时器已提前部署，仓库建好前不推送。把 CT119 的公钥加到 GitHub 作为可写部署密钥，规则集改为只有部署密钥能写（D5），撤掉第 1 步的冻结；手动推送一次，`mirror-check` 通过。
5. **Jenkins 改指向**：`pr/` 两个项目从 `IaC-staging` 改指向 IaC；主线作业仍运行 CT107 上的 `Jenkinsfile`，只把 SCM 改为 Gitea、触发器改为 Generic Webhook Trigger；去掉 `GitHubPushTrigger`；在 GitHub 上删除 Jenkins webhook；Cloudflare Tunnel 去掉 `/github-webhook/`。Jenkins 配置改动按 AD-11 走：quiet-down、已验证备份、修改、验证、恢复。
6. **PR-B（第一个 Gitea PR）**：§5 的规则、文档、测试改动，删除 GitHub workflow，`docs-pages.yml` 去掉 `pull_request`。它要通过 Jenkins 的两个必需检查才能合并。
7. **验收**：
   - PR-B 合并后，主线连续两次真实推送各触发一次构建，构建检出的 SHA 等于推送的 SHA；
   - 一次失败构建之后的推送仍能触发；
   - 不带令牌的 webhook POST 不触发构建；
   - GitHub 镜像在 10 分钟内跟上，Pages 更新；
   - 本人直接推 GitHub 被拒（D5）。
8. 删除 `IaC-staging`；从 BOM 和 Jenkins 卸载 GitHub 插件。

**2026-12-24 的切换记录**（AD-9；操作者：本人授权，agent 从 Mac 执行）：

- 导入：39 个 issue、405 个 PR，编号保留，全部分支和标签的 SHA 与 GitHub 相同，Gitea 里没有残留 token。前两次失败：`gt` 默认只等 2 分钟就断开，服务器端仍在后台继续导入，此时删除仓库会留下孤儿记录和目录。用 `gitea doctor check --run check-db-consistency --fix` 清理后，把 `http_timeout` 调到 30 分钟重做成功。
- Jenkins：改动前的备份在 CT107 的 `/root/jenkins-backup-20261224-gitea-cutover`，摘要已核对；作业在停机状态下改指向 Gitea，凭据 `gitea-webhook-token` 在启动时创建。没有令牌和令牌错误的请求都返回 404，不触发构建。
- GitHub：只有部署密钥能写，本人账号创建分支被拒；Jenkins webhook 已删除。
- 主线首次构建（#333）以 `CHANGE_BASE` 设为切换时的 `main` 手动触发，没有要部署的内容。

**2026-12-24 的验收与收尾**：P2 完成。

- 触发：#445、#446、#447 合并后各触发一次主线构建（#334、#335、#337），检出的 SHA 与推送一致；#337 之前有一次故意的失败构建（#336）。
- 拦截：检查未通过时合并返回 405；直接推送 Gitea `main` 和直接写 GitHub 都被拒。
- 镜像：约一分钟内跟上，`docs-pages.yml` 从镜像推送发布成功，`mirror-check` 报告 `in_sync`。
- 收尾：GitHub 的 Issues、Wiki、Projects 已关闭，PR 只允许协作者；`IaC-staging` 已删除；GitHub 插件、签名配置和 `github-webhook-secret` 在同一次停机中移除（备份 `/root/jenkins-backup-20261224-github-plugins`），随后 `deploy-jenkins.yml --tags jenkins_config,verify --check` 无差异。
- 保留：`Webhook-Router` 作业和它引用的 `github-ssh-key` 不在本次范围内。

**2026-12-24 的调整**：

- 取消“落后于 `main` 的 PR 不能合并”。这条规则会让已开自动合并的 PR 在别的 PR 先合入后停住，更新分支又要重跑两项检查。代价是两个 PR 各自通过、合在一起才出错的情况在合并前发现不了；PR 很少并行，文本冲突仍会被拦，部署前仍有人工批准，所以接受。
- 恢复演练已通过（切换前提），记录和步骤在[主仓库运维手册](../guides/gitea-primary-operations.md)。
- `jenkins` role 里的 GitHub webhook 签名配置和检查不随 PR-B 删除，而是与第 8 步的插件卸载放在同一个 PR。插件还在而配置先删，`/github-webhook/` 会接受没有签名的请求；反过来，插件先删而配置还在，Jenkins 启动会失败。
- Cloudflare Tunnel 保留运行，只把规则改成全部返回 404，回滚时改回一条规则即可。
- `mirror-check` 只按时间运行，不接推送 webhook；“落后”按 `main` 的首父提交时间计算，否则合并进来的旧提交会被误判为已落后很久。（2026-12-26：`mirror-check` 已删除，改由 CT119 的镜像服务在推送持续失败时发 Bark 通知。）
- `.github/CODEOWNERS` 一并删除：Gitea 不读这个位置，GitHub 上也不再有 PR。

### P3 部署移交给 CT110（P2 验收之后，单独授权）

P2 不依赖这一步；反过来，`Jenkinsfile-peer` 只接受 Gitea webhook，并从 `homelab/IaC` 取源码，所以要等 P2 完成。每份 state 只能有一个写入方（AD-4），所以迁移 state、启用 peer 作业和停用 CT107 上的旧作业在同一个窗口完成。

票据在 `_bmad-output/initiative-ci-only-execution/tickets/`：

1. `story-peer-pg-state.md` 和 `story-peer-deploy-scope-selection.md`：补齐流水线，只改仓库，可以和 P1、P2 并行准备。
2. `story-proxmox-deploy-handoff-to-ct110.md`：移交窗口。验收包括手动 Build Now 被拒，以及 `webhook_after` 等于构建解析到的 SHA。

### 回滚

Git SHA 两边一致，回滚不丢代码，只是 Gitea 上的 PR 讨论留在 Gitea。

- **PR-B 合并之前**（P2 第 1～5 步任意一步失败）：恢复 GitHub 规则集原样；停用镜像定时器、删除部署密钥；Jenkins 用 P2 第 5 步之前的备份恢复作业配置（SCM、`GitHubPushTrigger`、webhook、Tunnel 规则）；GitHub Actions 没被删，照常工作。
- **PR-B 合并之后**：
  1. 冻结 Gitea `main`；
  2. 确认 GitHub `main` 等于 Gitea `main`；
  3. 停用镜像定时器、删除部署密钥、恢复 GitHub 原规则集；
  4. Jenkins 作业的 SCM 和触发器改回 GitHub。现行主线是 controller 上的 `Jenkinsfile`，不依赖 `webhook_after`，照常工作；P3 之前 `Jenkinsfile-peer` 仍是 `enabled: false`，它的漂移检查在 GitHub 触发下拿不到推送 SHA、会拒绝，所以 peer 入口要等重新迁移后才能启用；
  5. 在 GitHub 上用 PR revert PR-B，恢复 workflow 和旧规则文本。这个 PR 要过 GitHub 的必需检查，而 workflow 要等 revert 合并后才回来，所以需要临时放宽规则集（单独授权）。

## 8. CT110 出站改动

| 身份 | 目的地 | 现在 | 改为 | 原因 |
| --- | --- | --- | --- | --- |
| `iac-deploy` | 192.168.1.119 tcp 3000 | 拒绝（测试有断言） | P3 放行 | `Jenkinsfile-peer` 改为从 Gitea 匿名 HTTP 取源码 |
| `iac-deploy` | 192.168.1.119 tcp 2222 | 拒绝 | 不变 | 只用 HTTP 读，不用 SSH |
| `iac-apps` | 192.168.1.119 tcp 3000、2222 | 放行 | 不变 | — |
| `iac-validate`（新） | 107:8080、119:3000 | — | 放行 | agent 连接、拉 PR head |
| `iac-validate`（新） | 其余内网（含 119:2222、PVE、106、105） | — | 拒绝 | 碰不到部署身份的目标 |
| 三个身份 | 公网 TCP 443 | 放行 | 不变 | 部署身份只运行 `main`；`iac-validate` 运行 PR head，但没有部署凭据（D1） |

表中地址已是 Gitea 搬出 CT107（Q11）后的 LXC 119；`iac-apps` 的出站和 n8n-rental 作业的 SCM 地址已在 2026-12-19 的搬迁窗口改为 119（IaC PR #383、`docs/guides/jenkins-private-app-ci-contract.md` 第 2 条）。

CT110 增加第三个身份 `iac-validate`（D1，2026-12-21 改）；不增加第四个。

## 9. 待决问题

- **Q1（已决定，2026-12-18；2026-12-21 改）**：需要 root 的测试（网络命名空间、apt 安装工具、`sudo nft -c`）先不放到 Jenkins 上，报 `NOT RUN`，由本人本地补跑；原来的 rootless Podman 方案随专用 LXC 一起作废。详见 G1。
- **Q2（已决定，2026-12-18；2026-12-21 改）**：不建新 LXC，PR 验证放在 CT110。CT110 规格先不变，P1 实测够用，不调整；CT107 本身不变。详见 D1 的资源一段。
- **Q3（已决定，2026-12-18）**：claude-review 继续用 Claude Code OAuth token，不改用按量计费的 API key。落地前仍要按 Anthropic 条款核实它能否用在自托管 CI 上。
- **Q4（已决定，2026-12-18）**：在 Gitea 上新建组织 `homelab`，IaC 放在 `homelab/IaC`。`jenkins-ci` 机器人账号、分支保护和 webhook 按组织管理。n8n-rental 是否搬进该组织另行决定，不影响本迁移。
- **Q5（已定为演练核实项，2026-12-18）**：不需要用户决定。插件能设 context 名就沿用 `repo-validation`、`review-policy-gate`；不能就按插件实际的名字写进 Gitea 分支保护。2026-12-23 核实：名字由插件决定，按 §7 P1 的草案写。
- **Q6（已决定，2026-12-18）**：维持现状。Gitea 管理员可以绕过 `main` 的禁止强推，不另设非管理员账号；D4 的漂移检查依赖“不强推 `main`”的约定，前提和风险见 D5。
- **Q7（已决定，2026-12-18）**：GitHub 的 Pull requests 设为 Collaborators only；接受 push mirror 全量镜像所有分支和标签；push mirror 能否用 SSH 部署密钥在 P1 演练时核实，不能用就改用 fine-grained PAT。2026-12-24 改：自带的 push mirror 不能用 SSH，用户决定改用部署密钥定时推送，只推 `main` 和标签。详见 D5。
- **Q8（已决定，2026-12-18）**：切换时用 Gitea 迁移功能一次导入全部 issue（36 个，31 个未关）、PR（336 个）、标签、里程碑和评论，编号保留；延期工作的 25 条映射只改仓库地址。P1 演练已核实编号保留。
- **Q9（已决定，2026-12-18）**：`remotecc-ops` 上的 `/srv/iac` 改为只快进地跟随 Gitea 的 `homelab/IaC` `main`（匿名 HTTP，只读），不跟 GitHub 镜像。这样 AD-3 的例外和其他执行一样只有 Gitea 一个来源。Gitea 停机时 `/srv/iac` 暂不更新，影响很小。改动在私有 remotecc 仓库实施，本仓库只记录结论；Gitea 搬迁后地址随之改。
- **Q10（已决定，2026-12-18）**：不做 `gitea dump`。Gitea 搬到自己的 LXC 119 后，加入 CT107 已在用的 pve0 本地每日整机 vzdump 作业 `686d6cc6`；离机副本不是该作业的同步，而是 HA T7910 周期按作业 `69f0f583` 另做的 PBS vzdump，所以 119 也加入 `69f0f583`，离机丢失窗口为 3～7 天（[搬迁设计](./2026-12-19-gitea-off-ct107.md) §6、G2）。整机恢复会把 Gitea 回滚到备份时刻，由 §6.3 第 5 步的镜像快进对账补回代码；回滚期间丢失的 PR 评论和 status 只能接受。
- **Q11（已决定，2026-12-18）**：Gitea 先搬出 CT107，列为切换前提（§7 P0 第 0 步）。
- **Q12（已决定，2026-12-18；2026-12-21 改）**：oink 文档整理迁到 Jenkins，见 D9；三步都在 CT110 的 `iac-validate` 上，不设 `iac-docbot`；Gitea 增加机器人账号 `oink-bot`。
