# Jenkins 架构入门：CT107 controller 与 CT110 peer agent

完成时间：2026-12-17。相关 PR：#354（去掉只读 plan 路径）、#358（CT110 改为标准 agent 流程）、#359（CT110 出站规则与更新门禁）。

## 概要

这篇笔记讲本仓库的 Jenkins 怎么工作：controller 和 agent 各自做什么、一次变更从合并到部署走过哪些步骤，以及为什么要把执行从 CT107 搬到 CT110。内容以仓库代码（`Jenkinsfile`、`Jenkinsfile-peer`、`ansible/roles/jenkins-agent`）和架构文档 `docs/architecture/ci-only-execution-architecture.md` 为准，线上细节以实际为准。

截至 2026-12-17：线上所有变更仍由 CT107 自己执行。CT110 的代码已经合并，但还没有部署，peer job 保持禁用。

## 关键概念

- **controller**：Jenkins 的“大脑”。负责网页界面、job 配置、凭据、构建记录和调度。我们的 controller 是 CT107（192.168.1.107:8080）。
- **agent（node）**：真正执行命令的机器。controller 把构建派给它。目标是 CT110（192.168.1.110）。
- **executor**：一个节点同时能跑几个构建。CT107 现在有 2 个；目标是减到 0，不再在 controller 上执行变更。
- **label**：节点的标签。流水线用 `agent { label 'iac-deploy' }` 选在哪里跑。
- **job**：一个任务的配置，包括从哪拉代码、怎么触发、跑哪个 Jenkinsfile。清单在 `ci/agent-jobs.yml`。
- **Jenkinsfile / pipeline**：写在仓库里的流水线脚本，由 stage（阶段）和 step（步骤）组成。
- **Groovy**：运行在 Java 平台上的脚本语言。Jenkinsfile 就是用它写的，由 controller 解释执行。
- **agent.jar**：Jenkins 官方的 Java 程序，在 agent 机器上运行。它主动连上 controller，然后在本机执行 controller 派来的命令。
- **workspace**：构建在节点上的工作目录，代码检出在这里。
- **credentials**：Jenkins 里加密保存的密钥。用 `withCredentials` 在某一步临时取出，步骤结束就删掉。
- **input**：流水线暂停，等有权限的人点“同意”才继续。我们在 apply 前和 ansible 前各审批一次。
- **plugin**：Jenkins 几乎所有功能都来自插件。流水线用到的插件版本钉在 `ci/toolchain-bom.yml` 里。
- **Lockable Resources**：提供全局锁的插件。`lock('iac-global') { ... }` 保证同一时刻只有一个变更任务在执行。

## 一、整体拓扑

```mermaid
flowchart LR
    Dev[你：合并 PR] --> GH[GitHub main]
    GH -- push webhook --> CF[Cloudflare Tunnel]
    CF --> C107

    subgraph C107[CT107 controller 192.168.1.107]
        UI[网页 / 审批]
        Cred[(凭据)]
        Jobs[job 配置与构建记录]
        State[(terraform/proxmox state<br/>当前位置)]
    end

    subgraph C110[CT110 peer agent 192.168.1.110]
        D[jenkins-agent@iac-deploy<br/>基础设施变更]
        A[jenkins-agent@iac-apps<br/>应用发布]
    end

    D -- WebSocket :8080 主动连接 --> C107
    A -- WebSocket :8080 主动连接 --> C107
    D -- Proxmox API / SSH --> PVE[pve0 / pve2 / VM]
    A -- Gitea :3000 / :2222 --> C107
    A -- SSH :22 --> APP[VM106 n8n]
```

要点：

- agent 主动连 controller，controller 不需要能 SSH 进 CT110。
- CT110 上两个身份各跑一个 agent 服务，互相看不到对方的文件。
- state 目前在 CT107 上；等共享 backend（pg）就绪后再迁走，只迁一次。

## 二、现在一次变更怎么跑（CT107 上的 `Jenkinsfile`）

```mermaid
flowchart TD
    A[合并到 main] --> B[Check Changes<br/>看改了哪些文件]
    B -->|只改文档| Z[跳过]
    B --> C[Setup<br/>Vault 密码 → tfvars, terraform init]
    C --> D[Validate<br/>terraform validate, ansible 语法检查]
    D --> E[Terraform Plan]
    E --> F{审批 1<br/>Apply?}
    F -->|同意| G[Terraform Apply<br/>state 写在 CT107 本地]
    G --> H[Refresh Inventory<br/>state → Ansible 主机清单]
    H --> I{审批 2<br/>Deploy?}
    I -->|同意| J[ansible-playbook]
    F -->|拒绝| X[结束]
    I -->|拒绝| X
```

`terraform/proxmox` 只能在 Jenkins 上跑，原因就在第 G 步：state 文件就在 CT107 上，换一台机器去 plan，看到的就是空 state。

## 三、controller 和 agent 怎么分工

Groovy 脚本在 controller 上解释，只有 `sh` 这类步骤真正跑在 agent 上：

```mermaid
sequenceDiagram
    participant C as CT107 controller<br/>(解释 Groovy)
    participant J as CT110 agent.jar<br/>(iac-deploy 用户)
    participant S as shell 进程
    Note over J,C: agent.jar 启动后主动连上 controller，保持连接
    C->>C: 读 Jenkinsfile-peer，执行到 sh 'terraform plan'
    C->>J: 在 workspace 里执行这条命令
    J->>S: 以 iac-deploy 身份启动 sh
    S-->>J: 输出、退出码
    J-->>C: 回传日志和结果
    C->>C: 决定下一步（继续 / 暂停等审批 / 报错）
```

所以“流水线在 CT110 上跑”，准确地说是：流程由 CT107 控制，命令在 CT110 上执行。审批记录、凭据和构建日志都保存在 CT107 上。

## 四、目标：CT110 上的标准 agent 流程（`Jenkinsfile-peer`）

```mermaid
flowchart TD
    L[拿到全局锁 lock iac-global] --> M{两个身份都没有<br/>进行中标记?}
    M -->|有| R1[拒绝，不取任何凭据]
    M -->|没有| W[写本身份的标记]
    W --> S[git fetch main，取不可变 SHA]
    S --> DR{正在运行的流水线<br/>= 该 SHA 上的文件?}
    DR -->|否| R2[停止]
    DR -->|是| BK{proxmox 还是 local backend?}
    BK -->|是| R3[在 init 前失败关闭<br/>（现状）]
    BK -->|否，已切 pg| P[plan] --> A1{审批 1} --> AP[apply] --> INV[刷新 inventory] --> A2{审批 2} --> AN[ansible + verify]
    R2 --> CL
    R3 --> CL
    AN --> CL[finally: 清理证明<br/>tfplan/tfvars/凭据文件已删<br/>TMPDIR 清空<br/>没有残留进程]
    CL -->|证明通过| U[删除标记，释放锁]
    CL -->|证明不了| Q[标记留着，构建失败<br/>等人检查]
```

几个机制的作用：

| 机制 | 防的是什么 |
|---|---|
| `lock('iac-global')` | 两个任务同时改同一批机器。local state 没法跨机器加锁，靠这把锁串行 |
| 进行中标记 | 构建中途崩溃后，下一个构建在不干净的环境里接着跑 |
| 漂移检查 | 排队的旧构建执行了已经过时的流水线 |
| `withCredentials` 按步骤绑定 | 密钥在审批暂停期间一直留在磁盘上 |
| 两次审批 | Terraform 和 Ansible 的影响范围各自确认 |
| local backend 失败关闭 | 在 CT110 上对着空 state 做 plan，误以为要新建全部资源 |

## 五、CT110 的出站规则（nftables）

```mermaid
flowchart LR
    subgraph deploy[iac-deploy 能连]
        d1[CT107 :8080]
        d2[pve0 API 192.168.1.50:8006]
        d3[pve2 API 192.168.1.52:8006]
        d4[VM106 :22]
    end
    subgraph apps[iac-apps 能连]
        a1[CT107 :8080]
        a2[CT107 Gitea :3000 / :2222]
        a3[VM106 :22]
    end
    pub[公网 :443<br/>两个身份都放行]
    dns[DNS 192.168.1.1:53<br/>两个身份都放行]
    deny[其他内网<br/>10/8, 172.16/12, 192.168/16,<br/>fc00::/7, fe80::/10 ...<br/>一律拒绝]
```

规则检查的顺序：

1. 本机回环放行；
2. 已建立的连接放行；
3. 本身份声明的目标放行；
4. DNS 到声明的解析器放行；
5. 其他私有网段拒绝；
6. 公网 443 放行；
7. 其余全部拒绝。

规则只匹配这两个身份的进程（按数字 UID），对 root 和系统流量不起作用。agent 服务启动前会检查规则表已加载，没加载就不启动。

## 六、CT110 上跑哪些任务

`ci/agent-jobs.yml` 登记了要迁到 CT110 的任务，目前全部是 `enabled: false`：

| 任务 | 身份 | 做什么 |
|---|---|---|
| IaC-Homelab-Pipeline | iac-deploy | 本仓库的 Terraform（proxmox）+ Ansible 部署 |
| Webhook-Router | 未分配 | 按 webhook 类型转发给下游任务 |
| n8n-rental | iac-apps | 发布租房工作流：私有仓库代码 → VM106 的 n8n，并用 clasp 推 Google Apps Script |
| n8n-rental-clasp-validation | iac-apps | 只校验 clasp 部分，不带密钥 |

```mermaid
flowchart LR
    subgraph deploy[iac-deploy：基础设施]
        J1[IaC-Homelab-Pipeline]
    end
    subgraph apps[iac-apps：应用代码]
        J2[n8n-rental]
        J3[n8n-rental-clasp-validation]
    end
    J1 -- Terraform --> PVE[pve0 / pve2]
    J1 -- ansible-playbook --> SVC[各服务主机]
    J2 -- SSH :22 --> N8N[VM106 n8n]
    J2 -- clasp :443 --> GAS[Google Apps Script]
```

区分两个身份的标准不是“是不是应用”，而是“代码从哪来”：

- **iac-deploy**：代码来自本仓库。Immich、NetBox、Anki、Gitea、Homepage 等服务都由 `ansible/playbooks/deploy-*.yml` 装好并配置，走的是这一条线。本仓库改了哪个 playbook，pipeline 就跑哪个。
- **iac-apps**：业务代码来自本仓库之外的私有仓库（本仓库只收基础设施）。目前只有 n8n 租房工作流这一个。
- **两条都不走**：RemoteCC 的网站和 HAPI 代码用 `wsctl` 在 remotecc-ops 上发布，不经过 Jenkins。

## 七、谁来更新 Jenkins 自己

更新 controller 或 agent 本身（例如 `deploy-jenkins-agent.yml`）属于 **control-plane** 操作，由操作者在 Mac 上执行，Jenkins 不跑它们。原因是：让 Jenkins 自己重启自己，正在跑的构建和审批状态会丢。

```mermaid
flowchart LR
    Op[你在 Mac 上] --> Q1[controller quiet-down<br/>不再接新构建]
    Q1 --> Q2[确认有已验证的备份]
    Q2 --> PB[ansible-playbook deploy-jenkins-agent.yml<br/>-e jenkins_agent_maintenance_confirmed=true]
    PB --> G{门禁：有进行中标记<br/>或构建进程?}
    G -->|有| Stop[拒绝，在改动主机之前]
    G -->|没有| Do[更新 CT110，重启 agent]
    Do --> V[Verify：账户、目录、规则、连通性实测]
```

## 八、进度

| 项目 | 状态 |
|---|---|
| CT107 上跑全部流程 | 线上现状 |
| CT110 删 runner、改标准流程（#358） | 已合并，job 禁用 |
| 出站规则、标记目录、更新门禁、插件钉（#359） | 已合并 |
| CT107 安装 Lockable Resources | 未装，启用 peer job 前要装 |
| 共享 state backend（pg） | 已选型，未搭建 |
| 部署 CT110、真实凭据、controller executor 归零 | 待单独授权 |

## 问答小结

**Q：agent.jar 是什么？**
A：Jenkins 官方的 Java 程序。在 agent 机器上运行后主动连上 controller，执行 controller 派来的命令，再把结果传回去。

**Q：Groovy 是什么？和 shell 有什么区别？**
A：Groovy 是 Jenkinsfile 用的脚本语言，在 controller 上解释，负责流程控制：先做什么、要不要等审批、出错怎么办。shell 是 `sh '...'` 里的命令，在 agent 上真正执行。

**Q：为什么不让 CT107 自己继续跑？**
A：CT107 上有全部凭据和构建记录。变更也在它上面执行的话，执行环境一旦出问题，就能碰到 controller 本身。搬到 CT110 之后，controller 只负责调度和审批。

**Q：local state 为什么要配全局锁？**
A：local state 只在一台机器上有文件锁，跨机器就失效了。`lock('iac-global')` 在 Jenkins 层面保证同一时刻只有一个变更任务在跑。

**Q：插件升级后要改什么？**
A：在同一个改动里更新 `ci/toolchain-bom.yml` 里的版本钉。BOM 记录的是“应该是哪个版本”，和实际不一致时，CI 或部署会报出来。

**Q：为什么更新 agent 要先 quiet-down？**
A：重启 agent 会中断正在跑的构建。先让 controller 不再接新构建，等现有构建跑完、确认有备份，再动 agent。

**Q：iac-apps 只有一个应用吗？**
A：经 Jenkins 发布的外部应用代码目前只有 n8n 租房工作流。Immich、NetBox 这类服务是由本仓库 playbook 部署的，属于 iac-deploy；RemoteCC 走 `wsctl`。以后再有私有仓库的应用要走 CI，就在 `ci/agent-jobs.yml` 里加一条 iac-apps 任务。
