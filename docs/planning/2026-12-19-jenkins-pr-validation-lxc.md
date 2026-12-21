# PR 验证 LXC（`jenkins-pr-agent`）设计

**状态**：设计草案，待用户批准。本文只是设计，合并本文不授权任何现场改动。pve0、数据中心防火墙、Jenkins controller、Gitea 的每一步写入，都按 `AGENTS.md` 单独授权。
**日期**：2026-12-19
**上位文档**：[`2026-12-18-iac-gitea-primary-migration.md`](2026-12-18-iac-gitea-primary-migration.md) §7 P0 第 3 步。本文沿用其中已定的 D1、D2、D9 和 Q1、Q2、Q3、Q12，不重新讨论。
**相关设计**：[`2026-12-19-gitea-off-ct107.md`](2026-12-19-gitea-off-ct107.md)（P0-0，#379），Gitea 搬进 LXC 119。本文中 Gitea 的地址一律是变量 `gitea_address`，默认值 `192.168.1.119`（搬迁后的新 Gitea）；验证 LXC 若早于搬迁建成，临时覆盖为 `192.168.1.107`。

## 1. 范围和已定前提

| 项 | 取值 | 出处 |
| --- | --- | --- |
| 宿主 | pve0 | Q2 |
| 规格 | 2 vCPU、2 GiB 内存、16 GB 磁盘（`vmdata`），与 CT107、CT110 相同 | Q2 |
| 身份 | 三个非 root 身份，各一个 executor：`iac-validate`、`iac-review`、`iac-docbot` | D1、D9 |
| `iac-validate` | 运行 PR 代码（repo-validation、gitleaks、Hugo 构建、`mirror-check`），不持有任何凭据 | D1、D5 |
| `iac-review` | 持有 Claude Code OAuth token，从不运行 PR 代码，PR diff 只当数据读 | D1、Q3 |
| `iac-docbot` | 持有 Gitea 机器人账号 `oink-bot` 的写 token，碰不到 `main`；不运行 PR 代码，不调用 Claude | D9、Q12 |
| 需要 root 的测试 | 在 LXC 内用 rootless Podman 起一次性容器（LXC 开 nesting）；IaC 的“不得装 Docker”只约束 CT110 | Q1、G1 |
| Gitea status token | 只在 controller 上，不发到任何 agent | D1 |
| pipeline 来源 | 来自 `main`（Remote Jenkinsfile Provider），不来自 PR head | D2 |
| 生命周期 | AD-1 `control-plane`，与 CT107、CT110 相同 | D1 |

不在本文范围：Jenkinsfile 的内容（PR-A 实现）、Gitea 搬迁、Gitea 分支保护和机器人账号的创建。

## 2. 现场核对（2026-12-19，只读）

| 事实 | 来源 |
| --- | --- |
| pve0 上已用的 VMID：100–107、109–118、9000；空闲：108、119 及以上。`192.168.1.108`、`.119`、`.120`、`.121` ping 不通 | `pvesh get /cluster/resources --type vm`、ping |
| 复核 VMID 121（同日，Gitea 搬迁设计占用 119 之后）：`/cluster/resources` 没有 121；PBS（`192.168.1.249` 数据存储 `backup`，全部命名空间）没有 `ct/121`、`vm/121` 组；pve0 `user.cfg` 没有 `/vms/121` 授权，PBS ACL 没有含 121 的路径；`/etc/pve/jobs.cfg` 没有 121；`192.168.1.121` ping 不通，pve0 邻居表为 `INCOMPLETE`（pve0 没装 `arping`）。PBS 上有旧组 `ct/120`。仓库里唯一提到 VM121 的是已作废的 RouterOS 网关迁移规划（N100 上的业务 VM，未执行） | `pvesh`、`pvesm list pbs`、`proxmox-backup-manager acl list`、`ip neigh`、`git grep` |
| pve0 `MemAvailable` 约 12.0 GiB（12262 MiB），无 swap | `free -m` |
| 数据中心防火墙关闭：`pve-firewall status` 为 `disabled/running`；没有 `cluster.fw`，pve0、pve1 都没有 `host.fw` | pve0 `/etc/pve/firewall`、`/etc/pve/nodes/*/host.fw` |
| CT107、CT110 的 `net0` 已带 `firewall=1`（`proxmox-lxc` 模块写死 `firewall = true`），但因为数据中心防火墙关闭，实际不过滤 | `/etc/pve/lxc/{107,110}.conf`、`terraform/modules/proxmox-lxc/main.tf` |
| PVE 9.3.1，内核 7.0.14；`kernel.unprivileged_userns_clone = 1` | `pveversion`、`sysctl` |
| 可用模板：`debian-12-standard_12.12-1`（CT110 同款）、`ubuntu-24.04-standard`、`alpine-3.22` | `pveam list local` |
| CT110：Debian 12.15，unprivileged，`nesting=1`，容器内 `user.max_user_namespaces` 未限制；宿主 `/etc/subuid` 只有 `root:100000:65536` | CT110、pve0 |
| `proxmox-lxc` 模块：`features` 只支持 `nesting`、`fuse`，`keyctl` 被注释掉；bpg provider `0.118.1` | 模块、`terraform/proxmox/versions.tf` |
| `jenkins-agent` role 把身份写死为 `['iac-apps', 'iac-deploy']`（`tasks/main.yml` 的断言、`runtime.yml` 的“两个不同 UID”断言）；出站模板对所有身份一律放行公网 `tcp dport 443` | role |
| 现在没有任何测试套件带 `--root`：`validate-test-suites.sh` 里 `gateway-backup` 两个测试都不要 root。GitHub runner 上真正用到 root 的是两处：`apt-get install` 测试工具（tmux、openssh-server、wireguard-tools、nftables），以及 `jenkins-agent-egress-test.py` 里的 `sudo -n nft -c` | `scripts/ci/validate-test-suites.sh`、`.github/workflows/repo-validation.yml`、egress 测试 |

## 3. 设计决策

### V1 — Terraform：新文件 `terraform/proxmox/jenkins-pr-agent.tf`

| 项 | 取值 | 理由 |
| --- | --- | --- |
| 主机名 | `jenkins-pr-agent` | 与 `jenkins-agent`（CT110）并列，名字直接说明用途 |
| VMID / IP | **121 / `192.168.1.121/24`**，网关 `192.168.1.1`，`vmbr1` | 沿用“VMID = IP 末段”；118 已被 hindsight 占用；119 归 Gitea 搬迁设计（#379，G1 已定）；108、120 在 PBS 上有旧组（§2、#379 §2），避开；121 已复核空闲（§2，O1） |
| 模板 | `debian-12-standard_12.12-1`，与 CT110 相同 | `jenkins-agent` role 只认 Debian 12；Podman 4.3.1（bookworm）够用，见 V5 |
| 规格 | `cores = 2`、`memory = 2048`、`swap = 1024`、`rootfs_size = "16G"`、`rootfs_storage = "vmdata"` | Q2 |
| 特性 | `unprivileged = true`、`features = ["nesting=1"]` | rootless Podman 需要 nesting；不开 `keyctl`（模块不支持，见 V5 的 `keyring = false`），不开 `fuse`（内核 7.0 支持 rootless 原生 overlay） |
| inventory | `ansible_host "jenkins_pr_agent"`，组 `["pve_lxc", "jenkins_pr_agent"]` | 新组，不进 `jenkins_agent` 组，所以 CT110 的 group_vars 不会套到它身上 |
| 备份 | 不加入 pve0 的备份作业（本地每日作业 `686d6cc6`、T7910 引擎触发的 PBS 作业 `69f0f583`） | 容器不保存需要保留的状态：工具链、Podman 镜像库、缓存都由 Terraform + Ansible 重建（缓存由 `ci/cache-warm` 重新预热），三个连接 secret 在 IaC Vault；丢失时按 §7 第 4、5 步重建，与 §7 回滚“容器里没有任何需要保留的数据”一致 |
| 宿主侧防火墙 | 同一文件内的 `proxmox_virtual_environment_firewall_options`、`_firewall_ipset`、`_firewall_rules`（V3） | 与容器绑定，一起建、一起删 |

数据中心防火墙的开关是集群级配置，不属于这台容器，单独放在 `terraform/proxmox/cluster-firewall.tf`（V3）。两份文件都归 `control-plane`：Jenkins 的 plan 一旦触及 `module.jenkins_pr_agent`、它的防火墙资源或集群防火墙，必须 fail closed（与 CT107、CT110 的 AD-1 规则一致）。现在这条规则只写在 AD-1 里，仓库里没有找到对应的代码检查，实现时一并补上（§6）。

**`peer-preflight.py` 的对应物**：CT110 首次创建前有 `scripts/jenkins/peer-preflight.py` 检查 VMID、IP 和 NetBox 没有冲突。新容器复用它，加一个目标参数（VMID 121、`192.168.1.121/24`、`jenkins-pr-agent`），不复制一份。

### V2 — Ansible：复用 `jenkins-agent` role，加一个 `profile` 开关

**决定**：不新建 role。`jenkins-agent` role 加变量 `jenkins_agent_profile`，取值 `peer`（默认，CT110）或 `pr`（新容器）。agent.jar、JRE、离线工具链、systemd 模板、连接 secret 的放置这些逻辑两边完全相同，新建 role 只会复制一份，以后两边漂移。

profile 决定的东西：

| 方面 | `peer`（CT110，不变） | `pr`（新容器） |
| --- | --- | --- |
| 身份集合断言 | **字面量** `['iac-apps', 'iac-deploy']`，不从变量读 | 字面量 `['iac-docbot', 'iac-review', 'iac-validate']` |
| “不同 UID”断言 | `unique | length == 2` | `unique | length == 3` |
| marker 目录、`jenkins-agent-markers` 组 | 有 | 没有（PR 作业不写 marker，D1） |
| `iac-global` 锁 | 部署作业使用 | 不使用（D1） |
| 出站模板 | 现有模板，公网 443 对所有身份放行 | 按身份的公网策略（V3 第二层） |
| rootless Podman | 不装（AD-10：CT110 不得装 Docker） | 只给 `iac-validate` 装和配置（V5） |
| `deploy-jenkins-agent.yml` 的维护门（in-progress marker、身份下有无多余进程） | 有 | 只保留“身份下除 agent JVM 外没有进程” |

**CT110 仍只有两个身份**，靠三层保证，不靠变量：

1. role 的 `peer` 断言写的是字面量列表，不是 `jenkins_agent_instances` 的派生值；改 inventory 加第三个身份会在断言处失败。
2. `profile` 默认值是 `peer`，并且 `tasks/main.yml` 断言：`jenkins_agent` 组内的主机 `profile` 必须是 `peer`，`jenkins_pr_agent` 组内必须是 `pr`。把 CT110 改成 `pr` 也会失败。
3. `tests/ci/` 里拒绝第三个身份的测试（`jenkins-agent-jobs-test.py` 的 `PEER_IDENTITIES`、egress 测试对 `defaults` 的身份断言、`jenkins-peer-repair-test.py` 的第三身份拒绝用例）一条不改；只新增针对 `pr` profile 的测试（§6）。

变量放置：

- `ansible/roles/jenkins-agent/defaults/main.yml`：现有值不动（即 CT110 的值）；新增 `jenkins_agent_profile: peer`。
- `ansible/inventory/group_vars/jenkins_pr_agent.yml`（新）：`jenkins_agent_profile: pr`、三个 `jenkins_agent_instances`、`jenkins_agent_egress_targets`、`jenkins_agent_public_egress`（V3）、`jenkins_pr_agent_gitea_address`、Podman 相关变量。
- 三个连接 secret 放 IaC Vault：`vault_jenkins_pr_agent_validate_secret`、`vault_jenkins_pr_agent_review_secret`、`vault_jenkins_pr_agent_docbot_secret`，经 group_vars 间接引用，与 CT110 的做法一致。

新 playbook `ansible/playbooks/deploy-jenkins-pr-agent.yml`：`hosts: jenkins_pr_agent`，Deploy play（`common` 之后 `jenkins-agent`），Verify play（`tags: [verify]`）包含 §5 的全部探针。进 execution map 的 `control-plane`。`jenkins_agent_install_authorized` 和 `jenkins_agent_activate` 两个开关的含义与 CT110 相同，默认都是 `false`。

### V3 — 出站：两层

#### 第一层：Proxmox 宿主侧防火墙（容器内 root 改不了）

规则挂在 pve0 上这台容器 veth 对应的防火墙网桥上，容器内的任何进程（包括 root、包括 rootless 容器）都看不到、也改不了。它分不清 UID，所以只能是三个身份需求的并集，作用是限制“容器内拿到 root”之后的破坏范围。

**前提：开启数据中心防火墙**。现在整个集群的防火墙是关的（§2），不开数据中心开关，容器级规则不生效。开启方式要做到对其他主机和客户机零影响：

- `cluster.fw`：`enable: 1`，`policy_in: ACCEPT`，`policy_out: ACCEPT`（`policy_forward` 若可用也设为 `ACCEPT`）。
- 不写任何集群级规则和安全组。
- 客户机级防火墙默认是关的：只有 `<vmid>.fw` 里写了 `enable: 1` 的客户机才过滤。现有客户机都没有 `.fw` 文件，所以虽然 CT107、CT110 等网卡上有 `firewall=1`，开启后仍不过滤（只是多经过一个防火墙网桥）。
- 节点级（`host.fw`）默认随数据中心开启而启用，但它的入站默认策略取 `policy_in`，已设为 `ACCEPT`，再加上 PVE 自带的管理端口放行，不会把自己锁在外面。
- 这是集群级改动（pve0、pve1 的 `/etc/pve` 共享），要单独授权，见 §7 第 3 步的证明方法。

Terraform 资源：`proxmox_virtual_environment_cluster_firewall`（`cluster-firewall.tf`）。

**容器级选项**（`proxmox_virtual_environment_firewall_options`，VMID 121）：

| 选项 | 值 | 理由 |
| --- | --- | --- |
| `enabled` | `true` | |
| `ipfilter` | `true` | 容器内 root 能改自己的 IP。开启后，网卡只能用配置里的 IP 发包，冒充其他内网地址的包被丢弃 |
| `macfilter` | `true`（默认） | 同理，防 MAC 冒充 |
| `dhcp`、`ndp`、`radv` | `false` | 静态地址，不需要；也防止容器充当 DHCP 或 RA 源 |
| `input_policy` | `DROP` | 容器不对外提供服务（Jenkins inbound agent 是向外连） |
| `output_policy` | `REJECT` | 拒绝而不是丢弃，探针和工具能立刻失败，不必等超时 |

**IP 集合**（容器级 `ipset`）：

| 名称 | 内容 |
| --- | --- |
| `private` | `10.0.0.0/8`、`100.64.0.0/10`、`169.254.0.0/16`、`172.16.0.0/12`、`192.168.0.0/16`、`fc00::/7`、`fe80::/10`（与 CT110 nftables 的 `private_v4`、`private_v6` 相同） |
| `gitea` | `var.gitea_address`（默认 `192.168.1.119`，即搬迁后的 Gitea；早于搬迁建成时临时覆盖为 `192.168.1.107`） |
| `admin` | `var.pr_agent_admin_sources`：运行 Ansible 的 Mac 的地址（待决 O7） |

**规则**（自上而下，首条匹配生效）：

| # | 方向 | 动作 | 目的地 / 来源 | 协议/端口 | 谁需要 |
| --- | --- | --- | --- | --- | --- |
| 1 | OUT | ACCEPT | `192.168.1.1` | udp/tcp 53 | 全部（DNS） |
| 2 | OUT | ACCEPT | `192.168.1.107` | tcp 8080 | 全部（agent 连 controller） |
| 3 | OUT | ACCEPT | `+gitea` | tcp 3000 | 全部（匿名读 PR head；`iac-docbot` 用 token 推 `oink/*`） |
| 4 | OUT | REJECT | `+private` | 任意 | 其余内网一律拒绝 |
| 5 | OUT | ACCEPT | 任意 | tcp 443 | `iac-validate`、`iac-docbot` 的公网 443；`iac-review` 的 Anthropic 地址段是其子集 |
| — | OUT | policy REJECT | | | 其余全部拒绝，包括公网 80、22 |
| 6 | IN | ACCEPT | `+admin` | tcp 22 | 从 Mac 跑 Ansible |
| — | IN | policy DROP | | | |

说明：

- 不放行 Gitea 的 SSH 端口（2222）：PR 车道和 `iac-docbot` 都走 HTTP（`iac-docbot` 用 token，见 V4）。
- 不放行任何 PVE 8006、CT106 22、`192.168.1.105:443`、PBS、网关管理端口：都被第 4 条拒绝。
- Ansible 部署时容器内 `apt` 也受这套规则约束，所以 apt 源改为 `https://deb.debian.org`（V5）。
- `pve0` 自己的 `192.168.1.50` 也在 `private` 里，被拒绝。

#### 第二层：容器内按 UID 的 nftables

沿用 CT110 的 `table inet jenkins_agent_egress`（同名表、同一套加载顺序：模板经 `nft -c` 校验，`/etc/nftables.conf` include，`nftables.service` 开机加载，agent unit 要求表已加载才启动）。模板改为按身份取公网策略：新变量 `jenkins_agent_public_egress`，取值 `any443`（现有行为）或一个地址段列表。`peer` profile 下两个身份都是 `any443`，渲染结果与现在逐字节相同（§6 有测试锁定）。

| 身份 | DNS 192.168.1.1 | controller 107:8080 | Gitea `gitea_address`:3000 | 公网 tcp 443 | Anthropic API | 其余内网 | 其余一切 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `iac-validate` | 放行 | 放行 | 放行 | **放行**（PyPI、Galaxy、Terraform registry、Go proxy、Hugo 模块、`github.com` 给 `mirror-check`） | 放行（属于公网 443） | 拒绝 | 拒绝 |
| `iac-review` | 放行 | 放行 | 放行 | **拒绝** | **放行**：只放行 Anthropic 公布的地址段 | 拒绝 | 拒绝 |
| `iac-docbot` | 放行 | 放行 | 放行（推 `oink/*`、开草稿 PR） | **放行**（Hugo 模块） | 拒绝不了（属于公网 443），但它不持有 Claude 凭据 | 拒绝 | 拒绝 |
| root（容器内） | 只受第一层约束 | | | | | 第一层拒绝 | 第一层拒绝 |

Anthropic 地址段写成变量 `jenkins_pr_agent_anthropic_ranges`，落地前按 Anthropic 文档核实（迁移设计 D1 给的例子是 `160.79.104.0/23`、`2607:6bc0::/48`）。Claude Code CLI 在 `iac-review` 上运行时设 `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`，关闭遥测和自动更新，只连 API；OAuth token 认证是否还要连别的主机，在 §5 的证明中实测（待决 O5）。

rootless 容器的流量：Podman 4.3 的 rootless 网络是 `slirp4netns`，它作为 `iac-validate` 用户的进程向外连接，所以 `meta skuid` 规则同样管得住容器里的流量。默认测试容器用 `--network=none`，需要下载时才用 `slirp4netns`（V5）。

DNS：三个身份共用 `192.168.1.1`。CT110 的 resolv.conf 断言（只允许声明过的解析器）原样适用。

### V4 — 凭据放置和调度隔离

#### 凭据表

| 凭据 | 存放 | 作用域 | 绑定在哪 | 谁能读到 |
| --- | --- | --- | --- | --- |
| agent 连接 secret ×3 | IaC Vault → 容器内 `/etc/jenkins-agent/<身份>/`，root 拥有，只有对应身份可读（CT110 同款） | 每身份一份 | agent 启动 | 该身份；容器内 root |
| `claude-code-oauth-token`（secret text） | Jenkins controller | 只放在需要它的项目自身的凭据库上：Multibranch 项目 `pr/claude-review`、`pr/doc-discovery`（Multibranch 项目本身是文件夹，可以有自己的凭据库），以及文件夹 `oink/proposal/` | `iac-review` 的阶段 | `iac-review` 的构建期间 |
| `oink-bot-gitea-token`（secret text） | Jenkins controller | 只放在文件夹 `oink/publisher/` | `iac-docbot` 的阶段 | `iac-docbot` 的构建期间 |
| Gitea 扫描/status token（`jenkins-ci` 账号） | Jenkins controller | 三个 Multibranch 项目的扫描凭据 | controller 上的扫描和 status 回写 | 只在 controller；不发到 agent（见下） |
| 部署凭据（proxmox、vault 密码、SSH、n8n 等） | Jenkins controller | 部署作业所在位置（AD-5），与 `pr/`、`oink/` 没有交集 | CT110 | PR 作业读不到 |
| `iac-validate` | — | **没有任何凭据** | — | — |

把凭据放在最小的容器里，而不是放在 `pr/`、`oink/` 文件夹：放在 `pr/` 上，`pr/repo-validation` 也能解析到 Claude token；放在 `oink/` 上，`oink/doc-proposal` 也能解析到 `oink-bot` token。为此 D9 的两个 oink 作业要多一层文件夹：`oink/proposal/doc-proposal`、`oink/publisher/doc-publisher`（对迁移设计的改动，见 §6）。

**扫描 token 不到 agent**：Gitea 插件默认用扫描凭据在 agent 上 checkout。三个 PR pipeline 一律 `options { skipDefaultCheckout() }`，再用 `git -c credential.helper=` 从 `http://<gitea_address>:3000/homelab/IaC.git` 匿名取 `refs/pull/<CHANGE_ID>/head`（IaC 仓库对匿名可读，Q4），与 `Jenkinsfile-peer` 的取码方式一致。Remote Jenkinsfile Provider 在 controller 上读 `main` 的 pipeline，也配置为匿名。剩下的风险是 pipeline 本身写 `withCredentials` 去绑扫描 token：pipeline 来自 `main`（D2），PR 改不了；§6 再加一条测试，`ci/jenkins/Jenkinsfile-pr-*`、`Jenkinsfile-oink-*`、`Jenkinsfile-mirror-check` 里不得出现扫描凭据的 ID。

**残余风险（要用户明确接受，待决 O8）**：三个身份在同一个容器里。三身份拆分挡住的是以非 root 运行的 PR 代码。PR 代码一旦在容器内提权到 root，就能读到 Claude token（构建期间的 `/proc/<pid>/environ`）、`oink-bot` token 和三个连接 secret，并经公网 443 外泄。挡不住的部分由第一层兜底：拿不到任何部署凭据（不在这台容器上），碰不到内网其他主机。代价有界：Claude token 吊销重发；`oink-bot` 最多多出分支和草稿 PR。缓解：容器开 `unattended-upgrades` 的安全更新；三个身份都没有 sudo；rootless 容器里的 root 映射为 `iac-validate` 的 subuid，不是容器的 root。

#### 调度隔离：Job Restrictions 节点白名单

D2 已保证 PR 改不了 `agent { label }`。节点侧再用 Job Restrictions 插件的“按作业名正则”白名单，**每个节点都配，包括 controller 自己的 built-in 节点**。只给新节点配不够：PR 作业如果没有 label 约束，可能落到 built-in 节点上，而那里有 controller 的全部权限。

| 节点 | 只接受的作业（正则，作业全名） |
| --- | --- |
| `iac-validate` | `^(pr/(repo-validation\|doc-discovery)\|ci/mirror-check\|ci/cache-warm)(/.*)?$` |
| `iac-review` | `^(pr/(claude-review\|doc-discovery)\|oink/proposal/doc-proposal)(/.*)?$` |
| `iac-docbot` | `^oink/publisher/doc-publisher$` |
| `iac-deploy`（CT110） | `^IaC-Homelab-Pipeline$`（加上 `Webhook-Router` 的下游，按 `ci/agent-jobs.yml` 生成） |
| `iac-apps`（CT110） | `^n8n-rental$` |
| built-in | 现有 controller 作业的显式列表；`pr/`、`oink/`、`ci/` 开头的一律不在其中 |

正则不手写进 JCasC，而是由 `ci/agent-jobs.yml` 生成到 `jenkins_casc_nodes`（每个节点的 `nodeProperties`），测试校验两者一致（§6）。Job Restrictions 的 JCasC 写法在 PR-A 落地时对照插件文档核实。插件进 BOM（迁移设计已列）。

`doc-discovery` 是一个作业跨两个节点（prepare 在 `iac-validate`，discover 在 `iac-review`），所以它同时出现在两个节点的白名单里；它的 Claude token 只在 discover 阶段绑定，`ci/agent-jobs.yml` 按阶段写节点和凭据（§6）。

### V5 — rootless Podman：需要 root 的测试怎么跑

**范围**：只有 `iac-validate` 用 Podman。`iac-review`、`iac-docbot` 不分配 subuid，不能起容器。

**安装**（Ansible，部署时，Debian 12 包）：`podman`（4.3.1）、`crun`、`slirp4netns`、`uidmap`（`newuidmap`/`newgidmap`）、`fuse-overlayfs` 不装（原生 overlay）。apt 源改为 `https://deb.debian.org/debian`（第一层只放行 443）。

**subuid/subgid**：容器本身只有 0–65535 这 65536 个 UID（宿主 `root:100000:65536`）。给 `iac-validate` 分配 `32768:32768`（容器内 UID 32768–65535）。测试镜像只用 root 拥有的文件，32768 个映射够用；`storage.conf` 设 `ignore_chown_errors = "true"` 兜底。若实测不够，再扩展容器的 idmap（要改 pve0 的 `/etc/subuid`、`/etc/subgid` 和容器的原始 `lxc.idmap`，后者 API 只允许 `root@pam`，Terraform 做不了），所以先不这样做（待决 O4）。

**`iac-validate` 的 Podman 配置**（`~/.config/containers/`，root 拥有、只读，PR 代码改不了）：

- `containers.conf`：`cgroup_manager = "cgroupfs"`（没有 systemd 用户会话），`events_logger = "file"`，`keyring = false`（容器没开 `keyctl`），`runtime = "crun"`，`netns = "none"`（默认无网络）。
- `storage.conf`：`driver = "overlay"`，`graphroot` 在 `/var/lib/jenkins-agent/iac-validate/containers`；`additionalimagestores = ["/var/lib/jenkins-pr-images"]`（见下）。
- `XDG_RUNTIME_DIR=/run/user/<uid>`，由 tmpfiles 创建。

cgroupfs 下 rootless 容器设不了内存、PID 上限；资源上限由整个 LXC 的 2 GiB 兜底。

**镜像来源和固定**：

- 基础镜像：`docker.io/library/debian:12-slim@sha256:<digest>`，digest 记进 `ci/toolchain-bom.yml`。
- 测试镜像 `localhost/iac-pr-root:<BOM 版本>`：由仓库里的 `ci/containers/pr-root/Containerfile` 构建，安装测试需要的系统工具：`nftables`、`iproute2`、`tmux`、`openssh-server`、`wireguard-tools`、`util-linux`（`setsid`、`flock`）、`git`、`python3`、`ca-certificates`。apt 源固定到 `snapshot.debian.org` 的一个时间点（时间戳也进 BOM），构建结果可复现。
- 构建在 **Ansible 部署时**由 root 完成，写进 root 拥有、对 `iac-validate` 只读的附加镜像库 `/var/lib/jenkins-pr-images`。PR 代码以 `iac-validate` 运行，改不了这个镜像库；它自己的 `graphroot` 里即使放了同名镜像，pipeline 也按镜像 ID 运行：Ansible 把镜像 ID 写进 root 拥有的 `/etc/jenkins-pr/root-image.id`，pipeline 读它，用 `podman run --pull=never <ID>`。
- 改镜像 = 改 Containerfile 或 BOM → 合并到 `main` → 重新跑 `deploy-jenkins-pr-agent.yml`。PR 构建从不 pull、从不 build。

**测试怎么跑**：整条 `validate-repository.sh` 在一次性容器里以容器内 root 运行，与 GitHub runner 上的行为对应：

```text
podman run --rm --pull=never --name "iac-pr-${BUILD_TAG}" \
  --network=slirp4netns \
  --cap-drop=all --cap-add=NET_ADMIN,NET_RAW,SYS_ADMIN,SETUID,SETGID,CHOWN,DAC_OVERRIDE,FOWNER,KILL \
  --security-opt=no-new-privileges \
  -v "$WORKSPACE:/work" -v /var/cache/iac-validate:/cache:O \
  -e REPO_VALIDATION_REQUIRE_ALL=1 -e REPO_VALIDATION_ALLOW_ROOT=1 \
  -w /work "$(cat /etc/jenkins-pr/root-image.id)" \
  scripts/ci/validate-repository.sh "$BASE_SHA" "$HEAD_SHA"
```

（具体参数在 PR-A 实现时定，这里只说明形态。）

- 容器内的 root 只在容器自己的 user namespace 里有能力：它的网络命名空间归这个 user namespace 所有，所以建网络命名空间、`ip link`、`nft -c` 都能做，影响不到 LXC 本身。`jenkins-agent-egress-test.py` 的 `nft -c` 在容器里以 euid 0 直接运行，不需要 `sudo`。
- `tests/gateway-backup/` 两个测试本身不要 root（§2），在容器里同样跑；以后新加的 `--root` 测试也是这样跑。
- 网络：`slirp4netns` 由 `iac-validate` 的进程发出，受第二层 `skuid` 规则和第一层约束。
- 回退（Q1 已定）：某个测试在 rootless 容器里仍跑不了（例如要真实内核的 nftables 加载权限），就在 PR 上记为 `NOT RUN`，从 `REPO_VALIDATION_REQUIRE_ALL` 中排除，由 Mac 本地补跑。

**缓存（G2）**：

- 位置：`/var/cache/iac-validate/{uv,pip,ansible-collections,terraform-plugins,go-mod,hugo}`，`iac-validate` 拥有。
- 写入只在可信的 `main` 上进行：新作业 `ci/cache-warm`，由 `main` 推送触发（以及每周一次），在 `iac-validate` 上用 `main` 的锁文件预热缓存，取代 GitHub 的 `refresh-ansible-collections-cache.yml`。
- PR 构建以 overlay（`:O`）挂载缓存：容器内可写，构建结束写入丢弃，所以一个 PR 污染不了缓存，也影响不了下一个 PR。
- 寻址：Ansible collections 按 `ansible/requirements.yml` 的哈希分目录；Terraform 用 `TF_PLUGIN_CACHE_DIR`，provider 由 `.terraform.lock.hcl` 的哈希校验；uv 按包哈希缓存。缓存未命中时照常下载（公网 443），只是慢。
- 磁盘预算：缓存上限 4 GB，`ci/cache-warm` 每次先按 LRU 清到上限以下。

**清理**：

- 每次构建：`--rm`；pipeline 的 `post { always { podman rm -f --ignore "iac-pr-${BUILD_TAG}" } }`；`cleanWs()`。
- 构建开始前：`podman ps -aq` 必须为空，否则先 `podman rm -f` 全部，再检查一次，仍不为空就失败。
- 定时：root 的 systemd timer 每天以 `iac-validate` 身份执行 `podman system prune -f --filter until=24h`（只清它自己的 `graphroot`；附加镜像库只读，不受影响）。
- 进程残留：构建之间 `iac-validate` 下除 agent JVM 外不得有进程（`deploy-jenkins-pr-agent.yml` 的维护门与 verify 都检查；构建结束时检查一次，用迁移设计 D4 的重试写法避免 durable-task watcher 误报）。

## 4. 不采用的方案

| 方案 | 不采用的原因 |
| --- | --- |
| 新建 role `jenkins-pr-agent` | agent.jar、JRE、离线工具链、systemd、secret 放置全部重复；两份代码以后会漂移。CT110 的两身份约束用字面量断言保住，不需要拆 role |
| 只用容器内 nftables，不开宿主侧防火墙 | 容器内 root（包括提权后的 PR 代码）能删表；D1 明确要求第一层在容器外 |
| 用 `unshare -rn` 代替 Podman | 也能给 root 测试一个自己的 user/net namespace，而且不需要镜像。但测试要的系统工具（sshd、wg、tmux）得装在 LXC 本身上，PR 代码能直接调用；Q1 已定为容器方案 |
| rootless Docker | Debian 12 上 rootless Docker 依赖 systemd 用户会话和额外的 `dockerd` 守护进程；Podman 无守护进程，更简单 |
| 每次构建 `podman pull` / `podman build` | 镜像内容会随 PR 时刻漂移；PR 代码可影响构建；改为部署时构建、按 ID 运行 |

## 5. 拿到真实凭据之前的证明

全部在 Jenkins 不放任何 Claude token、`oink-bot` token 的状态下完成。前一半在 agent 未激活（`jenkins_agent_activate: false`）时做，后一半在 agent 连上 controller 后再做一遍。每次结果写进 AD-9 格式的记录。

### 5.1 重启后规则仍在

1. `pct reboot 121`（从 Mac 经 pve0，或 `pvesh`）。
2. 容器内：`systemctl is-enabled nftables` 为 `enabled`；`nft list table inet jenkins_agent_egress` 成功且与模板渲染结果一致。
3. 宿主：`pve-firewall status` 为 `enabled/running`；`pvesh get /nodes/pve0/lxc/121/firewall/options` 中 `enable=1`、`ipfilter=1`；`pvesh get /nodes/pve0/lxc/121/firewall/rules` 与 Terraform 声明一致。
4. 重新跑 5.2、5.3 的全部探针。
5. 再对 pve0 做一次 `pve-firewall restart`，重复第 3、4 步（证明规则在 `/etc/pve` 里，不依赖运行时状态）。

### 5.2 每个身份一个放行、一个拒绝（第二层）

用 `runuser -u <身份> -- timeout 5 bash -c 'exec 3<>/dev/tcp/<目标>'`，同 CT110 的探针写法。每个拒绝的目标同时由另一个身份证明可达，拒绝才算数。

| 身份 | 放行 | 拒绝 |
| --- | --- | --- |
| `iac-validate` | `192.168.1.107:8080`、`<gitea_address>:3000`、`pypi.org:443` | `192.168.1.50:8006`、`192.168.1.106:22`、`192.168.1.105:443` |
| `iac-review` | `192.168.1.107:8080`、`api.anthropic.com:443`（解析到 Anthropic 地址段） | `pypi.org:443`、`github.com:443`、`192.168.1.50:8006` |
| `iac-docbot` | `<gitea_address>:3000`、`proxy.golang.org:443` | `192.168.1.50:8006`、`<gitea_address>:2222` |
| `iac-validate` 的 rootless 容器（`--network=slirp4netns`） | `pypi.org:443` | `192.168.1.50:8006` |
| `iac-validate` 的 rootless 容器（默认 `--network=none`） | — | `pypi.org:443` |

另加三条 Podman 自身的证明：容器内 `id -u` 为 0，`unshare -n true` 和 `nft -c -f <渲染的规则>` 成功；`iac-review`、`iac-docbot` 运行 `podman info` 失败（没有 subuid）；`iac-validate` 能从 root 拥有的附加镜像库按 ID 启动测试镜像，但 `podman rmi`、`podman tag` 改不了它。最后一条不成立时，退回为镜像放在 `iac-validate` 自己的 `graphroot`，每次运行前核对镜像 ID 与 `/etc/jenkins-pr/root-image.id` 一致（PR 代码能篡改它，影响的只是验证结果，不涉及凭据）。

### 5.3 宿主侧防火墙在容器内 root 下也挡得住（第一层）

在容器内以 root 执行，先**清空第二层**（`nft flush ruleset`，证明结束后由重启或重新加载恢复）：

| 用例 | 预期 |
| --- | --- |
| root → `192.168.1.50:8006`、`192.168.1.106:22`、`192.168.1.105:443`、`192.168.1.1:80` | 拒绝 |
| root → `<gitea_address>:2222` | 拒绝 |
| root → 公网 `1.1.1.1:80`、公网 `:22` | 拒绝 |
| root → `192.168.1.107:8080`、`<gitea_address>:3000`、公网 443 | 放行（证明拒绝不是因为网络整体不通） |
| root `ip addr add 192.168.1.250/24 dev eth0`，以该地址为源连 `192.168.1.107:8080` | 不通（`ipfilter`） |
| 从 LAN 上非 `admin` 的主机连容器 22 | 不通 |

结束后 `pct reboot 121`，回到 5.1 的检查。

### 5.4 调度隔离（agent 连上后）

- 建一个名为 `pr/sched-probe` 的临时作业，`agent { label 'iac-deploy' }`：一直排队，不被调度（Job Restrictions 拒绝）；同样试 `iac-apps`、built-in。
- 建临时作业 `IaC-sched-probe`，`agent { label 'iac-validate' }`：不被调度。
- 在 `pr/` 下的临时作业里以 `iac-validate` 执行 `env`、`ls /etc/jenkins-agent`、`cat /etc/jenkins-agent/iac-review/*`：没有任何凭据环境变量；其他身份的 secret 目录不可读。
- 结束后删除临时作业。

### 5.5 Claude CLI 的出站（O5）

在 `iac-review` 下，不带 token 运行固定版本的 `claude --version` 和一次必然认证失败的 `claude -p`，同时在容器内抓 `nft monitor trace`（或查看 reject 计数），确认除 Anthropic 地址段外没有被拒绝的连接尝试。有的话，按结果决定是加地址还是关闭对应功能，再进入 P1。

## 6. 需要改的文件（只列出，本 PR 不改）

### `ci/agent-jobs.yml`

- 顶层新增 `agent_hosts`：`ct110: [iac-deploy, iac-apps]`、`jenkins-pr-agent: [iac-validate, iac-review, iac-docbot]`；每个作业加 `agent_host`。
- 新增七个入口，全部 `enabled: false`、`evidence: null`、不带 `scope`（不改动任何东西）：

| 作业 | 节点（按阶段） | `credentials_by_stage` |
| --- | --- | --- |
| `pr/repo-validation` | `iac-validate` | 空 |
| `pr/claude-review` | `iac-review` | `review: [claude-code-oauth-token]` |
| `pr/doc-discovery` | `prepare: iac-validate`、`discover: iac-review` | `prepare: []`、`discover: [claude-code-oauth-token]` |
| `oink/proposal/doc-proposal` | `iac-review` | `proposal: [claude-code-oauth-token]` |
| `oink/publisher/doc-publisher` | `iac-docbot` | `publish: [oink-bot-gitea-token]` |
| `ci/mirror-check` | `iac-validate` | 空 |
| `ci/cache-warm` | `iac-validate` | 空 |

- 新增字段 `nodes_by_stage`（只用于 `pr/doc-discovery`），以及由它生成 Job Restrictions 正则的约定。

### Terraform / Ansible

| 文件 | 改动 |
| --- | --- |
| `terraform/proxmox/jenkins-pr-agent.tf` | 新增：模块调用、防火墙选项、ipset、规则、`ansible_host`、输出 |
| `terraform/proxmox/cluster-firewall.tf` | 新增：数据中心防火墙开启，`policy_in`/`policy_out` 为 `ACCEPT` |
| `terraform/proxmox/variables.tf` | `gitea_address`（默认 `192.168.1.119`）、`pr_agent_admin_sources` |
| Jenkins plan 的 `control-plane` 拒绝 | 补上检查：plan 触及 CT107、CT110、`jenkins_pr_agent`、集群防火墙时 fail closed（AD-1 现在只有文字） |
| `scripts/jenkins/peer-preflight.py` | 目标参数化，支持 VMID 121 |
| `ansible/roles/jenkins-agent/defaults/main.yml` | 新增 `jenkins_agent_profile: peer`、`jenkins_agent_public_egress`（CT110 两身份都为 `any443`）；其余不动 |
| `ansible/roles/jenkins-agent/tasks/main.yml`、`runtime.yml` | 按 profile 分支的字面量身份断言、组与 profile 一致的断言；marker 只在 `peer`；新增 `podman.yml`（只在 `pr`） |
| `ansible/roles/jenkins-agent/templates/jenkins-agent-egress.nft.j2` | 按身份的公网策略；`peer` 渲染结果不变 |
| `ansible/roles/jenkins-agent/templates/` | 新增 `containers.conf.j2`、`storage.conf.j2`、prune timer |
| `ansible/inventory/group_vars/jenkins_pr_agent.yml` | 新增 |
| `ansible/inventory/group_vars/all/vault.yml` | 三个 `vault_jenkins_pr_agent_*_secret`（Vault 写入单独进行） |
| `ansible/playbooks/deploy-jenkins-pr-agent.yml` | 新增，Deploy + Verify，§5 的探针 |
| `ansible/roles/jenkins/defaults/main.yml` | `jenkins_casc_nodes` 加三个节点；所有节点（含 built-in）的 Job Restrictions |
| `ci/toolchain-bom.yml` | Podman 相关包版本、`debian:12-slim` digest、snapshot 时间戳、Claude Code CLI、gitleaks、uv、Terraform、Go、Hugo 的版本和校验；Job Restrictions 插件（迁移设计已列） |
| `ci/agent-toolchain.lock.json` | `pr` profile 的离线工具链条目 |
| `ci/containers/pr-root/Containerfile` | 新增 |
| execution map | `deploy-jenkins-pr-agent` 归 `control-plane` |

### 测试

| 文件 | 改动 |
| --- | --- |
| `tests/ci/jenkins-agent-jobs-test.py` | `PEER_IDENTITIES` 不动；新增 `PR_IDENTITIES = {iac-validate, iac-review, iac-docbot}`，两者都写成测试内常量，不从 yml 读；断言 `agent_hosts.ct110` 恰为 `PEER_IDENTITIES`；PR/oink/ci 作业只落在 `PR_IDENTITIES`，部署作业只落在 `PEER_IDENTITIES`；`iac-validate` 的任何阶段凭据为空；`oink-bot-gitea-token` 只出现在 `iac-docbot` 的阶段；`claude-code-oauth-token` 只出现在 `iac-review` 的阶段；生成的 Job Restrictions 正则与入口一致，且 PR 作业名不匹配 CT110 和 built-in 的正则 |
| `tests/ci/jenkins-agent-egress-test.py` | CT110 矩阵和“身份恰为两个”的断言不动；新增：`peer` 渲染结果与改动前逐字节相同；`pr` 渲染中 `iac-review` 没有不限目的地的 `tcp dport 443 accept`，只有 Anthropic 地址段；三个身份都拒绝 `private` 集合；`nft -c` 校验 `pr` 渲染结果 |
| `tests/ci/jenkins-role-fixture-test.py` | 新增 `pr` profile 的 fixture；`peer` profile 加第三个身份必须在断言处失败；`jenkins_agent` 组设成 `pr` 必须失败 |
| `tests/ci/jenkins-peer-repair-test.py` | 不动（第三身份拒绝用例保留） |
| 新增 `tests/pr-agent-firewall/` | 仿照 `tests/oci-ingress/` 的 mock provider `terraform test`：规则顺序（DNS、controller、Gitea 在 `private` 拒绝之前；公网 443 在其后）、`ipfilter = true`、`input_policy = "DROP"`、`output_policy = "REJECT"`、集群防火墙 `policy_in`/`policy_out` 为 `ACCEPT` |
| 新增 PR pipeline 静态测试 | `ci/jenkins/Jenkinsfile-pr-*`、`Jenkinsfile-oink-*`、`Jenkinsfile-mirror-check`：有 `skipDefaultCheckout`；不出现 `iac-global`、marker 写入、扫描凭据 ID；`agent { label }` 只用对应身份；`podman run` 只用 `--pull=never` 和 ID 文件 |
| `scripts/ci/classify-pr.sh`、`validate-repository.sh`、`validate-test-suites.sh` | 新路径归类；`tests/pr-agent-firewall/` 进套件 |

### 文档

| 文件 | 改动 |
| --- | --- |
| `docs/architecture/ci-only-execution-architecture.md` | AD-1：`control-plane` 加 `deploy-jenkins-pr-agent`、`jenkins-pr-agent` 容器和集群防火墙；AD-5：凭据放在最小容器（Multibranch 项目、`oink/proposal/`、`oink/publisher/`）；AD-10：CT110 仍只有两个身份；新增验证容器一节（两层出站、rootless Podman、残余风险）；“不得安装 Docker”只约束 CT110 |
| `docs/architecture/cicd-architecture.md` | PR 车道的节点、Job Restrictions |
| `docs/architecture/ansible-role-architecture.md` | `jenkins-agent` 的 `profile` 开关 |
| `docs/planning/2026-12-18-iac-gitea-primary-migration.md` | D1：VMID 121、链接本文；D9：作业名改为 `oink/proposal/doc-proposal`、`oink/publisher/doc-publisher`；`mirror-check` 改为 `ci/mirror-check`，新增 `ci/cache-warm`；§7 P0 第 3 步指向本文 |
| `docs/learningnotes/` 的 Jenkins 作业与身份清单 | 加三个新身份 |

## 7. 执行顺序、验收、回滚

每一步都是单独授权的外部写入；验收不过，不进下一步。

| # | 步骤 | 验收 |
| --- | --- | --- |
| 1 | 本设计合并 | — |
| 2 | 实现 PR（GitHub，此时 GitHub 仍是权威）：§6 的代码、测试、文档；所有新作业 `enabled: false` | GitHub Actions 全绿；`peer` 渲染逐字节不变的测试通过 |
| 3 | **开启数据中心防火墙**（单独授权）。之前：在 pve0、pve1 上各保存一份 `pve-firewall compile` 输出和 `iptables-save`/`nft list ruleset`；保持一个 pve0 控制台会话（不经网络）。开启后：再导出一次，对比差异只有防火墙网桥和放行规则；从 Mac 打开 PVE 8006、SSH pve0/pve1；抽查每台运行中的客户机的服务端口照常可达 | 所有管理入口和客户机服务不受影响 |
| 4 | `peer-preflight` 检查 VMID 121、IP、NetBox 无冲突；Terraform 只创建 `module.jenkins_pr_agent`、它的防火墙资源和 `ansible_host`（执行位置见待决 O3），AD-9 记录 | plan 只含这些资源；`pct config 121` 与声明一致 |
| 5 | `deploy-jenkins-pr-agent.yml`，`jenkins_agent_install_authorized: true`、`jenkins_agent_activate: false` | §5.1–5.3 全部通过 |
| 6 | controller 改动（AD-11 流程：quiet-down、已验证备份、修改、验证、恢复）：装 Job Restrictions；JCasC 加三个节点；**所有**节点的白名单；三个连接 secret 进 Vault 并下发 | §5.4 通过；CT110 两个节点照常接作业（跑一次 n8n-rental 的只读构建或等下一次正常触发） |
| 7 | `jenkins_agent_activate: true`，三个 agent 连上 | §5.1–5.3 在 agent 在线时重跑通过；§5.5 完成 |
| 8 | 交给迁移设计 P1：放入 Claude token、`oink-bot` token，建 `pr/`、`oink/` 作业 | 按迁移设计 P1 |

**回滚**（任何一步失败）：

- 第 7 步：`jenkins_agent_activate: false` 重跑，停掉三个 agent。
- 第 6 步：用第 6 步之前的已验证备份恢复 controller 配置（AD-11）。
- 第 5、4 步：Terraform 删除 `module.jenkins_pr_agent` 和它的防火墙资源（容器里没有任何需要保留的数据）；从 inventory 去掉；Vault 中的三个 secret 作废。
- 第 3 步：`cluster.fw` 设 `enable: 0`（或 Terraform 删除 `cluster-firewall.tf` 的资源后确认 `enable` 回到 0），`pve-firewall restart`；对比规则与第 3 步之前的导出一致。容器级规则在数据中心关闭时自动失效，所以第 3 步回滚之前必须先停掉第 7 步（否则验证容器在没有第一层的情况下运行）。
- 回滚不影响 CT107、CT110：本设计不改它们的配置，CT110 只在第 6 步多了一条节点白名单，回滚随 controller 备份一起撤回。

## 8. 待决问题

决定后写回本节。

- **O1（已对齐 #379，2026-12-19）**：Gitea 搬迁设计（#379，用户 G1 决定）已把 119 / `192.168.1.119` 给新 Gitea LXC。本文改用 121 / `192.168.1.121`，空闲情况已复核（§2）；`gitea_address` 默认值相应改为 `192.168.1.119`。
- **O2**：开启数据中心防火墙是集群级改动（pve0、pve1 共享 `/etc/pve`）。按 V3 的写法（`policy_in`/`policy_out` 为 `ACCEPT`，不写集群规则），对其他主机和客户机零影响。是否接受这一前提？
- **O3**：新容器的 Terraform 在哪里执行。`AGENTS.md` 说 `terraform/proxmox` 只在 Jenkins controller 上运行（state 在 CT107），AD-1 又说触及 CT107/CT110 的改动从 Mac 运行、Jenkins 拒绝。CT110 首次创建时是在 controller 上做的范围受限的 apply（AD-7）。建议照 CT110 的先例：operator 在 controller 上做只含新资源的 apply，按 AD-9 记录。与 Gitea 搬迁设计（#379）的做法不同，原因是归属不同：Gitea LXC 不在 AD-1 的 `control-plane` 里，由普通的 Jenkins controller 流水线 plan 和 apply；本容器归 `control-plane`，Jenkins 触及它的 plan 必须 fail closed，按 AD-1 由 operator 从 Mac 发起、不经流水线，所以不能照搬 #379。state 仍在 CT107、守卫拒绝别处的 plan，这一点决定了上面的建议是 operator 在 controller 上做受限 apply，而不是在 Mac 上直接跑。
- **O4**：`iac-validate` 的 subuid 段 32768 个够不够；不够就要改 pve0 的 `/etc/subuid` 和容器的原始 `lxc.idmap`（只能 `root@pam`）。
- **O5**：Claude Code CLI 用 OAuth token 时，除 `api.anthropic.com` 外还连不连别的主机；Anthropic 地址段以官方文档为准。§5.5 实测。
- **O6**：为了把凭据放在最小的容器里，D9 的两个 oink 作业改名为 `oink/proposal/doc-proposal`、`oink/publisher/doc-publisher`，`mirror-check` 归到 `ci/`。是否接受这个改名？
- **O7**：第一层入站 SSH 的 `admin` 来源：Mac 是否有固定地址（DHCP 保留）；没有的话只能放行整个 LAN 的 22。
- **O8**：残余风险：PR 代码若在容器内提权到 root，可拿到 Claude token、`oink-bot` token 和三个连接 secret，并经公网 443 外泄；拿不到部署凭据，也碰不到其他内网主机。是否接受？

## 9. 实现记录（2026-12-21，§7 第 2 步的代码部分）

本节记录实现与设计的出入；现场步骤（§7 第 3～8 步）都未执行。

已实现：

- Terraform：`terraform/proxmox/jenkins-pr-agent.tf`（模块、容器级防火墙选项、三个 ipset、规则、`ansible_host`、输出）、`cluster-firewall.tf`，`variables.tf` 新增 `gitea_address`、`pr_agent_admin_sources`、`jenkins_pr_agent_private_networks` 和两个开关；mock provider 测试在 `tests/pr-agent-firewall/`，并入 `validate-terraform.sh`。
- Ansible：`jenkins-agent` role 的 `jenkins_agent_profile`（`peer` / `pr`）、按身份的 `jenkins_agent_public_egress`、`tasks/podman.yml`、Podman 配置和 prune timer 模板；`group_vars/jenkins_pr_agent.yml`；`playbooks/deploy-jenkins-pr-agent.yml`（含 §5.2 的按身份探针和 Podman 证明）。`peer` 的 nftables 渲染与改动前逐字节相同（`tests/ci/fixtures/jenkins-agent-egress-peer.nft`）。
- `ci/agent-jobs.yml`：`agent_hosts` 和七个入口（全部 `enabled: false`），契约测试覆盖身份落点、按阶段凭据和 Job Restrictions 正则；`scripts/jenkins/peer-preflight.py` 加 `--target jenkins-pr-agent`。
- BOM：`pr_agent`（Podman 包名、`debian:12-slim` digest、snapshot 时间戳）；`ci/containers/pr-root/Containerfile`。

与设计的出入：

1. **两个开关代替“Jenkins plan 触及即 fail closed”**：这条检查要写进 `Jenkinsfile`，而 `Jenkinsfile` 正由另一个会话修改，本 PR 不碰。为了合并后下一次 Jenkins plan 不会提议创建 CT121 或开启数据中心防火墙，资源都挂在 `jenkins_pr_agent_enabled`、`cluster_firewall_enabled` 上，默认 `false`；operator 的受限 apply 用 `-var` 打开。**apply 之后要立刻用一个 PR 把对应开关的默认值改成 `true`**，否则下一次 Jenkins plan 会提议删除它们。fail-closed 检查仍是待办。
2. **Anthropic 入站地址段有三个**：官方文档（`https://platform.claude.com/docs/en/api/ip-addresses`，2026-12-21 查）列出 `160.79.104.0/23`、`153.61.224.0/22`、`2607:6bc0::/48`，比 D1 的例子多一个。
3. **Podman 配置不放 `~/.config`**：`iac-validate` 能改名自己家目录里的任何条目，root 拥有也挡不住。改为 `/etc/jenkins-pr/{containers,storage}.conf`，由 agent unit 的 `CONTAINERS_CONF`、`CONTAINERS_STORAGE_CONF` 指定（设了这两个变量，Podman 不再读用户自己的配置）。
4. **限制的是 Podman 二进制，不是 subuid**：没有 subuid 时 Podman 仍会退回单 UID 映射起容器，所以“`iac-review`、`iac-docbot` 起不了容器”靠 `dpkg-statoverride` 把 `/usr/bin/podman` 设为 `root:iac-validate 0750`；它们仍然没有 subuid。
5. **`iac-validate` 的 agent unit 放宽两项**（drop-in，只对它）：`NoNewPrivileges=false`（`newuidmap`/`newgidmap` 是 setuid）、`RestrictAddressFamilies` 加 `AF_NETLINK`。PR 代码因此能执行容器里已有的 setuid 程序；三个身份都不在 sudo 组，verify 会检查。
6. **`cgroups = "disabled"`**：agent unit 是 `Delegate=no`、没有 systemd 用户会话，rootless 容器拿不到 cgroup；资源上限由整个 LXC 兜底，与 V5 的说法一致。

新增待决：

- **O9**：`--network=slirp4netns` 需要容器内有 `/dev/net/tun`。非特权 LXC 默认没有，加设备直通（`dev0: /dev/net/tun`）要 `root@pam`，模块也不支持。默认 `--network=none` 不受影响；verify 里 slirp4netns 的两条探针在现场若失败，要么由用户授权给 CT121 加设备直通，要么需要下载的测试改在容器外跑（Q1 的回退）。
- **O10**：附加镜像库由 root 构建，`iac-validate` 能否读取并按 ID 启动，取决于存储目录的权限；§5.2 已列为证明项，不成立时按该节的回退处理。
