# Rubric 评审：state 放置更新（2026-12-16）

- 日期：2026-12-16
- 评审对象：`docs/architecture/ci-only-execution-architecture.md` 工作区版本（`updated: 2026-12-16`），只看 state 放置相关改动：Design Paradigm、AD-1、AD-2、AD-4 及其表格、AD-5、AD-16、Open Questions、Deferred、Verified Facts
- 对照：自托管 state backend 研究（scratchpad `research.md`，即 `research-self-hosted-terraform-state-backend.md`）、`initiative-ci-only-execution.md`、`terraform/proxmox/versions.tf`、`terraform/oci/versions.tf`、`Jenkinsfile`、`origin/main:Jenkinsfile-peer`（PR #358 之后）、`scripts/refresh-terraform-state.sh`、`scripts/backup-oci-state.sh`、`ansible/inventory/terraform.yml`、`ci/toolchain-bom.yml`
- 用户 2026-12-16 的决定（HCP 停用、过渡期单写者本地 state、目标为 N100 上的 `pg`、proxmox 先上 `pg` 再换 CT110、oci 先上 `pg`（Mac 仍写）再交 Jenkins、Mac 用 `tf_reader` 预览且受 T2 约束）视为已定，不再讨论
- 只读评审：除本文件外没有改动任何文件

## 结论

**方向正确，需要修订后再作为下层的绑定基线。** 过渡期规则和现有代码一致：两个 `versions.tf` 的 local backend 和 guard、`Jenkinsfile` 在 controller 上跑 proxmox、`Jenkinsfile-peer`（#358）在 `backend "local"` 时拒绝运行，都和 AD-4 吻合。问题集中在三处：oci “上了 `pg` 但 Mac 仍是写者”这一阶段和凭据规则自相矛盾；`pg` root 目录里的 state 副本和 inventory 读取路径没有定；backend 的恢复和宕机流程定得不够，会把旧 serial 当成最新。

| # | 问题 | AD | 严重度 |
|---|---|---|---|
| F1 | oci 在 `pg` 上由 Mac 写的阶段，与“目标写者是 Jenkins、Mac 只用 `tf_reader`、写角色在 Jenkins Credentials、Vault 副本只用于 AD-9”矛盾 | AD-4、AD-5、AD-16、AD-2 | 高 |
| F2 | 宕机恢复用“history 或 dump 里的最新 serial”：history 在宕机的库里，dump 频率未定，可能恢复到旧 serial；没有恢复演练；宕机时由谁写也没定 | AD-16、AD-9 | 高 |
| F3 | 迁移后 root 目录里的 `terraform.tfstate`（迁移前原件和 inventory 副本）会被 `init` 当作待迁移 state；guard 的替代没定，preflight 只约束 Jenkins；inventory 是直接读 `pg` 还是读副本没定 | AD-4、AD-7、AD-16 | 中高 |
| F4 | 路由器上的 Docker 端口发布可能暴露到 WAN；`verify-full` 绑定主机名，iStoreOS → RouterOS 业务 VM 的搬迁流程没写 | AD-16 | 中 |
| F5 | `pg_hba` 永久放行 CT107；CT110 做 inventory 刷新用哪个角色、凭据放哪里未定 | AD-16、AD-5 | 中 |
| F6 | 迁移门槛里的版本对齐只写在 Open Questions；AD-6 的 `force-unlock` 维护模式在 `pg` 上不成立 | AD-4、AD-6、AD-10 | 低中 |

## 发现

### F1. oci 的“`pg` + Mac 写者”阶段与凭据规则矛盾（高）

**脊柱原文**

- AD-4：“Target: both roots use the official `pg` backend on the AD-16 host, one database per root, with Jenkins holding the writer role and the Mac the read-only `tf_reader` role.”
- AD-4 表格 oci 一行：“The Mac until CT110 takes over, then Jenkins on CT110”。
- AD-5：“Once a root is on `pg`, the Mac reads its state with `tf_reader`, so the no-write rule becomes a database permission for state; the writer role's Vault copy serves AD-9 recovery only.”
- AD-16：“Each root has one writer role, held in Jenkins Credentials with a recovery copy in Ansible Vault”。

**问题**

用户决定 oci 先上 `pg`、Mac 仍是写者。这一阶段 Mac 每次 apply 都要用 `tf_writer_oci`，是常规写入，不是 AD-9 恢复。按 AD-5，Mac 只能用 `tf_reader`，写角色的 Vault 副本只能用于 AD-9，那么这一阶段要么每次 apply 都算 AD-9 事件，要么违反 AD-5。按 AD-16，写角色在 Jenkins Credentials，而这一阶段 Jenkins 并不写 oci。下层实现者会各按一种理解去做：一个把写角色只放进 Jenkins，Mac 无法 apply；另一个让 Mac 常驻写角色，交接给 Jenkins 后也不收回，结果出现两个写者。

交接时写者唯一性也没有技术手段保证：同一个写角色密码 Mac 和 Jenkins 都有。`pg` 的锁能防止并发写坏 state，但 AD-4 的“一个写者”是权限归属，靠的是谁持有凭据。

**修复**

在 AD-4 里把 oci 写成三个阶段：local（Mac）→ `pg`（Mac 用 `tf_writer_oci` 常规写）→ `pg`（Jenkins 写）。在 AD-5 和 AD-16 加一句：“`pg` 上由 Mac 写的 root，其写角色在 Ansible Vault 中常规使用；写者改为 Jenkins 时轮换该角色密码，新密码进 Jenkins Credentials，Vault 只留恢复副本，轮换按 AD-9 格式记录。”把 AD-4 的 “Target … the Mac the read-only `tf_reader` role” 改成“写者为 Jenkins 之后”。

### F2. 宕机恢复可能退回旧 serial，且没有演练（高）

**脊柱原文**

- AD-16：“A trigger copies every serial into a history table, and `pg_dump` copies leave the gateway for a PBS-covered host.”
- AD-16：“A backend outage falls under AD-9: the operator restores the latest serial from history or dump into a local single-writer state, records it, and migrates back once the backend is repaired.”

**问题**

1. history 表和 `states` 在同一个库里。backend 宕机时 history 也读不到，实际能用的只有 dump。dump 的频率、目标主机都没定（“a PBS-covered host”）。如果 dump 是每天一次，当天的 apply 就不在里面。从 dump 里拿到的“最新 serial”可能比真实的旧，对它 apply 正是 AD-4 自己警告的分叉：重复创建、回滚变更、删除 guest。
2. 迁移到 `pg` 后，`Jenkinsfile` 在 CT107 上按 serial 保存副本（Apply 阶段的 `backups/terraform.tfstate.serial-*`）和 `backup-oci-state.sh` 都会失效，AD-5 又要求 Jenkins 上的 state 备份随构建删除。backend 之外不再有每次 apply 的副本。
3. “into a local single-writer state” 没说写者在哪台机器。proxmox 的写者那时是 CT110，而 `Jenkinsfile-peer`（#358）见到 `backend "local"` 就拒绝运行，所以实际只能在 Mac 上按 AD-9 写，但脊柱没有写明。
4. AD-11 要求 Jenkins 备份有恢复演练，state backend 却没有任何恢复演练或可恢复性证明。T3 只测触发器，不测 dump 恢复。

**修复**

在 AD-16 里规定：
- 每次 apply 后的 serial 必须离开网关，可以由流水线在 apply 后触发 dump，或者用触发器把 history 异地复制；不能只靠每日 dump。
- 每次 apply 把 `serial`、`lineage` 和 state 的 SHA-256 记进构建记录，Mac 写 oci 时记进 AD-9 日志。恢复时只有备份的 serial 等于记录的最后一次 serial 才能 apply，否则只读等待。
- 指定宕机期间每个 root 的临时写者（例如“Mac，按 AD-9”）。
- 增加定期恢复演练：dump 恢复到隔离实例后，`state pull` 的 serial 和 lineage 与记录一致。

### F3. root 目录里的 state 文件、guard 替代和 inventory 读取路径没定（中高）

**脊柱原文**

- AD-4：“Interim: … the other side reads copies only through `scripts/refresh-terraform-state.sh`, and a guard output fails any plan where the state file is absent.”
- AD-4：“A rollback after any apply on `pg` pulls state from `pg`, never from the pre-migration file.”
- AD-4：“Jenkins preflight asserts the backend type, database, and state lineage this table expects, and refuses any other root.”
- AD-16：“`tf_reader` has SELECT only and serves the Mac and inventory refresh.”

**问题**

1. 仓库已经踩过这个坑。`Jenkinsfile` 第 207–209 行注释写着：带 `-reconfigure` 时，init 会提出把目录里 inventory 用的 `terraform.tfstate` 副本迁移进 backend。迁移到 `pg` 后，两类文件都会留在 root 目录：迁移前的原件（oci 在 Mac 主 checkout 里）和 `refresh-terraform-state.sh` 写的副本。只要再 init 一次新 backend，比如删掉 `.terraform`、换机器或在 AD-9 恢复时 `-migrate-state`，Terraform 就会提出用这份旧文件覆盖 `pg`。oci 由 Mac 写的阶段，Mac 持有写角色，这样的覆盖会真的发生。脊柱只说回退时不要用迁移前的文件，没有要求把它移出 root 目录。
2. 两个 `state_host_guard` 的条件都是 `fileexists(...terraform.tfstate)`。迁移后这个条件失去意义；如果旧文件还在，它反而会通过。脊柱没有说用什么替代 guard。preflight 只约束 Jenkins，而 oci 的写者在一段时间里是 Mac。连接串来自共享的环境变量 `PG_CONN_STR`，Mac 上指错库的唯一防线是角色只能连自己的库，而 `tf_reader` 两个库都能读。
3. `ansible/inventory/terraform.yml` 用 `cloud.terraform.terraform_provider`，只有 `project_path`，没有 `state_file`。root 改成 `pg` 后，插件在该目录执行 `terraform show` 会经 backend 读 `pg`，不再读副本。也就是说，每次 Ansible 运行（Mac 的 `--check --diff`、Jenkins 的 deploy）都需要 `PG_CONN_STR` 和 `tf_reader`，`refresh-terraform-state.sh` 的副本反而成了 F3.1 里的隐患。脊柱没有在“直接读 `pg`”和“读副本”之间做选择。

**修复**

在 AD-4 里写明：
- root 迁移后，root 目录里不得存在 `terraform.tfstate`。迁移前的原件改名移到 `backups/`，inventory 改为直接读 `pg`，或者通过 `state_file` 读放在 root 目录之外的副本，两者选一个写进 AD-7。
- guard 反转为“root 目录里存在 `terraform.tfstate` 时失败”，并核对 backend 的数据库名或 lineage。
- 同样的 preflight 适用于 root 的每个写者，Mac 写 oci 期间也要跑。

### F4. 路由器上的暴露面与搬迁（中）

**脊柱原文**

- AD-16：“The `pg` backend runs on the N100 gateway and belongs to no Terraform root: today as a Docker container on iStoreOS, and after the gateway's RouterOS migration inside its business Docker VM.”
- AD-16：“clients connect with `sslmode=verify-full`.”

**问题**

1. 在 OpenWrt 系系统上，Docker 的 `-p 5432:5432` 会自行插入 iptables 规则，可能绕过 fw3/fw4 的 WAN 区域策略，把端口暴露到 WAN。`pg_hba` 能挡住认证，挡不住扫描和 Postgres 自身的漏洞。
2. `verify-full` 要求证书名和连接主机名一致。如果客户端用 IP 连接，搬到业务 VM 后 IP 一变，所有 `PG_CONN_STR`、`pg_hba`、证书和 CT110 的 nftables 规则都要一起改。搬迁本身也是一次 state 迁移（冻结、dump、恢复、核对 serial），但脊柱只用一个从句带过。

**修复**

在 AD-16 加上：
- 容器只发布在网关的 LAN 地址上，例如 `-p <LAN_IP>:5432:5432`，并加一条从 WAN 侧验证端口不可达的检查。
- 客户端用一个稳定的内部 DNS 名连接，证书签发给这个名字。
- 搬到业务 VM 时，持有 `iac-global` 锁并冻结 Mac 上的写，dump、恢复，核对每个库的 serial 和 lineage，再更新 DNS，全程按 AD-9 记录。

### F5. `pg_hba` 放行范围与 CT110 的读角色（中）

**脊柱原文**

- AD-16：“`pg_hba` admits only CT107, CT110, and the Mac, over `hostssl` with `scram-sha-256`”。
- AD-16：“`tf_reader` has SELECT only and serves the Mac and inventory refresh.”

**问题**

CT107 只在 proxmox 迁移那一次需要连 `pg`，因为迁移要在当前写者上做。迁移后 Terraform 在 CT110 上运行。CT107 集中了所有凭据（AD-5 accepted risk），研究 R2 也正是因此不让 backend 放在 CT107 上。脊柱却永久放行 CT107。另外，Jenkins 的 inventory 刷新在 CT110 上跑（`Jenkinsfile-peer` 的 Refresh Inventory 阶段）。脊柱说刷新用 `tf_reader`，又说 Jenkins Credentials 里只有写角色，所以 `tf_reader` 是否进 Jenkins Credentials、绑定在哪个阶段都没定；若 inventory 直接读 `pg`（F3.3），deploy 阶段也要用它。

**修复**

把 `pg_hba` 写成“CT107 只在 proxmox 迁移完成前放行，之后删除”。明确 CT110 在 Terraform 事务内用该 root 的写角色读 state，或者把 `tf_reader` 作为单独的 Jenkins 凭据，只在 inventory 和 deploy 阶段绑定。两者选一个。

### F6. 迁移门槛与维护模式（低中）

**脊柱原文**

- Open Questions：“Align them before the migration, which needs 1.16 or later.”
- AD-6：“Maintenance exposes separate allow-listed modes: … `force-unlock`; …”
- AD-4：“`force-unlock` applies only to the Terraform state lock; on `pg` a stuck lock is released by ending the session that holds it.”

**问题**

BOM 钉的是 1.14.4（`ci/toolchain-bom.yml` 第 871–873 行），AD-10 要求流水线版本不符时失败；迁移又必须用 1.16 或更高。这是迁移的硬前提，却只写在 Open Questions 里。另外，`pg` backend 不支持 `force-unlock`，AD-6 的 `force-unlock` 维护模式在 `pg` 上没有对应操作。

**修复**

在 AD-4 的迁移条件里加上“BOM 已升到 ≥1.16，且与写者实际版本一致”。把 AD-6 的该模式改为“`pg` 上终止持锁会话（`pg_terminate_backend`，由该 root 的写角色执行）”。

## 通过的检查

- **与仓库一致：** 过渡期的两个 local backend、guard output、`Jenkinsfile` 的 `agent any` 加 controller 上的 per-serial 副本、`Jenkinsfile-peer`（#358）的 `backend "local"` 拒绝、`refresh-terraform-state.sh` 的 SSH 读取和 `backup-oci-state.sh`，都与 AD-4 的过渡期描述相符。“CT110 never reaches CT107's state file over SSH or NFS”也与 `Jenkinsfile-peer` 在 Terraform 之前就拒绝一致。但 `refresh-terraform-state.sh` 仍保留 SSH 回退，迁移 PR 必须把它删掉。
- **技术选型是现行的：** `pg` backend 随 1.17.1 发布；会话级 advisory lock 在断线时释放；`-migrate-state` 要求 1.16 及以上，研究依据 #38181。
- **Deferred：** S3 备选、HCP 回归、远程执行三项都不会让两个单元分叉。R3（独立 root 还是放进 proxmox）已被“不属于任何 root”取代，AD-16 写清楚了。
- **AD-1：** backend 归 `control-plane`，执行映射对未列出的 playbook 失败关闭，所以 backend playbook 的具体名字可以留给下层。

## 范围外，顺带记录

- `initiative-ci-only-execution.md` 的 R6 和 Constraints 还写着 HCP workspace 和“没有本地 state”，与新的 AD-4 冲突，需要更新票据。
- 脊柱 AD-10 写的是 ansible-core 2.19.15，`ci/toolchain-bom.yml` 是 2.19.12。
