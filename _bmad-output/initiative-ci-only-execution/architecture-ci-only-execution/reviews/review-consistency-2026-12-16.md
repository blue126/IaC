# 一致性评审：state 放置更新（2026-12-16）

- **对象：** `docs/architecture/ci-only-execution-architecture.md`（AD-4、AD-5、AD-16 及相关改动，diff 见本次更新）
- **方法：** 在下一层构造成对单元，每个单元逐字遵守全部 AD，但组合后不兼容或不安全。每个漏洞给出 AD 原文和收紧后的规则。
- **不重新讨论的用户决定：** 过渡期每个 root 一个写者、local state；目标是 N100 网关上的官方 `pg` backend，不属于任何 root；proxmox 写者在上 `pg` 之后才迁到 CT110；oci 先上 `pg`（Mac 写），再交给 Jenkins；Mac 预览在 `pg` 之后用 `tf_reader`，以 T2 为前提。
- **依据：** `origin/main:Jenkinsfile-peer`、`Jenkinsfile`、`scripts/refresh-terraform-state.sh`、`scripts/backup-oci-state.sh`、`ansible/inventory/terraform.yml`、`terraform/{proxmox,oci}/versions.tf`、`cloud.terraform` 的 `terraform_provider.py`（第 14、30、187–203 行）、backend 研究 R4/R5/T1–T4。

## 结论

更新把"一个写者"从文件位置改成了凭据持有，但多数单元仍按文件或 backend 类型来判断写者，所以在迁移窗口、交接和恢复这三个时刻，严格守规的单元会组合出第二个写者、空 state 的 plan，或绕过已批准的 inventory 快照。

## 发现（按严重度）

### C1 迁移提交没有执行通道，合并即可对空 `pg` 跑 plan【critical】

**单元对：** 迁移 PR（`versions.tf` 改为 `backend "pg" {}`，按研究 R4 第 2 步删除 `state_host_guard`）× 过渡期的控制器 `Jenkinsfile`（proxmox 的当前写者）。

- 迁移必须"在当前写者上"用新的 `versions.tf` 执行 `init -migrate-state`。控制器的写者就是 `Jenkinsfile`，它只跑 `origin/main`，所以只能先合并再迁移。
- 合并后 push 触发控制器流水线：`terraform init -input=false`（`Jenkinsfile:210`）连到 `pg`。数据库还是空的，guard 已删，plan 就是"创建全部 guest"。唯一挡住它的是一次人工审批。
- AD-4 写了"Jenkins preflight asserts the backend type, database, and state lineage"，但这只是 peer 流水线的目标行为。控制器 `Jenkinsfile` 没有 preflight，没有 `iac-global`（只有 `disableConcurrentBuilds()`），而在整个迁移窗口里它恰恰是写者。
- 迁移不属于 AD-6 的任何维护模式，也不能明确算作 AD-1 的 `control-plane`（那里只写了"the AD-16 state backend"，没说 root 迁入它）。

**AD 原文：** AD-4 "It migrates once, on its current writer, with `terraform init -migrate-state` under Terraform 1.16 or later, `terraform/oci` first, and the migration is recorded in AD-9 format." 以及 "Jenkins preflight asserts the backend type, database, and state lineage this table expects, and refuses any other root."

**收紧规则：**
1. backend 迁移是一个具名的 `control-plane` 事件，按 AD-9 记录，顺序固定：关闭该 root 的 push 触发器（Entry cutover）→ 按 serial 备份 → 运维者在写者主机上，从**记录下来的 PR head SHA** 执行 `init -migrate-state` → `state pull` 的 lineage 和 serial 与备份一致 → 再合并 → 再打开触发器。
2. 仓库保存每个 root 预期的 lineage（例如 `ci/state-roots.yml`）。**当前写者所在的每一条流水线**，包括过渡期的控制器 `Jenkinsfile`，在 plan 之前先断言：backend 类型、数据库、lineage 与该文件一致，并且 serial 不小于上一次记录的值。空数据库没有 lineage，直接拒绝。
3. 被删掉的 `state_host_guard` 在同一提交里由第 2 条的 preflight 取代，不能空窗。

### H1 peer 的 Backend 闸门按 backend 类型开放，而不是按写者表开放【high】

**单元对：** `Jenkinsfile-peer` 第 5 阶段（`grep -q 'backend "local"'`，找不到就放行）× AD-4 表"proxmox 先上 `pg`，写者之后才换到 CT110"。

- 迁移提交合并的那一刻，peer 在同一个 SHA 上就被允许在 CT110 跑 Terraform，而表里的写者仍是 CT107。
- 两条流水线用的是同一个 Jenkins 里的同一个写者凭据，而且控制器流水线不拿 `iac-global`，两者之间没有互斥。`pg` advisory lock 只串行化单次 apply，不保护"plan → 审批 → apply → inventory → Ansible"这一整段。现在 peer 能避开这个问题，只是因为 `ci/agent-jobs.yml` 里它被禁用；AD 本身没有任何约束。

**AD 原文：** AD-4 "`terraform/proxmox` changes its writer to CT110 only after it is on `pg`, so its state moves once; until then Terraform for it runs on the controller"。

**收紧规则：** AD-4 表做成机器可读的文件（root → 阶段 → 写者节点/身份）。每条流水线断言自己就是该 root 在该 SHA 下的写者，否则在绑定凭据前拒绝；peer 的 Backend 阶段改为检查这个文件，不再 grep backend 类型。交接时把写者角色的密码轮换一次，新密码只放进新写者能用的凭据作用域，旧写者流水线在同一次提交里对该 root 失效。

### H2 inventory 插件没有 `state_file`，上 `pg` 后会绕过已批准的快照【high】

**单元对：** `ansible/inventory/terraform.yml`（只有 `project_path: ../terraform/proxmox`）× `refresh-terraform-state.sh` 目标形态（`tf_reader` 拉取写成 `terraform/proxmox/terraform.tfstate`）× AD-7 的 inventory 摘要审批。

- `cloud.terraform` 在没有 `state_file` 时，在 `project_path` 里执行 `terraform show -json`，读的是**已配置的 backend**，不是目录里的文件。所以控制器今天实际读的是 CT107 上的活 state，刷新出来的副本根本没用上。
- 上 `pg` 后，Ansible 阶段会在 `.terraform` 已配置为 `pg` 的目录里查询 `pg`。AD-5 不允许在这个阶段绑定任何 Terraform 凭据（peer 的 Ansible 阶段只绑 Vault 和 SSH），所以要么连接失败，要么在 Mac 上用 shell 里现成的 `PG*` 变量读到活 state。后一种情况下，审批过的快照摘要和 Ansible 实际用的 inventory 不是同一份。
- AD-16 说 `tf_reader` "serves ... inventory refresh"，但 AD-5 没把 `tf_reader` 列为 CT110 上的凭据，也没规定它的绑定范围。

**AD 原文：** AD-7 "records a digest of the inventory snapshot ... An authorized approver then approves that exact Ansible digest"；AD-16 "`tf_reader` has SELECT only and serves the Mac and inventory refresh"。

**收紧规则：** inventory 用 `state_file:` 显式指向一个快照路径，这个路径不在任何 Terraform root 目录里（例如 `ansible/inventory/.state/proxmox.tfstate`）。刷新脚本用 `tf_reader` 执行 `state pull`，原子写入该路径；AD-7 的摘要就是这个文件的摘要；Ansible 阶段不得读取任何 backend。AD-5 增加一条：`tf_reader` 是 CT110 上 `iac-deploy` 的一个凭据，只在刷新步骤里绑定。

### H3 写者角色拥有表，能关掉历史触发器；而且"history 里的最新 serial"比当前少一版【high】

**单元对：** 写者执行 `init -migrate-state`（未设 `PG_SKIP_*`，由它建 schema 和表）× AD-16 的历史触发器 × AD-9 的"从 history 恢复最新 serial"。

- 由写者首次 init 建表，写者就成了 `states` 的属主，可以 `ALTER TABLE ... DISABLE TRIGGER`，在 history 表也归它的情况下还能 `TRUNCATE`。AD-16 自己说要防的就是"an executor or builder rewriting state directly"和"state loss without history"。
- 研究里设计的是 `BEFORE UPDATE` 触发器，写入的是旧行。这样 history 的最大 serial 永远等于当前值减一，首次插入（迁移）也不会进 history；研究 R4 第 4 步却要求"历史表里有第一行"，两者自相矛盾。数据库丢失时，"restore the latest serial from history"会少掉最后一次 apply，然后 plan 会去重建这次 apply 改过的东西。

**AD 原文：** AD-16 "A trigger copies every serial into a history table" 以及 "the operator restores the latest serial from history or dump"。

**收紧规则：** schema、`states`、history 表和触发器都由运维者的 admin 角色通过 Ansible 预先创建并持有。写者角色只拿 `states` 上的 SELECT/INSERT/UPDATE 和序列的 USAGE，没有 DELETE，也没有 history 的任何权限；写者和 `tf_reader` 都设置 `PG_SKIP_SCHEMA_CREATION/TABLE/INDEX`。触发器改为 `AFTER INSERT OR UPDATE`，复制**新行**（用 `SECURITY DEFINER`）。T3 增加断言：history 的最大 serial 等于 `states` 当前的 serial，并且写者角色执行 `DISABLE TRIGGER` 会失败。

### H4 oci 的"Mac 写者 + `pg`"阶段和 AD-5/AD-16 的凭据放置矛盾；Vault 副本让"数据库权限"落空【high】

**单元对：** oci 第一阶段（上 `pg`，Mac 仍是写者）× AD-16"writer role held in Jenkins Credentials"× AD-5"once a root is on `pg`, the Mac reads its state with `tf_reader` ... the writer role's Vault copy serves AD-9 recovery only"。

- 照字面读，Mac 在这一阶段的每一次 oci apply 都只能算 AD-9 恢复，或者用的是一个在 Jenkins 里、Jenkins 却还不该用的凭据。
- 写者的恢复副本放在 IaC Vault 里，而 Mac 上的 `ansible/.vault_pass` 会自动解密它，`get-secrets.sh` 又会把 Vault 导出成 `*.auto.tfvars`。所以"no-write rule becomes a database permission"在 Mac 上不成立：任何 worktree 里的 agent 都能拿到写者角色。

**AD 原文：** AD-5 "Once a root is on `pg`, the Mac reads its state with `tf_reader`, so the no-write rule becomes a database permission for state; the writer role's Vault copy serves AD-9 recovery only." 以及 AD-16 "Each root has one writer role, held in Jenkins Credentials with a recovery copy in Ansible Vault"。

**收紧规则：** 按 root 和阶段写清写者凭据放在哪：`tf_writer_oci` 在"`pg` + Mac 写者"阶段放在 Mac 上一个专用位置，不进 IaC Vault；交给 Jenkins 时轮换密码，只存进 Jenkins Credentials，并删除 Mac 上的副本。恢复副本用单独的 vault-id，口令不落盘（`.vault_pass` 解不开）；`get-secrets.sh` 永远不导出任何 `pg` 写者凭据。"数据库权限"这句话改为只对交接之后的 root 成立。

### M1 `pg` 宕机恢复：proxmox 的本地 state 无处可放，也没有隔离旧写者【medium】

**单元对：** AD-16/AD-9 的宕机恢复（"restore into a local single-writer state ... migrates back"）× CT110 上的 peer（开头 `find . -delete` 清空工作区，收尾删除 `terraform/proxmox/terraform.tfstate` 并证明它不存在）× AD-4 preflight（拒绝非 `pg` backend）。

- 写者在 CT110 时，本地 state 放不进 Jenkins：每次构建都会把它清掉，preflight 也会拒绝。实际只能在 Mac 上恢复，但 AD 没有写明位置和身份。
- 恢复期间没有任何步骤阻止原写者：如果 backend 只是短暂中断、又自己恢复了，CT110 上排队的构建会接着写 `pg`，和 Mac 上的本地副本形成两个写者。迁回时 `-migrate-state` 碰上非空目标会要求覆盖，AD 没规定按什么比较。
- 同类问题：`pg` 上的 `force-unlock` 等于执行 `pg_terminate_backend`，这是对网关上服务的操作。AD-6 把它列为 Jenkins 维护模式，AD-16 却说网关上的任何改动都要用户明确授权，没有说明它属于哪一边。写者角色只能结束自己角色的会话。

**AD 原文：** AD-16 "A backend outage falls under AD-9: the operator restores the latest serial from history or dump into a local single-writer state, records it, and migrates back once the backend is repaired." 以及 AD-4 "on `pg` a stuck lock is released by ending the session that holds it"。

**收紧规则：** 恢复固定在 Mac 主 checkout 的一个指定路径上执行。第一步隔离旧写者：关闭该 root 的触发器，并对写者角色执行 `ALTER ROLE ... NOLOGIN`（backend 可达时）。迁回前要求 lineage 相同且本地 serial 大于 `pg` serial，然后才 `-force-copy`，最后恢复 LOGIN 并重新打开触发器。`force-unlock` 在 `pg` 上定为 AD-6 维护模式，参数是锁所在的数据库，只能结束写者角色自己的会话；不需要更高权限，因此不算网关改动。凡是需要 superuser 的情形，都算 `control-plane` 网关操作。

### M2 回滚迁移的"正向 revert"会走普通通道【medium】

**单元对：** AD-6 "Rollback is a forward revert commit" × 迁移提交。

- revert 迁移提交会把 backend 改回 local，并恢复旧 guard，而 main 通道会把它当作普通的 proxmox 或 oci 变更来选中。guard 能挡住 plan，但迁移后若已有 apply，研究 R5 明确禁止退回旧文件。AD-6 并没有阻止这次 revert 经普通通道合并，或者让它进入 `shared` 类。

**AD 原文：** AD-6 "Rollback is a forward revert commit." 以及 AD-4 "A rollback after any apply on `pg` pulls state from `pg`, never from the pre-migration file."

**收紧规则：** 执行映射把 `terraform/*/versions.tf` 里的 backend 块和 state guard 归为 `control-plane`。CI 拒绝任何改变 backend 类型的提交，除非该提交引用了一条已记录的迁移或回退事件；main 通道遇到这类提交一律拒绝。

### L1 `backup-oci-state.sh` 和刷新脚本在 `pg` 之后没有退役规则【low】

- `backup-oci-state.sh` 复制 `terraform/oci/terraform.tfstate` 里现有的任何文件，并按 serial 命名放到 CT107 上。迁移后，那个路径上如果出现刷新副本或旧文件，就会产生和 `pg` history 同 serial、内容却不同的副本，干扰 AD-9 判断"最新"是哪一份。刷新脚本的 `ALL_WORKSPACES=(proxmox oci)` 和 CT107 SSH 路径也会在迁移后失效。AGENTS.md 仍要求每次 apply 后运行这个备份脚本。
- **AD 原文：** AD-4 "Interim: ... the other side reads copies only through `scripts/refresh-terraform-state.sh`"（目标阶段没有对应的规则）。
- **收紧规则：** 迁移提交同时退役 `backup-oci-state.sh`，或者让它在 backend 不是 local 时拒绝运行，并在同一提交里更新 AGENTS.md。刷新脚本按 root 读取写者表：local 阶段复制文件，`pg` 阶段用 `tf_reader` 拉取，写入 H2 规定的快照路径。

### L2 `pg_hba` 和角色范围比需要的宽【low】

- 写者换到 CT110 之后，CT107 仍在 `pg_hba` 里；`tf_reader` 是一个能读两个数据库的集群级角色，而 state 里本来就有敏感值。`pg_hba` 只按 IP 判断，区分不了 `iac-apps` 和 `iac-deploy`，只能依赖 AD-10 的 nftables。
- **AD 原文：** AD-16 "`pg_hba` admits only CT107, CT110, and the Mac"。
- **收紧规则：** 控制器上最后一个写者完成交接后，把 CT107 从 `pg_hba` 移除；`tf_reader` 只授予需要读取的数据库的 CONNECT 权限；把"CT110 上 `iac-apps` 被 nftables 拒绝访问 backend 端口"加入 AD-10 的拒绝用例证明。

## 未发现问题的方面

- `iac-global` 和 `pg` advisory lock 是两层，不冲突：读者用 `-lock=false`，每个 root 用独立数据库，避开了全局锁 `-1`。
- 每个 root 只迁移一次、oci 先迁，这个顺序本身是一致的；问题只出在执行通道和闸门上（C1、H1）。
