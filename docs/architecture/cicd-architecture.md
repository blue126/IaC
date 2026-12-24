# CI/CD 架构设计文档

> Homelab IaC 的持续集成与部署：Jenkins、Gitea、GitHub 各自做什么，怎么配置，以及正在进行的迁移走到了哪一步。

**最后核对**：2026-12-23，对照了仓库代码以及 CT107、CT110、CT119、GitHub 的现场只读检查。

## 概述

代码从提交到上线分两段，互不替代：

- **PR 验证（CI）**：合并前检查代码，不使用部署凭据，不改动任何线上系统。
- **部署（CD）**：代码进入 `main` 后，Jenkins 生成 Terraform plan，经人工批准后再执行 Terraform 和 Ansible。

本仓库正从“GitHub 为主仓库”迁到“Gitea 为主仓库、CI 全部在 Jenkins”。**现在生效的仍是 GitHub**；Gitea 和 Jenkins 的 PR 检查已在临时仓库里演练通过，还没有切换。

| 环节 | 现在生效 | 切换后（目标） |
|------|----------|----------------|
| 主仓库 | GitHub `blue126/IaC` | Gitea `homelab/IaC` |
| PR 检查 | GitHub Actions | Jenkins `pr/` 项目，在 CT110 的 `iac-validate` 上运行 |
| 密钥扫描 | GitGuardian（GitHub App） | gitleaks（合并前）+ GitGuardian（扫描镜像） |
| 部署触发 | GitHub webhook，经 Cloudflare Tunnel | Gitea webhook，只走内网 |
| 部署执行 | Jenkins controller（CT107） | 先不变；之后单独移交给 CT110 的 `iac-deploy`（`Jenkinsfile-peer`） |
| GitHub 的角色 | 主仓库、CI、Pages | 只读镜像、异地备份、Pages |

相关文档：

- [CI-only 执行架构](./ci-only-execution-architecture.md)：必须遵守的规则（下文的 AD-x 都指它）。
- [Gitea 迁移设计](../planning/2026-12-18-iac-gitea-primary-migration.md)：迁移的决策（D1～D9）、步骤和演练记录。
- [Gitea role 设计](./gitea-role.md)：Gitea 的安装和变量。
- [私有应用接入 Jenkins 的契约](../guides/jenkins-private-app-ci-contract.md)：n8n-rental 这类应用仓库的要求。

## 系统架构

### 现在生效的架构

```mermaid
flowchart LR
    Dev["开发者 / agent"] -->|"分支 + PR"| GH["GitHub blue126/IaC<br/>主仓库"]
    GH -->|"PR"| GHA["GitHub Actions<br/>repo-validation<br/>review-policy-gate"]
    GHA -->|"必需检查"| GH
    GH -->|"push webhook"| CF["Cloudflare Tunnel<br/>/github-webhook/"]
    CF --> C["CT107 Jenkins controller<br/>IaC-Homelab-Pipeline"]
    C -->|"人工批准后<br/>Terraform、Ansible"| Infra["Proxmox 与各服务"]
    GT["CT119 Gitea<br/>n8n-rental"] -->|"push webhook"| C
    C -->|"n8n-rental 作业"| Apps["CT110 iac-apps"]
    GH -->|"main 上的文档改动"| Pages["GitHub Actions<br/>发布 GitHub Pages"]
```

### 切换后的架构

分两步到达：先切换主仓库和 PR 检查，部署仍由 CT107 执行；验收后，再把部署移交给 CT110。下图是最终形态。

```mermaid
flowchart LR
    Dev["开发者 / agent"] -->|"gt：分支 + PR"| GT["CT119 Gitea homelab/IaC<br/>主仓库、分支保护"]
    GT -->|"发现 PR"| C["CT107 Jenkins controller"]
    C -->|"PR 代码，无部署凭据"| V["CT110 iac-validate"]
    C -->|"回写检查结果"| GT
    GT -->|"main push webhook"| C
    C -->|"main 代码"| D["CT110 iac-deploy"]
    D -->|"人工批准后"| Infra["Proxmox 与各服务"]
    GT -->|"push mirror"| GH["GitHub 只读镜像"]
    GH --> Pages["GitHub Pages"]
```

### 主机

三台都是 pve0 上的 Debian 12 非特权 LXC，由 `terraform/proxmox/` 定义。

| 主机 | 地址 | 规格 | 作用 | 部署入口 |
|------|------|------|------|----------|
| `jenkins`（CT107） | `192.168.1.107:8080` | 2 核 / 2 GB / 16 GB | Jenkins controller；目前也直接执行部署作业 | `deploy-jenkins.yml`，只从 Mac 运行 |
| `jenkins-agent`（CT110） | `192.168.1.110` | 2 核 / 2 GB / 16 GB | Jenkins agent，三个互相隔离的执行身份 | `deploy-jenkins-agent.yml`，只从 Mac 运行 |
| `gitea`（CT119） | `192.168.1.119`，HTTP `3000`、SSH `2222` | 1 核 / 1 GB / 8 GB | Git 服务 | `deploy-gitea.yml` |

Jenkins 和 Gitea 都只在局域网提供服务，不加入 tailnet。唯一的公网入口是 Cloudflare Tunnel 上的 GitHub webhook 路径。两者之间以及 agent 的连接都是明文 HTTP，部署时的 SSH 也不核对主机密钥，因此安全性依赖局域网可信。

## Jenkins 设计与配置

### Controller（CT107）

| 项目 | 当前值 |
|------|--------|
| Jenkins | 2.580.3 |
| Java | Temurin 25 |
| Terraform / ansible-core | 1.16.0 / 2.19.6（CT110 的工具链是 2.19.12） |
| 内置 executor | 2（过渡期；部署作业迁到 CT110 后降为 0） |
| 登录 | Jenkins 自带账号，登录用户有完全控制权 |

版本以 `ci/toolchain-bom.yml`（BOM）为准：它固定 Jenkins 核心、Java、插件、Terraform 和 PR 工具的版本，也固定 CT110 上的 Ansible；插件和 PR 工具还固定 SHA-256。controller 自己的 ansible-core 不在 BOM 管理范围内，所以版本略旧。

### 哪些配置由代码管理

JCasC（Configuration as Code）让 Jenkins 从文件加载配置。模板是 `ansible/roles/jenkins/templates/jenkins.yaml.j2`。

| 配置 | 由谁管理 |
|------|----------|
| 三个 agent 节点、内置 executor 数 | JCasC |
| 全局锁 `iac-global` | JCasC |
| GitHub webhook 签名校验 | JCasC（引用凭据 `github-webhook-secret`） |
| Gitea 服务器 `homelab-gitea`（`http://192.168.1.119:3000`，不自动建 webhook） | JCasC |
| JCasC、`remote-file` 及其依赖（共 9 个插件） | `jenkins` role，按 BOM 的 `managed_plugins` 安装 |
| 其他插件 | 手工安装，BOM 只记录版本；安全升级用 `upgrade-jenkins-security.yml` |
| Cloudflare Tunnel | `ansible/inventory/host_vars/jenkins.yml` |
| 凭据 | 在 Jenkins 网页手工录入。JCasC 不写 `credentials:`，因为它会整段替换现有凭据 |
| 作业和文件夹 | 手工创建，配置保存在 Jenkins 里，尚未代码化 |

`ci/agent-jobs.yml` 登记各作业的节点、pipeline 文件和凭据，供契约测试核对；它不会创建作业。

**修改 controller 的规则（AD-9、AD-11）**：只能从 Mac 执行。先让 Jenkins 进入 quiet-down，等构建结束，做好备份并验证，再修改、验证、恢复。会改动文件或插件的运行，必须提供授权编号和已验证的备份编号，否则在写入前停止。运行时限定标签，避免装上 Tailscale。先预检：

```bash
ansible-playbook playbooks/deploy-jenkins.yml --tags jenkins_config,verify --check --diff
```

### Agent（CT110）

一台主机上有三个非 root 身份，各有自己的 agent 服务、家目录、工作区和一个 executor。agent 主动用 WebSocket 连接 controller，因此 controller 不需要登录 CT110。

| 身份 | 运行什么 | 部署凭据 | 可访问的内网地址 |
|------|----------|----------|------------------|
| `iac-deploy` | 本仓库 `main` 的部署（尚未启用） | 按阶段绑定 | Jenkins、`192.168.1.50` 和 `.52` 的 PVE API、CT106 SSH |
| `iac-apps` | 私有应用部署，如 n8n-rental | 按阶段绑定 | Jenkins、Gitea（HTTP 和 SSH）、CT106 SSH、内部反向代理 443 |
| `iac-validate` | PR 代码的检查；计划中还有 `oink/*` 和 `mirror-check` | **没有**；部分阶段会绑定 Claude token 或 `oink-bot` token | Jenkins、Gitea HTTP |

隔离措施：

- **网络**：nftables 按身份限制出站。除上表和指定的 DNS 外，其他内网地址一律拒绝；公网只放行 TCP 443。规则表没有加载时，agent 不会启动；规则内容是否正确，由部署后的 verify 检查。
- **权限**：systemd 设了 `NoNewPrivileges`，三个身份都不能用 `sudo` 提权；系统目录只读。
- **资源**：每个 agent 服务最多使用 1.5 GB 内存，不使用 swap。
- **清理**：PR 作业结束时必须证明工作区、临时文件和进程都已清理，否则构建失败。

接受的风险（迁移设计 D1，前提是只有本人和本人的 agent 能开 PR）：

- **共用一个 LXC**：PR 代码如果能提权到 root，就能碰到另外两个身份的部署凭据。
- **共用 `iac-validate` 身份**：PR 代码不提权，也可能留下文件影响后面的作业，从而读到 Claude token 或 `oink-bot` token。最坏的结果是 Claude 额度被消耗，或多出一些分支和草稿 PR；两者都改不了 `main`，也不能部署。
- **节点连接密钥**：agent 自己的连接密钥也能被 PR 代码读到，拿到它就能冒充 `iac-validate` 节点，而且清理工作区不会更换它。怀疑泄露时要重新生成。
- **公网 443**：可能被用来外传数据，但 `iac-validate` 上没有部署凭据。

### 作业

| 作业 | 代码来源 | Pipeline 文件 | 运行位置 | 触发 | 状态 |
|------|----------|---------------|----------|------|------|
| `IaC-Homelab-Pipeline` | GitHub `main` | `Jenkinsfile` | controller | GitHub push | 生效 |
| `n8n-rental` | Gitea `admin/n8n-rental` `main` | `Jenkinsfile-peer` | `iac-apps` | Gitea push（带令牌） | 生效 |
| `pr/repo-validation` | Gitea `homelab/IaC-staging` 的 PR | `ci/jenkins/Jenkinsfile-pr-validation` | `iac-validate` | 手动扫描 | 演练通过，等待切换 |
| `pr/claude-review` | 同上 | `ci/jenkins/Jenkinsfile-pr-review` | `iac-validate` | 手动扫描 | 演练通过，等待切换 |
| `Webhook-Router` | GitHub `master` | `Jenkinsfile-webhook-router` | controller | NetBox webhook | 旧作业，仍指向旧分支名 |

`Jenkinsfile-peer`（部署迁到 `iac-deploy`）、`pr/doc-discovery`、`oink/*` 和 `mirror-check` 的代码已在仓库里，作业还没启用。

### 凭据

只列名称和用途。凭据的值不写进仓库；IaC 凭据的原件在 Ansible Vault。

| 位置 | 凭据 | 用途 |
|------|------|------|
| 全局 | `github-ssh-key` | 从 GitHub 拉取本仓库 |
| 全局 | `github-webhook-secret` | 校验 GitHub webhook 签名 |
| 全局 | `ansible-vault-password` | 解密 Ansible Vault |
| 全局 | `proxmox-deploy`、`ansible-deploy-ssh` | 为 `Jenkinsfile-peer` 准备的部署凭据 |
| 全局 | `n8n-api-key`、`ct106-publish-ssh`、`google-clasp` 等 | 应用部署 |
| `pr/` 文件夹 | `jenkins-ci-gitea` | 发现 PR、回写检查结果；只在 controller 上使用，不发给 agent |
| `pr/` 文件夹 | `claude-code-oauth-token` | AI 评审，只在评审那一步绑定 |

`pr/` 里的凭据只有该文件夹的作业能用。反过来，**全局凭据对所有作业可见**，包括 `pr/`。目前的防线是 PR 作业的 pipeline 只从 `main` 加载，PR 改不了它绑定哪些凭据。AD-5 要求把部署凭据移进部署作业自己的文件夹，这一步还没做。

## Gitea 设计与配置

### 服务

| 项目 | 当前值 |
|------|--------|
| 版本 | 28.5.0（固定在 `ansible/roles/gitea/defaults/main.yml`） |
| 数据库 | SQLite，`/var/lib/gitea/data/gitea.db` |
| 配置文件 | `/etc/gitea/app.ini`，由 `app.ini.j2` 生成，不要手工改 |
| 注册 | 关闭 |
| Webhook 目标 | 只允许本机和内网地址（`loopback, private`） |
| 整机备份 | pve0 每天 03:30，本地保留 3 份 |

整机备份的 PBS 副本由 HA 的 T7910 流程另外制作，间隔 3～7 天。整机恢复会让仓库回到备份时的状态，所以切换后恢复 Gitea 时，必须先和 GitHub 镜像对账，再允许写入。

### 组织、仓库和账号

| 名称 | 类型 | 说明 |
|------|------|------|
| `homelab` | 组织（公开） | 存放 IaC 仓库；Jenkins 匿名拉取代码 |
| `homelab/IaC-staging` | 仓库 | 从 GitHub 导入的演练副本，切换完成后删除 |
| `homelab/IaC` | 仓库 | 切换时建立，成为唯一可写的主仓库 |
| `admin/n8n-rental` | 仓库 | 私有应用，已在使用 |
| `admin` | 用户 | 管理员 |
| `jenkins-ci` | 机器人 | 回写检查结果；对仓库可写、非管理员，不能登录网页 |
| `oink-bot` | 机器人（计划） | 只用于推送文档整理分支 |

开发者用官方命令行工具 `gt` 操作 PR，用 SSH 端口 2222 推送代码。

### 分支保护与镜像（切换时配置）

- `main` 只能通过 PR 更新，禁止强推和删除。
- 两项 Jenkins 检查必须通过，落后于 `main` 的 PR 不能合并。
- 管理员仍可绕过，用于应急；“不强推 `main`”靠约定保证（迁移设计 Q6）。
- Gitea 用 push mirror 把所有分支和标签推到 GitHub，方向只有这一个。
  - 用只对这个仓库生效的 GitHub 访问令牌认证；Gitea 28.5.0 的 push mirror 不支持 SSH 部署密钥。
  - GitHub 分不清镜像和本人的推送，所以“不直接写 GitHub”只能靠约定，由 `mirror-check` 发现分叉。
- **未合并的分支也会公开。** 镜像包含所有分支，密钥一旦推到 Gitea，可能在 gitleaks 报错之前就已同步到公开的 GitHub。
- `mirror-check` 作业每 15 分钟比对两边的 `main`：两边分叉，或 GitHub 落后超过 10 分钟，就失败。
- 关闭仓库的 Gitea Actions。导入的仓库默认开启它，会读取 `.github/workflows/`；这里没有 runner，PR 上会多出一批永远 pending 的检查。

## PR 验证

### 现在：GitHub Actions

规则集 `Protect main` 要求经 PR 合并、分支不落后于 `main`，且 `repo-validation` 和 `review-policy-gate` 都通过。没有任何账号可以绕过。

#### `repo-validation`：确定性检查

`.github/workflows/repo-validation.yml` 先用 `scripts/ci/classify-pr.sh` 判断改了什么，再由 `scripts/ci/validate-repository.sh` 只运行相关检查：

- **Terraform**：格式检查、不连接 backend 的 `init` 和 `validate`，不运行 `plan`；`terraform/oci` 有改动时，还运行使用模拟 provider 的 `terraform test`。
- **Shell 和 Python**：语法检查；有 Python 改动时，再加上 Jenkins agent 相关的回归测试。
- **Ansible**：`ansible-lint` 和语法检查，使用 CI 专用 inventory，不读 Vault，不连接主机。
- **文档**：文档一致性检查和 Hugo 构建。
- **契约测试**：`tests/ci/` 下的测试，以及相关代码变化时的 `tests/gateway-backup/`。GitHub runner 上设了 `REPO_VALIDATION_REQUIRE_ALL=1`，选中的测试如果因为缺少条件而没有运行（`NOT RUN`），就算失败。与改动无关的检查仍会正常跳过。

它只有 `contents: read` 权限，不使用仓库 secret，也不写入外部系统。Draft PR 同样会运行；新提交会取消旧的运行。

#### `review-policy-gate`：AI 评审门禁

`Claude Review` workflow 里，`claude-review` 每次运行只调用一次 SHA-pinned Claude Code Action，并产生顶层字段仅为 `status` 与 `findings` 的有界 structured verdict；`review-verdict` job 用 `jq` 校验该 JSON，再由确定性 renderer 生成当前 HEAD 的评论；最后由 `review-policy-gate` job 根据前面各 job 的结果判定是否放行。评论不是 gate 输入，也不会触发第二次模型调用。GitHub event 是 repository、PR number 与 HEAD SHA 的唯一身份来源，模型不回显这些事实。

workflow 监听 `opened`、`synchronize`、`ready_for_review` 与 `reopened`，所有 job 仅在 PR 非 Draft 时运行：直接创建 Ready PR 时在 `opened` 首次审查；Draft PR 在 `ready_for_review` 首次审查；Ready 后的新 commit 通过 `synchronize` 复审。同一 PR 的新事件会取消旧 run。Fork PR 在模型步骤前明确失败，不获得模型凭据。

模型只能读取 checkout 和执行受限的本地 Git 命令；Claude Action 显式接收当前 job 的只读 `github.token`，不申请 OIDC、GitHub write tool 或可持久化 checkout 凭据。verdict 之后分三个 job：

| Job | 作用 | 权限 |
|-----|------|------|
| `review-verdict` | 先验证上游 job/conclusion，再以仓库自有 `jq` 检查 verdict 的完整 schema、finding 边界、相对路径、唯一 fingerprint 与 status/finding 语义；验证完成后发布带完整 HEAD marker 的评论，并判定 status：`pass`、`human_required`、`needs_fix` 输出 status 后成功 | `contents: read`、`pull-requests: write`（仅供 renderer 写评论） |
| `human-override` | 仅在 status 为 `human_required` 或 `needs_fix` 时运行，绑定 Environment `review-override`；该 Environment 要求人工审批，job 在有人批准前停在等待状态。启动后再查本次 run 的审批记录，确认存在对 `review-override` 的 `approved`，否则失败 | `actions: read` |
| `review-policy-gate` | Ruleset 的必需检查。只看前两个 job 的结果：`pass` 通过；`human_required` 与 `needs_fix` 仅当 `human-override` 成功时通过；其余情况（上游失败、缺 status、override 被拒绝/跳过/取消）一律失败 | 无 |

这几个 job 都不 checkout 或执行 PR head 代码，也不持有 Claude 凭据或 OIDC。仓库、PR 编号与完整 HEAD SHA 从 GitHub event 取得，不从 verdict 读取或验证。上游失败、空输出、GitHub redaction、畸形 JSON、额外字段、非法路径、重复 fingerprint、语义矛盾都 fail closed；`human_required` 与 `needs_fix` 在人工批准前保持阻断。

本仓库不 checkout 或执行外部 governance runtime；Claude Code Action 和 checkout 均固定到完整 commit SHA。本地 `jq` validator、policy 判定与审批确认都保留在 workflow 中，并由 `tests/ci/review-policy-gate-test.sh` 的 contract fixtures 覆盖。Ruleset `Protect main` 把 `review-policy-gate` 与 `repo-validation` 列为严格必需检查，没有 bypass actor。不配置 Fixer 或自动合并，也不改变 Jenkins。Dedicated Fixer App 已延后；阻断 finding 当前由人工或交互式 agent 修复，新 HEAD 会自动重新进入完整流程。

##### 人工放行（`human_required` 与误报的 `needs_fix`）

模型在无法可靠完成审查时给出 `human_required`，例如 PR 只改了加密的 Vault 文件，CI 中没有 Vault 密码，无法核实内容。这类结论不代表有可修的问题，因此允许人工放行。

`needs_fix` 默认应修复后由新 HEAD 重新审查。只有维护者核实**全部** blocking finding 都是误报时才放行，并在 Approve 理由里写明每条 finding 为何是误报；例如 IaC #431 中，审核器把上游 bootstrap 刻意不同的文件版本头判为不一致。没有这条通道时，误报只能靠迁就审核器改代码或反复重跑。

放行方式是 GitHub 网页上的 Environment 部署审批：

1. 审查评论中 Status 为 `human_required` 或 `needs_fix`，并附有 “Human override” 说明；PR 上 `review-policy-gate` 显示为等待中。
2. 维护者打开该 PR 对应的 `Claude Review` workflow run，点击 “Review deployments”，勾选 `review-override`，填写理由后 Approve。点 Reject 则 `review-policy-gate` 失败。
3. `human-override` 确认审批记录后成功，`review-policy-gate` 随之通过。

审批属于这一次 workflow run，run 只针对事件中的 head SHA，因此放行天然绑定当前 HEAD。推送新 commit 时，`concurrency` 取消旧 run（包括等待审批中的 run），新 HEAD 重新审查；若仍为 `human_required` 或 `needs_fix`，需要重新审批。重跑同一 run 的 `human-override` 也会再次进入审批。

Environment `review-override` 的设置（仓库 Settings → Environments，属于仓库设置变更，需单独授权后由维护者在网页上完成）：

- Required reviewers：`blue126`。
- Prevent self-review：关闭。PR 由 `blue126` 账号推送，开启后无人能批准。
- Deployment branches and tags：No restriction（PR 的 ref 不是受保护分支）。
- 不配置 Environment secrets 或 variables。

如果 Environment 被删除，GitHub 会在下次引用时自动重建一个没有审批人的同名 Environment；此时 `human-override` 会立即启动，但查不到审批记录而失败，仍然 fail closed。

已知限制：GitHub 的部署审批也可以用 API 完成（`POST /repos/{owner}/{repo}/actions/runs/{run_id}/pending_deployments`）。agent 目前使用 `blue126` 的 gh 登录（classic `repo` 范围），技术上能代为审批，所以“必须由人在网页上点击”目前靠约定，不靠权限。要把它变成硬约束，需要把 agent 的 gh 登录换成不含 Deployments 与 Administration 写权限的 fine-grained PAT。另外，`pull_request` 事件运行的是 PR head 上的 workflow，修改本 workflow 的 PR 可以改变门禁本身，这类 PR 应由人逐行审阅。

### 切换后：Jenkins

两个 Multibranch 项目放在 `pr/` 文件夹，只发现 PR，不构建普通分支。

| 项目 | 检查内容 | Gitea 上显示的名称 |
|------|----------|--------------------|
| `pr/repo-validation` | gitleaks，加上与 GitHub 相同的 `validate-repository.sh` | `pr/repo-validation/pipeline/pr-main` |
| `pr/claude-review` | Claude 评审，结论不是 `pass` 就失败 | `pr/claude-review/pipeline/pr-main` |

#### 关键设计

1. **Pipeline 只从 `main` 读取。** 由 Remote Jenkinsfile Provider 插件实现，PR 不能修改 Jenkinsfile、运行节点、凭据绑定和 gitleaks 配置，这些改动合并后才生效。但 `scripts/ci/`、`tests/ci/` 和 `requirements.txt` 用的是 PR 自己的版本，所以绿灯只说明质量检查通过，不是安全保证；PR 改了这些文件时，要人工细看。
2. **PR 代码只在 `iac-validate` 上运行**，那里没有部署凭据，也到不了 PVE 等部署目标。
3. **检查结果由 controller 回写。** Gitea token 不发给 agent。
4. **gitleaks、Go、Hugo 和 Claude Code 按 BOM 下载并核对 SHA-256**，每次构建放进临时目录，用完删除。Python 依赖按 PR 的 `requirements.txt` 安装，不核对哈希。
5. **检查的是 PR 分支本身**，不是与 `main` 合并后的结果。分支太旧时，可能因工具版本不同而失败，应先更新分支。

#### `pr/repo-validation` 的步骤

```mermaid
flowchart LR
    S["Source<br/>拉取 main 和 PR"] --> G["gitleaks<br/>新提交 + 全仓库"]
    G --> T["Toolchain<br/>Go、Hugo、Python 依赖"]
    T --> C["Contract tests"]
    C --> V["Validate repository"]
    V --> H["Head check<br/>PR 没有新提交"]
    H --> X["清理并回写结果"]
```

- 单次构建限时 60 分钟，保留 20 次记录；同一 PR 的新构建会取消旧构建。
- gitleaks 在运行任何 PR 代码之前执行，配置也取自 `main`。误报在 `.gitleaks.toml` 里豁免：规则、文件和值必须同时匹配，并写明原因。
- 需要 root 的测试（网络命名空间、`sudo nft -c`）在 Jenkins 上跳过，改到相关文件时由本人在别处补跑（迁移设计 Q1）。

#### `pr/claude-review` 的步骤

PR 代码只作为数据读取，不执行。Claude 只能读文件和运行只读的 Git 命令；结论由 `scripts/ci/review-verdict.sh` 校验格式并判定；`review-summary.md` 和 `verdict.json` 作为构建产物归档，构建描述只显示结论和提交 SHA。它与 GitHub 版有两点不同：PR 页面上没有评论；没有 `review-override` 人工放行，遇到误报只能重新评审，或由管理员在 Gitea 上绕过。标题以 `WIP:` 开头的草稿 PR 不调用 Claude，检查直接失败，去掉前缀后再重新评审；GitHub 版则是跳过草稿。

#### 怎么看结果

1. 在 Gitea 的 PR 页面底部看检查是否通过，点“详情”进入对应的 Jenkins 构建。
2. 在 Jenkins 构建页点 **Stages**，看是哪一步失败。
3. 点 **Console Output** 看完整日志。

目前没有配置 PR webhook，新 PR 或新提交需要在项目页点 **Scan Multibranch Pipeline Now** 才会被发现。

## 部署流水线

`IaC-Homelab-Pipeline` 运行 `main` 上的 `Jenkinsfile`。PR 检查通过不代表批准部署，每次改动线上系统前都要在 Jenkins 上人工批准。

```mermaid
flowchart LR
    Start(["main 有新提交"]) --> Check["Check Changes"]
    Check --> Build{"有 IaC 改动？"}
    Build -- "否" --> End(["结束"])
    Build -- "是" --> Setup["Setup"]
    Setup --> Validate["Validate"]
    Validate --> Need{"需要部署？"}
    Need -- "否" --> Clean
    subgraph Lock["持有锁 iac-global"]
        Plan["Terraform Plan"] --> A1{"有变更：<br/>批准 Apply？"}
        A1 -- "批准 / 无变更" --> Apply["Terraform Apply<br/>（有变更时）"]
        Apply --> Refresh["Refresh Inventory"]
        Refresh --> A2{"批准 Deploy？"}
        A2 -- "批准" --> Deploy["Ansible Deploy"]
    end
    Need -- "是" --> Plan
    Deploy --> Clean["清理敏感文件"]
    Clean --> End
```

只改 Ansible 时跳过 Terraform 的几步；没有匹配到 playbook 时跳过 Ansible 部署。拒绝批准或超时，构建就会中止。

### 触发

1. GitHub 在 `main` 有推送时，向 `https://jenkins.willfan.me/github-webhook/` 发送事件。
2. Cloudflare Tunnel 只转发路径中含有 `/github-webhook/` 的请求，其他返回 404。这里是正则匹配，还没有按 AD-13 写成精确的 `^/github-webhook/$`，所以 `/x/github-webhook/y` 也会到达 Jenkins，由 Jenkins 自己的登录验证拒绝（实测 403）。
3. Jenkins 用 `github-webhook-secret` 校验 HMAC-SHA256 签名，未签名或签名错误的请求返回 400（AD-13）。
4. 作业从 GitHub 拉取 `main` 并开始构建。

轮换 secret 时，要同时更新 Vault 的 `vault_jenkins_github_webhook_secret`、GitHub webhook 和 Jenkins 凭据。

切换后，改用 Gitea 内网 webhook 加令牌触发：触发器只接受 `refs/heads/main`，再核对推送的 SHA。漏掉的推送要在 Gitea 里重新投递；Cloudflare Tunnel 上的入口随之停用（迁移设计 D3）。

### 阶段详解

#### 1. Check Changes：判断要做什么

**比较范围**：从上一次成功构建的提交到当前提交，逐个提交累计（`scripts/jenkins/changed-files.sh`），不是只看最后一个提交。因此：

- 一次推送多个提交，全部会被分析。
- 审批被拒绝、超时或部署失败的改动，会在下一次构建里重新出现，直到部署成功。已经从 Mac 部署过的也会再次出现；仍要核对这次的 plan 和 playbook 再批准，因为同一批里可能有别的改动。
- 某个改动确实无法从 Jenkins 部署（例如目标机器关机）而挡住后续部署时，手动触发构建并把参数 `CHANGE_BASE` 设为要跳过的最后一个提交的完整 SHA。这次构建成功后，后续构建从它算起。注意，这会跳过该提交及之前的**所有**待部署改动，不只是那一台机器的。
- 找不到可用的上次成功提交时（例如首次构建），会把仓库里的全部文件都当作改动，部署列表会很长。

`deploy-jenkins.yml`、`deploy-jenkins-agent.yml`、`deploy-cloudflared.yml`、`deploy-tfstate-pg.yml` 只能从 Mac 运行，匹配到时只提示，不进入审批。

从 Terraform Plan 到 Ansible Deploy 的阶段在同一把锁 `iac-global` 内执行，与 n8n-rental 等部署作业互斥（AD-4）；没有内容要部署的构建不等锁。每次审批限时 30 分钟。

本阶段执行三层分析：

**第一层：是否需要构建？**

| 路径 | 触发构建 | 原因 |
|------|----------|------|
| `terraform/**` | ✓ | 基础设施变更 |
| `ansible/**` | ✓ | 配置管理变更 |
| `scripts/**` | ✓ | 辅助脚本变更 |
| `Jenkinsfile` | ✓ | Pipeline 本身变更 |
| `docs/**` | ✗ | 文档变更，无需部署 |
| `.github/**` | ✗ | 仓库配置，无需部署 |

**第二层：需要哪些验证？**

| 变更类型 | TF Validate | Ansible 语法检查 | TF Plan/Apply | Ansible Deploy |
|----------|:-----------:|:------------:|:-------------:|:--------------:|
| `terraform/proxmox/**`、`terraform/modules/**` | ✓ | ✗ | ✓ | 仅匹配到 playbook 时 |
| 其他 `terraform/**`（如 `oci`） | ✗ | ✗ | ✗ | ✗ |
| `ansible/**` | ✗ | ✓ | ✗ | 仅匹配到 playbook 时 |
| `scripts/` / `Jenkinsfile` | ✗ | ✗ | ✗ | ✗ |

已停用的 `terraform/esxi/**` 和 `terraform/modules/esxi-vm/**` 在分析前就被过滤，不会触发构建。

**第三层：自动匹配 Playbook（约定优于配置）**

基于命名约定自动推导，**新增服务无需修改 Jenkinsfile**：

| 变更文件 | 推导规则 | 示例 |
|----------|----------|------|
| `terraform/proxmox/<service>.tf` | → 查找 `deploy-<service>.yml` | `netbox.tf` → `deploy-netbox.yml` |
| `ansible/roles/<role>/**` | → 查找 `deploy-<role>.yml` | `roles/caddy/` → `deploy-caddy.yml` |
| `ansible/playbooks/deploy-*.yml` | → 直接加入部署列表 | `deploy-n8n.yml` → `deploy-n8n.yml` |
| `ansible/inventory/host_vars/<host>*` | → 查找 `deploy-<host>.yml` | `host_vars/pbs.yml` → `deploy-pbs.yml` |

**Terraform 基础设施文件**（只是不匹配 playbook；plan 有差异时，批准后照样 Apply）：
- `versions.tf`, `provider.tf`, `variables.tf`, `main.tf`, `provisioning.tf`, `pve-cluster.tf`

**广泛影响路径**（不自动匹配 playbook）：
- `ansible/roles/common/`、`ansible/roles/docker/` — 被多个服务共用
- `ansible/inventory/group_vars/` — 影响范围不确定
- `terraform/modules/` — 影响所有使用该 module 的服务。它仍会对整个 `terraform/proxmox` 做 plan，批准后 Apply，所以要看完整份 plan

**未匹配文件**：在构建日志中输出 WARNING，写入构建描述（`⚠ N unmatched`），不阻断流程，由人工判断是否需要手动部署。

构建历史描述示例：
```
#15  TF | deploy-netbox.yml | ⚠ 1 unmatched
#14  TF
#13  deploy-caddy.yml
#12  validate only
#11  Skipped: docs/non-IaC changes only
```

#### 2. Setup：准备环境

- 从 Jenkins 凭据取出 Vault 密码，写入权限为 600 的临时文件。
- 需要 Terraform 或部署时，初始化 `terraform/proxmox`。
- 运行 `scripts/get-secrets.sh`，从 Vault 生成 `secrets.auto.tfvars`。
- 缺少 Ansible collections 时安装。

这一步在加锁之前执行。Vault 密码文件和 tfvars 会一直留在 controller 的工作区里，包括等待批准的时间，直到构建结束才删除。`Jenkinsfile-peer` 改为只在需要的阶段绑定凭据。

#### 3. Validate：检查语法

Terraform 检查和 Ansible 语法检查并行运行，只检查有改动的部分。注意两点：

- `terraform fmt` 发现格式问题只告警，不会让构建失败。
- 名为 `Ansible Lint` 的阶段只运行 `--syntax-check`；真正的 `ansible-lint` 只在 PR 检查里运行。

#### 4. Terraform Plan 与 Apply

- plan 没有变更时，跳过批准和 Apply。
- 有变更时，保存 plan 并记录构建号和 SHA-256。批准后只执行这一份 plan；文件不一致，或构建是重放、从中间阶段重启的，都会拒绝执行。
- Apply 成功后，按 state 序号在 state 旁边留一份备份。

#### 5. Refresh Inventory

`scripts/refresh-terraform-state.sh` 把 Proxmox 的 state 复制到工作区，供 Ansible 动态 inventory 使用。

#### 6. Ansible Deploy

批准页面会列出将要运行的 playbook，批准后逐个运行。

#### 7. 清理

无论成败，都会删除 plan、Vault 密码文件和生成的 tfvars。

### 锁与超时

- 所有会改动线上系统的作业共用一把锁 `iac-global`，同一时间只有一个在部署。PR 检查不改线上系统，不拿这把锁。
- 每次批准限时 30 分钟，整个构建上限 180 分钟，保留 10 次构建记录。架构要求保留 200 次，尚未落实。
- 现在任何登录用户都能批准；`Jenkinsfile-peer` 限定为 `iac-approvers`。
- `Jenkinsfile-peer` 还会写运行标记，异常中断后标记仍在，要先查清残留再继续。
- controller 重启会结束构建，等待中的批准随之作废。

### 只能从 Mac 运行的部署

Jenkins 不能重启自己，也不改网关。下面几个 playbook 只会在构建里提示，不进入批准：`deploy-jenkins.yml`、`deploy-jenkins-agent.yml`、`deploy-cloudflared.yml`、`deploy-tfstate-pg.yml`。

**这只拦 playbook，不拦 Terraform。** 如果改了 `jenkins.tf` 或 `jenkins-agent.tf`，Jenkins 仍会生成涉及 CT107 或 CT110 的 plan 并请求批准。AD-1 要求自动拒绝这种 plan，但还没有实现。在 plan 里看到这两台机器有变更时，不要批准。

## Terraform state 与 inventory

HCP Terraform 已于 2026-12-09 停用，所有目录都不再用它保存 state。下表是登记了唯一写入方的两个目录；`terraform/netbox-integration` 另有自己的本地 state。

| 目录 | State 位置 | 唯一的写入方 |
|------|------------|--------------|
| `terraform/proxmox` | CT107 本地 `/var/lib/jenkins/terraform-state/iac-proxmox-lab/` | Jenkins |
| `terraform/oci` | 网关上的 PostgreSQL（`tfstate.willfan.me`，库 `tfstate_oci`） | Mac，通过 `scripts/tf-oci.sh` |

写入方登记在 `ci/tfstate-writers.yml`。Jenkins 不部署 `terraform/oci`。

Proxmox 主机的 inventory 由 `cloud.terraform` 插件从复制来的 state 生成；OCI 主机使用静态 inventory。

## 故障处理

| 现象 | 原因与处理 |
|------|------------|
| PR 在 Jenkins 上没有构建 | 还没有 webhook，手动扫描一次 |
| Gitea 上的检查一直 pending | 名称以 `pr/` 开头的，先看 Jenkins 是否在排队；构建已结束却仍是 pending，说明结果没有写回，查看构建日志；其他名称来自 Gitea Actions，没有 runner，不会有结果 |
| gitleaks 报 `leaks found` | 先确认是不是真密钥。是真的就立即作废并更换，即使分支还没合并；确认是误报，再往 `.gitleaks.toml` 加豁免 |
| PR 检查提示工具版本不符 | 分支太旧，先更新到最新 `main` |
| 清理证明失败 | 先检查 CT110 上 `iac-validate` 的残留，再继续构建 |
| 推送 `main` 后没有触发部署 | 查看 GitHub webhook 的投递记录和 CT107 的 `cloudflared` 服务 |
| 批准超时或部署失败 | 改动会在下一次构建里重新出现 |
| Apply 拒绝执行 plan | 重新开始一次构建，不要重放或从中间重启 |

**回滚**：用 PR 撤销对应提交，再走一遍部署流程，Terraform 会按旧代码重新计算差异。Ansible 重跑旧配置能恢复大部分设置，但数据库升级这类改动要用备份恢复。

主仓库切换的回滚不适用这个办法：镜像、webhook、分支保护和 Jenkins 作业都不在 Git 里。步骤见[迁移设计](../planning/2026-12-18-iac-gitea-primary-migration.md) §7，Gitea 丢失后的恢复见 §6。

### Jenkins CPS 已知问题

Jenkins Pipeline 使用 CPS (Continuation Passing Style) 执行引擎，在某些步骤（如 `fileExists()`、`input`）处会"冻结"当前状态以支持暂停/恢复。这会导致一些 Groovy 对象行为异常。

#### 1. Regex Matcher 不可序列化

**问题**: `=~` 操作符返回的 `java.util.regex.Matcher` 对象无法被 CPS 序列化，导致 `NotSerializableException`。

**症状**:
```
java.io.NotSerializableException: java.util.regex.Matcher
```

**解决方案**: 立即提取匹配结果，然后将 Matcher 置为 null：
```groovy
def matcher = (file =~ /pattern/)
def result = matcher ? matcher[0][1] : null
matcher = null  // 在任何 CPS 步骤之前丢弃
if (result) {
    fileExists(...)  // CPS checkpoint
}
```

#### 2. Set 集合去重失效

**问题**: `[] as Set` 创建的集合在 CPS 序列化/反序列化后可能丢失 Set 语义，退化为普通 List，导致重复元素。

**解决方案**: 在使用前显式调用 `unique()`：
```groovy
def items = [] as Set
// ... 循环中多次 add ...
env.RESULT = items.toList().unique().join(',')
```

## 迁移进度与已知限制

截至 2026-12-23：

| 步骤 | 状态 |
|------|------|
| Gitea 搬到独立的 CT119 | 完成 |
| CT110 增加 `iac-validate`，JCasC 接管 controller | 完成 |
| 临时仓库导入并核对 | 完成 |
| `pr/repo-validation` 在临时仓库试跑 | 进行中，还没有一次完整通过 |
| `pr/claude-review` 试跑、违规 PR 测试 | 未开始 |
| 切换主仓库、webhook 和镜像 | 未开始 |
| 部署移交给 CT110 | 未开始，在主仓库切换之后 |

切换前还要完成：重放已合并的 PR，确认结论与 GitHub 一致；故意违规的 PR 让两项检查都失败；确认回写结果的提交就是实际检查的提交；记录 CT110 的资源用量；为 `oink/*` 作业单独配置凭据，它们用不到 `pr/` 文件夹里的凭据。

`Jenkinsfile-peer` 还不能直接替代现在的 `Jenkinsfile`。启用前要解决：

- 它只部署 `terraform/proxmox` 和 `deploy-n8n.yml`，没有按改动选择 playbook 的功能。
- `terraform/proxmox` 的 state 要先从 CT107 本地迁到共享的 PostgreSQL backend，否则它会拒绝运行。
- `iac-deploy` 的出站规则要放行 Gitea `3000`（拉取代码）、PostgreSQL（读写 state；数据库一侧也要允许 CT110 连接），以及每台部署目标的 SSH；目前只放行了 CT106。
- `scripts/refresh-terraform-state.sh` 只会从 CT107 读取 Proxmox 的 state，要改成从 PostgreSQL 读取。否则 Apply 成功后，会在刷新 inventory 时失败。
- `terraform/proxmox` 的主机保护检查和 `ci/tfstate-writers.yml` 的写入方登记要同时更新。
- 它只接受 Gitea webhook 触发，不能手动点 Build Now；批准限时 60 分钟，且只有 `iac-approvers` 能批准。

已知限制：

- 部署作业仍在 controller 上运行，等待批准时会占用 executor。
- 部署凭据仍是全局凭据，还没有按文件夹隔离。
- Jenkins 作业由手工创建，重建 controller 时要靠备份恢复。
- 只有生产环境，没有部署用的 staging；`IaC-staging` 只用来演练 PR 检查。
- 构建失败没有主动通知。`mirror-check` 启用并设置 `MIRROR_CHECK_MAIL_TO` 后会发邮件，其他作业都没有。架构要求审批前和失败时发邮件，尚未落实。

## 相关文件

```
Jenkinsfile                              # 现行部署流水线
Jenkinsfile-peer                         # 迁到 iac-deploy 的部署流水线（未启用）
ci/jenkins/                              # PR 检查、文档整理和镜像检查的流水线
ci/toolchain-bom.yml                     # 版本与校验值
ci/agent-jobs.yml                        # 作业、节点和凭据登记
ci/tfstate-writers.yml                   # Terraform state 写入方
.gitleaks.toml                           # 密钥扫描配置与豁免
.github/workflows/                       # 现行 PR 检查与 Pages 发布
scripts/ci/                              # GitHub 和 Jenkins 共用的检查脚本
scripts/jenkins/changed-files.sh         # 计算待部署的改动
ansible/roles/jenkins/                   # controller 配置
ansible/roles/jenkins-agent/             # CT110 身份、出站规则和 agent 服务
ansible/roles/gitea/                     # Gitea 配置
terraform/proxmox/{jenkins,jenkins-agent,gitea}.tf
tests/ci/                                # 契约测试
```
