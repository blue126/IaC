# Reconcile 评审：initiative + 来源 → 架构 spine

- 日期：2026-12-18
- 输入：`initiative-openbao-secret-service.md`、`requirements-2026-12-18.md`、`decisions-2026-12-18.md`
- 对照对象：`architecture-openbao-secret-service/architecture-openbao-secret-service.md`
- 方法：逐条核对 R1–R12、Constraints、Done when、Boundaries、Notes（Decision / Assumption / Open question），以及来源里的隐性要求，看是否落入 spine、是否被削弱或矛盾。另核了一处仓库事实：`terraform/proxmox/jenkins.tf` 中 Jenkins CT107 的 `target_node = "pve0"`。

## 已落地（无问题）

R2、R3、R5、R6、R7、R11（日常重启部分）、R12 的三类告警来源；NFR-5（AD-1）、NFR-7（AD-6）、NFR-8（AD-7）、NFR-10 的"secret 不进仓库"（AD-5、AD-15）；TLS 用公网 ACME + 系统信任库（Decision 1）；告警走邮件（Decision 2）；RemoteCC `wsctl`/BWS 不动（Deferred）；Tracer path 全程都有对应 AD；pve0 的 00:00 PBS 作业被禁用这一事实已由 AD-12 处理。

## 未落地或被削弱

### F1 — R9"任一台物理机故障"被收窄成"pve0 故障"（削弱）

- 来源：R9 / NFR-2："任一台物理机故障时，有写明步骤和目标恢复时间的恢复方式"。
- spine：AD-2 只定义 pve0 故障（路径 A）和整机备份不可用（路径 B）。
- 缺口：pve2 故障时，快照、`openbao-probe`、PBS VM249 同时失去，没有恢复步骤和 RTO，告警也会静默（dead-man 已 Deferred）。N100 故障（Hermes 与 tailnet 入口所在）也没有说明。至少应写明"pve2 / N100 故障时 OpenBao 本身不受影响，备份与告警如何恢复、多久恢复"。

### F2 — 路径 B 与"`terraform/proxmox` 只在 Jenkins 运行"冲突（未处理）

- 来源：Constraints（AGENTS.md）：`terraform/proxmox` 只在 Jenkins CT107 上运行，state 在 CT107。
- spine：AD-2 路径 B"用 Terraform 和 Ansible 从零重建"；结构种子把生产 VM 放进 `terraform/proxmox/openbao.tf`。
- 缺口：CT107 本身在 pve0（`terraform/proxmox/jenkins.tf`）。pve0 故障、需要走路径 B 时，Jenkins 和 Terraform state 一起不可用，路径 B 无法按约束执行。spine 没有说明路径 B 的执行入口，也没有把 Jenkins/state 列为恢复前置条件。

### F3 — NFR-6 / NFR-4：根材料仍有明文形态，恢复仍依赖 Mac 上的明文文件（矛盾）

- 来源：NFR-6"根凭据和解封材料……不以明文存放"；NFR-4"故障恢复……不需要从用户电脑上的明文文件取材料"。
- spine：AD-5 离线托管"纸质，或 age 加密文件"；seal key 等放 Ansible Vault。
- 缺口：(a) 纸质副本就是明文存放 seal key / recovery key，和 NFR-6 直接矛盾，至少要把"纸质"去掉或写明为接受的例外；(b) 路径 B 需要解密 Ansible Vault，而 Vault 密码是 Mac 主 checkout 上的明文 `ansible/.vault_pass`，故障恢复因此仍依赖用户电脑上的明文文件。spine 没有说明这是可接受的例外还是要另找存放方式。

### F4 — R1 与 Assumption"第一期覆盖 IaC 基础设施类 secret"没有落地（收窄）

- 来源：R1"集中存储和管理家庭基础设施的 API key、token、密码"；Notes Assumption"第一期只覆盖 IaC 基础设施类 secret 和 Hermes"。
- spine：AD-8 只定义 `kv/services/<svc>/env`，且"`kv/services/` 之外的路径不给服务使用"；bootstrap 材料按 AD-1/AD-5 留在 Ansible Vault。
- 缺口：IaC 基础设施类 secret（如 Terraform provider 凭据、`scripts/get-secrets.sh` 桥接的那批）放在哪个路径、谁读、和"Ansible Vault 是 IaC 凭据的事实源"（AGENTS.md）是什么关系，spine 都没说。实际效果是 R1 被收窄成"只存服务 env"。

### F5 — R4"吊销后旧凭据立即失效"与 INT-1"凭据如何轮换"没有对应机制（缺失）

- 来源：R4、R6（INT-1）。
- spine：AD-15 只规定 secret_id 由 playbook 标签"签发"；AD-9 规定 token TTL 60s、单次使用；secret_id 自动轮换已 Deferred。
- 缺口：服务凭据（secret_id）的吊销和手动轮换由谁、用哪个入口执行没有归属（AD-15 没有"吊销 secret_id"的写入方）；`secret_id_ttl` / `secret_id_num_uses` 未定，泄露的 secret_id 在被手动吊销前一直有效。接入规范要写的"凭据如何轮换"在 spine 里没有可引用的规则。

### F6 — R8"一条只依赖 curl 的命令"被扩成"sh 脚本 + 文件分发"，N100 侧落地路径未定（削弱）

- 来源：R8 / INT-3："一条只依赖 curl 的命令"；Hermes 容器只有 curl；Done when"N100 上不再有该 key 的明文"；Constraints：网关上的安装改动一律先征得同意。
- spine：AD-10 依赖 POSIX sh + curl，并要求所有服务使用 `scripts/openbao-env-fetch.sh`；凭据文件"由服务所有者放置并挂载"。
- 缺口：(a) 没确认 Hermes 容器有可用的 sh，也没说脚本如何进入容器（复制到 N100 即属网关上的改动）；(b) secret_id 如何从"签发 tag"交到 N100 没有定义；(c) 网关授权约束在 spine 里只出现在 DNS 那条 Deferred，没有覆盖 N100 上放置脚本和凭据；(d) Done when"移除 N100 上该 key 的明文"没有落到任何 AD 或 story 种子。

### F7 — 文档与验收类要求未进结构种子（缺失）

- 来源：Decision 4"另写一份中文设计文档放在 `docs/architecture/`"；Done when"三类告警各实测触发一次"；decisions"授权边界"（新建 VM、apply、部署、证书签发、网关改动各需单独授权）。
- spine：结构种子只有 `docs/guides/openbao-client-onboarding.md` 和 `docs/guides/openbao-operations.md`；AD-13 没有告警实测要求；AD-6 让 lego 在 VM 上自动签发证书。
- 缺口：`docs/architecture/` 下的中文设计文档不在种子里；告警的实测验收没有任何落点；"证书签发需单独授权"在 spine 里没体现（首签至少应是需授权的一步）。

### F8 — 隐性边界被悄悄改动（削弱）

- NFR-1"运行不依赖任何外部云服务"：告警经 Resend（云服务）发出。initiative 只把 ACME 续期记为已接受的外部依赖，spine 把 Resend 列进 Stack，但没有像 ACME 一样记为已接受的例外。
- Assumption"RTO / RPO 各 1 小时以内"：AD-2 把它写成硬规则，没有保留 [ASSUMPTION] 标记，也没注明待用户确认。
- Open question"生产实例放在哪台 VM，等 WILL-29 结果"：spine 已定 pve0、新建 `openbao.tf`、OpenBao 2.7.4 + Raft，而测试床是 2.6.2 + file 存储；"架构不受影响"的说法对"复用测试床"这一选项并不成立（需要换存储后端）。
- spine frontmatter `sources` 漏了 `requirements-2026-12-18.md`。

## 次要观察（不计入上表）

- AD-9 用 CIDR 绑定，但 Hermes 与 tailnet 客户端源地址同为 192.168.1.1，已在 Deferred 中记录为待用户确认的风险；R3 由 AppRole 凭据隔离保证，不受影响。
- AD-12 让 PBS 每日作业覆盖生产 VM，但 PBS 作业失败不在告警范围（R12 只要求"备份失败"告警，快照拉取已覆盖，可接受）。
