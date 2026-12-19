---
title: 'technical research: 自托管共享 Terraform state backend'
type: 'technical'
topic: '自托管共享 Terraform state backend'
decision: '为 terraform/proxmox 与 terraform/oci 选自托管、带锁、Jenkins 与 Mac 共用的 state backend，替代 HCP Terraform'
source: 'native run'
status: complete
preset: 'standard'
validation: 'normal'
created: '2026-12-16'
updated: '2026-12-16'
claims_verified: 15
claims_unverified: 7
---

# technical research: 自托管共享 Terraform state backend

**这份研究服务的决策：** 给 `terraform/proxmox` 和 `terraform/oci` 选一个自托管、带锁、Jenkins 与 Mac 共用的 state backend，长期替代 HCP Terraform（2026-12-09 已停用）。

**形态：** select（在候选中选型）。核查日期统一为 2026-12-16。只读调研：没有改动任何基础设施、state、backend、Jenkins 或 vault。

## 执行摘要

**推荐：官方 `pg` backend，配一台专用的小 LXC 跑 PostgreSQL。** 每个 root 一个数据库，用 TLS `verify-full` 连接，Jenkins 用写角色、Mac 用只读角色；另加一张由触发器填写的历史表，再配合 `pg_dump` 和 PBS，按 serial 留副本。

**用户决定（2026-12-16）：采用 `pg`。** 用户曾考虑把 Gitea 换成 GitLab 时顺带用 GitLab 托管 state，复议后仍选 `pg`；GitLab 没有再做深入调研。

**备选：S3 兼容存储加 `use_lockfile`，存储端用 SeaweedFS 或 versitygw。** 前提是验收测试证明条件写确实生效。

决定结论的三点发现：

1. **锁的可靠性决定了排序。** `pg` 的锁是 Postgres 原生的会话级 advisory lock，客户端断线时自动释放，所以不会留下跨进程的陈旧锁 [15][16]。
   - S3 的 `use_lockfile` 靠条件 PUT（`If-None-Match: *`）实现。如果服务端忽略这个头，第二次 PUT 会照样成功，Terraform 不会察觉，两个写者都以为拿到了锁 [3]（由代码推断，置信度中，待 T5 实测）。
   - Garage 的 PutObject 根本没实现这个头 [6]。HashiCorp 对 S3 兼容存储也只承诺"尽力支持"[1]。
   - 自 1.11.2 起，S3 兼容存储上还有一个 checksum 回归，至今未修 [4]。
2. **候选名单被大幅压缩。**
   - MinIO 社区版已归档，不再维护 [11][12]。
   - OTF 已停滞约 5 个月，也没有接手的 fork [27]。
   - Terrakube 的"仅存 state、不执行"模式在组织和项目层级还只在 beta 里 [25]，部署还需要 API、executor、Dex、SQL 数据库和对象存储，多副本时还要 Redis [26]。
   - GitLab 起步就要 8 GB 内存 [29]。
   - 这些平台类方案都会引入第二个执行面，和 spine 规定的"Jenkins 是唯一执行面"冲突。
3. **`pg` 的短板是没有 state 历史 [16]，而且 Terraform 内部把它列为社区维护 [18]。** 这两点都可以在仓库外补齐，它的锁和认证则无需补强：
   - 锁：见第 1 点。
   - TLS：Terraform 1.17 依赖的 lib/pq 支持 `verify-full` 和客户端证书 [19]。
   - 权限：Postgres 角色可以把"Mac 只读"从流程约定变成技术限制（待验证）。

**最大的保留意见：** 推荐依赖几项尚未实测的设计，都必须在迁移前的验收测试里证实。

- Mac 用只读角色能否完成 `init` 和 `plan -lock=false`？
- 触发器能否记下每一个 serial？
- BOM 钉的 1.14.4 能否读 1.17.1 写出的 state？目前只从代码推断可以 [24]。

另外，`-migrate-state` 应当用 1.16 或 1.17 来跑：1.14.4 缺少 1.15.0 对迁移相关 state 比较的修复，CHANGELOG 称该 bug 可能影响 backend 迁移 [22]（置信度中）。

## 需求（已与用户确认）

**硬门槛：**

- 锁可靠：并发时必有一方被拒，崩溃后能解锁。
- 兼容 Terraform 1.14.4、1.16.0 和 1.17.1，包括 `init -migrate-state`。
- 自托管，支持 TLS 和认证。
- 不引入远程执行面。
- 有人在维护。

**加权偏好：**

| 偏好 | 权重 |
|---|---|
| 备份与按 serial 留副本 | 高 |
| state 版本历史 | 高 |
| 单人运维负担 | 高 |
| 能打破鸡生蛋循环 | 高 |
| 依赖少 | 中 |

## 候选筛选

| 候选 | 结论 | 理由 |
|---|---|---|
| `pg` backend | **入围（推荐）** | 原生会话锁，客户端断线即释放 [15]；没有历史 [16] |
| SeaweedFS + s3 `use_lockfile` | **入围（备选）** | 支持条件写，返回 412，在 filer 层保证原子性 [8]；支持版本控制 [9]；发布频繁，但条件写代码近期还在改 [10] |
| versitygw + s3 `use_lockfile` | 入围（证据较少） | 代码会解析条件头；POSIX 后端可开版本存储 [34]；v1.12.0 于 2026-12-07 发布 [13]；没有实测 |
| RustFS + s3 | 观察 | 只有项目自称通过了条件写和版本控制的 s3-tests [14]；1.0 系列较新 |
| nimbolus/terraform-backend（http） | 淘汰 | README 自称处于早期开发阶段；没有 state 历史；基本认证模式下，能访问接口的人都能用；v0.3.0 是需要迁移的破坏性升级 [21] |
| Garage + s3 | **淘汰（硬门槛）** | PutObject 没有实现 `If-None-Match`，锁会静默失效 [6]；也不支持版本控制 [7] |
| MinIO 社区版 | **淘汰（维护）** | 上游 2026-04-25 已归档 [11][12] |
| pgsty/minio（Silo，MinIO 的社区 fork） | 观察（S3 系备选之一） | 活跃：最近一次发布 2026-12-07，约每月发布；PutObject 代码保留了 If-None-Match 处理；但 2026-06-16 以来 100 次提交中 99 次出自同一人，单人维护风险高 [36] |
| OTF | 淘汰（维护） | 最后一次发布 2026-06-11，最后一次提交 2026-07-16；没找到正式的停止维护声明，也没有活跃的 fork [27] |
| Terrakube | 淘汰（运维） | 项目活跃，但本地执行模式在组织和项目层级还只在 beta 里 [25]；部署组件多 [26]；本地模式下是否完全不经过 executor 未证实，否则会成为第二个执行面 |
| GitLab 托管 state | 淘汰（运维） | 锁和按 serial 的历史都有 [28]，但起步要 8 GB 内存 [29]，只为存 state 不划算 |
| Lynx、terraform-backend-git | 淘汰 | Lynx 自 2026-04 起没有新提交 [30]；terraform-backend-git 通常以每人一个本地 sidecar 的方式运行，跨主机共享锁的语义不清楚 [31] |
| SQLite、Gitea/Forgejo | 不存在 | Terraform 没有 SQLite backend；GitHub 搜索也没找到用 SQLite 存储的 http 服务 [21][35]（缺乏证据的推断，置信度中）；Gitea/Forgejo 不提供 state 存储 |

## 逐维度发现

### 1. 锁

**`pg`：**

- 用 `pg_try_advisory_lock(id)` 加锁，这是会话级 advisory lock。文档写明会话结束或连接断开时自动解锁，所以不支持 `force-unlock` [15]。v1.17.1 源码相同 [16]。
- 卡住的锁用 `pg_terminate_backend` 结束持锁会话来清，这是 Postgres 的标准操作。
- 两处已知瑕疵：
  - 同一数据库内，所有 schema 共用一把建 workspace 时的全局锁 `-1`，会互相阻塞（#33217，未修）[17]。每个 root 用独立数据库就能避开。
  - 加锁和解锁走 `*sql.DB` 连接池，没有固定连接，所以解锁可能落在另一条连接上，锁就一直挂到进程退出 [16]。这是从代码推断的，没找到相关 issue；而 Terraform CLI 跑完就退出，实际影响很小。

**S3 `use_lockfile`：**

- 1.11.0 起正式可用，同一版本把 DynamoDB 锁标为弃用 [2]；1.14.4 和 1.17.1 的源码里都有 [3]。
- 加锁是把 LockInfo 用 `If-None-Match: *` 写成 `.tflock` 对象。上传只要出错就当作锁被占用，代码不专门判断 412。所以服务端如果不支持这个头，第二个写者也会成功，而且不会被发现 [3]。
- 解锁和 `force-unlock` 都是先 GET 锁文件、比较 ID、再 DELETE，两步之间不是原子的 [3]。
- 已知问题：
  - 开了版本控制后，每次加锁和解锁都会留下 `.tflock` 的历史版本（#36445）[5]。
  - 自 1.11.2 起，S3 兼容存储上有 checksum 回归（#37130、#36704、#38337，均未修）。`skip_s3_checksum` 不够，需要把 `AWS_REQUEST_CHECKSUM_CALCULATION` 和 `AWS_RESPONSE_CHECKSUM_VALIDATION` 设成 `when_required`，这个绕法目前只有一份用户报告 [4]。

**http（nimbolus）：**

- 用它的 Postgres 锁模块时，锁是表里的一行，没看到 TTL，客户端崩溃后要 `force-unlock` [21]（源码 grep，置信度中；另有内存和 Redis 两种锁模块）。
- `http` backend 协议本身由 HashiCorp 核心团队维护，1.15.0 起冲突时会返回持锁者的信息 [20][22]。

**结论：** 在"锁可靠"这条硬门槛上，`pg` 最强。S3 系能否过关取决于具体服务端，必须实测。

### 2. 与 Terraform 1.14–1.17 的兼容性

- 1.14 到 1.17 的 CHANGELOG 里没有任何关于 `pg`、`local`、`force-unlock` 或 state 格式的条目 [22][23][33]。
- 1.15.0 修了一个 state 比较 bug，会影响 backend 迁移（#38181）[22]。1.14.4 修了 `init` 时目标 backend 报错导致的崩溃（#38027）[23]。
- **因此 `-migrate-state` 应当用 1.16.0（CT107 上已装）或 1.17.1 来跑，不用 1.14.4**（置信度中：CHANGELOG 只说该 bug "may have caused issues"）。
- 1.17 读 state 时只检查格式版本，当前是 4，不会因为写入方的 `terraform_version` 更新而拒绝 [24]。由此推断：1.17.1 写出的 state，1.14.4 仍能读。这是中等置信度，需要实测往返一次。

### 3. 认证与 TLS

- **`pg`：** 连接串通过 `PG_CONN_STR` 和标准 libpq 环境变量传入，文档提醒不要用 `-backend-config` 传密码，否则会写进 `.terraform` 和 plan 文件 [15]。
  - lib/pq v1.10.3 支持 `sslmode=verify-full`、`sslrootcert`，以及客户端证书 `sslcert`/`sslkey` [19]。
  - 再加上 `pg_hba` 只放行 CT107、CT110 和 Mac 的地址，以及按角色划分权限。
- **S3 系：** 认证用 access key，TLS 由服务端配置。
- **nimbolus：** 基本认证模式下，能访问接口的人都能用；要安全只能走 JWT 加 OIDC [21]。

### 4. 备份、恢复与版本历史

- **`pg`：** 每个 workspace 只有一行，每次写入都覆盖，没有历史 [16]。拟议的补法（设计，未测）：
  - 在 `states` 表上加一个 `BEFORE UPDATE` 触发器，把旧行连同从 JSON 里取出的 `serial` 写进 `states_history`，这样每个 serial 都留一份。
  - 每天 `pg_dump` 到 PBS 能覆盖的位置，再加上整个 CT 的 PBS 备份。
  - 恢复：从历史表或 dump 取出对应 serial 的 JSON，再 `terraform state push`；或者 `init -migrate-state` 切回 local。
- **S3 系：** 开 bucket 版本控制后，旧版本能列出、能按 versionId 读，用 copy 把旧版本复制成当前版本即可恢复（SeaweedFS）[9]。HashiCorp 也强烈建议开版本控制 [1]。代价：
  - `.tflock` 的版本会越积越多 [5]。
  - SeaweedFS 按版本区分的 lifecycle 规则不完整 [9]。
  - 仍然需要一份不在本机的备份。
- **GitLab** 原生就有按 serial 的历史 [28]，但已按运维成本淘汰。

### 5. 维护状态（2026-12-16）

| 项目 | 最新版本 | 信号 |
|---|---|---|
| Terraform `pg` backend | 随 1.17.1 发布 | 社区维护（CODEOWNERS 注释）[18]，修复跨 schema 锁的 PR #35069 自 2024 年起无人审 [17][32] |
| Terraform `s3` backend | 随 1.17.1 发布 | HashiCorp 维护，只在 AWS 上测试 [1] |
| SeaweedFS | 4.58（2026-12-14） | 每周发布；4.56 改过 If-None-Match 的比较方式 [10] |
| versitygw | v1.12.0（2026-12-07） | 每月发布 [13] |
| Garage | v2.6.0 / v3.0.0-beta1（2026-11） | 活跃，但缺条件写 [6] |
| MinIO 社区版 | — | 已归档 [11] |
| nimbolus | v0.3.0（2026-11-17） | 1–2 名维护者，处于早期开发阶段 [21] |
| Terrakube | 2.34.3（2026-11-19） | 很活跃 [25] |
| OTF | v0.6.3（2026-06-11） | 停滞 [27] |

### 6. 运维负担（单人 homelab）

- **`pg`：**
  - 一个进程，熟悉的工具链。仓库里 NetBox 已经在用 Postgres，有现成经验。
  - 升级 Postgres 大版本要做 dump 和恢复，或者用 `pg_upgrade`。
  - 很省资源，预计 1 vCPU、512 MB–1 GB 内存就够（这是估计，没有测）。
- **SeaweedFS：**
  - 单节点可以用 `weed mini` 一个进程跑起来（SeaweedFS README，见 digests/s3-r2-1.md），但 master、volume、filer、S3 的概念多。
  - 还要额外维护 checksum 环境变量和 `.tflock` 版本清理。
  - 发布频繁，意味着升级也频繁，而锁正依赖它最近还在改的代码。
- **versitygw：** 只是 POSIX 目录前面的一个网关，概念最少，但证据最少。

## 跨维度洞察

1. **锁失效的方式比锁的功能更重要。** `pg` 出错时会把锁"锁死"，可以用 SQL 看到（`pg_locks`）、也能清掉；S3 系出错时会"静默放行"。单人运维最怕的正是后一种：并发写坏 state，而且事后才发现。
2. **数据库角色可以把"Mac 只读"变成技术限制。** AD-5 承认目前 Mac 不写是流程约定，不是技术限制。用 `pg` 时，Mac 拿只读角色（只有 SELECT，再加 `PG_SKIP_SCHEMA_CREATION/TABLE/INDEX`），写角色只在 Jenkins Credentials 里；灾难恢复时，Mac 再从 Vault 临时取写角色，按 AD-9 记录。这一点需要验证：`init` 和 `plan -lock=false` 在只读角色下是否不需要写。S3 系也能用只读 key 达到同样效果。
3. **历史和锁不必由同一个组件提供。** 选 `pg` 时，历史由数据库触发器和备份提供；选 S3 时，历史由版本控制提供，锁却受制于服务端实现。权衡后推荐 `pg`：历史可以在外围补，锁的可靠性补不了。
4. **两个候选都不执行任何东西**，不会和 Jenkins 抢执行面；淘汰掉的平台类方案自带执行组件（Terrakube executor、GitLab CI、OTF agent），即使开本地模式，是否完全不用它们也未证实。

## 推荐方案

### R1：采用 `pg` backend（置信度：中高）

- 锁和认证的依据都是已核实的一手来源 [15][16][19]。
- 历史表的设计和 Mac 只读角色还没验证，见"验收测试"。

**配置要点：**

```hcl
terraform {
  backend "pg" {}   # partial config; conn_str comes from PG_CONN_STR
}
```

- 每个 root 一个数据库（`tfstate_proxmox`、`tfstate_oci`），避开全局锁 `-1` [17]。
- `PG_CONN_STR="postgres://<role>@<host>/tfstate_proxmox?sslmode=verify-full&sslrootcert=..."`，密码从环境变量 `PGPASSWORD` 传入，不写进 `-backend-config`。
- 角色：
  - `tf_writer_<root>`：Jenkins Credentials 用；Mac 的灾难恢复副本放在 Vault。
  - `tf_reader`：Mac 日常用、Ansible inventory 刷新用，只有 SELECT。
- `pg_hba`：只放行 CT107、CT110 和 Mac，强制 `hostssl` 和 `scram-sha-256`。
- 证书：用仓库已有的 CA 或 Caddy 内部 CA 签发；具体选哪个，留给实现决策。

### R2：放置位置——新建一台专用 LXC，不放在 CT110 或 CT107

- **不放 CT110：** CT110 是带部署凭据的执行器。state 服务和执行器同机，一个被攻破的构建就能直接改 state 文件和数据库。CT110 本身又归 `control-plane` 管，对它的任何维护都会让 state 不可用。
- **不放 CT107：** 控制器已经集中了所有凭据。AD-11 禁止对 CT107 做整机 PBS 恢复，state 的整机恢复路径因此会被堵住。
- **不复用 NetBox 的 Postgres：** `deploy-netbox` 归 `jenkins` 所有，等于 Jenkins 去改承载自己 state 的主机；而且会和应用数据库耦合。
- **专用 LXC：** 非特权 Debian，约 1 vCPU、1 GB 内存、8 GB 盘（估计值），纳入 PBS 定时备份。

### R3：打破鸡生蛋——把这台 LXC 交给一个独立的小 root

**推荐做法：**

- 新建 `terraform/state-backend`，只含这一台 LXC 和它的 `ansible_host`。
- 它用 local state，放在 Mac 主 checkout，属于 `control-plane`，按 serial 备份；可以直接沿用 `scripts/backup-oci-state.sh` 的模式。
- 配置这台 LXC 的 playbook（如 `deploy-tfstate`）也列为 `control-plane` 所有。
- Jenkins 的 plan 只要触及它就失败关闭，和对 CT107、CT110 的规则一样。

**理由：** 如果把它放进 `terraform/proxmox`，这台 LXC 的定义就存在它自己承载的 state 里。

- 对它做一次需要重启的 apply，可能在写回 state 时失败；Terraform 会在本地留下 `errored.tfstate`，需要手工 `state push`。
- backend 宕机时，`terraform/proxmox` 整个无法 plan，修复只能走 PBS。

**备选做法：** 留在 `terraform/proxmox`，作为 `control-plane` 对象并失败关闭。改动更小，但要接受上面的风险，并规定对它只做不重启的变更。这一选择留给用户。

### R4：迁移步骤（每个 root 一次，先 `oci` 后 `proxmox`）

前置条件：

- LXC、Postgres、数据库、角色、TLS 和历史触发器都已就位。
- 下文"验收测试"全部通过。
- 凭据已进 Vault 和 Jenkins Credentials。

步骤：

1. **冻结写入。**
   - `proxmox`：在 Jenkins 上占住 `iac-global` 锁或者进入 quiet-down，确认没有正在跑的构建。
   - `oci`：确认 Mac 上没有正在进行的 apply。
   - 两个 root 都先把当前 state 按 serial 备份一份：`oci` 用 `backup-oci-state.sh`；`proxmox` 在 CT107 上用 `install -m 0600` 复制成 `terraform.tfstate.serial-<n>`。
2. **提交 PR：**
   - `versions.tf` 改为 `backend "pg" {}`。
   - 删除或改写 `state_host_guard`：原来的条件是"state 文件存在"，迁移后不再成立。
   - 同步更新 `scripts/refresh-terraform-state.sh`：可以改用 `terraform state pull` 了，因为 backend 不再是那个文件本身。
   - 退役 `backup-oci-state.sh`。
3. **在 state 当前所在的机器上迁移：**
   - `proxmox` 在 CT107，`oci` 在 Mac。
   - 用 Terraform **1.16.0 或 1.17.1**，设好写角色的 `PG_CONN_STR`，执行 `terraform init -migrate-state`，并在提示时确认复制 [22][23]。
4. **核对：**
   - `terraform state pull` 得到的 `serial` 和 `lineage` 与备份一致。
   - `terraform plan` 显示无变更。
   - 历史表里有第一行。
   - 在另一台机器上用只读角色跑一次 `plan -lock=false`。
5. **收尾：**
   - 把旧的 local state 文件改名为只读的回退副本，例如 `terraform.tfstate.pre-pg`，避免误用。
   - 解冻；`proxmox` 下一次由 Jenkins 正常跑 plan 来对账。
   - 按 AD-9 格式记录这次迁移。

### R5：回退

- **迁移后还没有任何 apply：** 把 `versions.tf` 改回 local，执行 `terraform init -migrate-state`，从 `pg` 把 state 拉回本地文件。也可以直接用回退副本加 `init -reconfigure`。
- **迁移后已经有过 apply：** 只能从 `pg` 拉取（`state pull`，或者 `-migrate-state` 回 local），**绝不能用迁移前的旧文件**，否则会退回到旧 serial。
- **`pg` 宕机：** 从历史表、`pg_dump` 或 PBS 取出最新 serial 的 JSON，按上面的方式切回 local。临时恢复"每个 root 只有一个写者"的方案，按 AD-9 记录，backend 修好后再迁回去。

### R6：需要同步修改的架构文本（交给 `bmad-architecture` update，本研究不改）

- **AD-4：** HCP preflight 改为 backend preflight，内容是数据库、角色、TLS 指纹和 lineage。`force-unlock` 一项改为"`pg` 无 force-unlock，用 `pg_terminate_backend` 处理"。
- **plan manifest：** HCP organization/workspace 改为 backend 数据库标识。
- **AD-5：** HCP token 改为两个 `pg` 角色。
- **AD-1：** 执行映射增加 state LXC 及其 playbook，归 `control-plane`。
- **Deferred 一节：** "HCP 远程执行"条目删除或改写。

## 备选方案

**SeaweedFS（或 versitygw）加 s3 `use_lockfile`** 在以下条件全部满足时胜出：

- 用户更看重原生版本历史，以及由 HashiCorp 核心团队维护的 backend [1][2]。
- 而且验收测试 T5 全部通过。

迁移步骤与 R4 相同，只是把 backend 块换成 `s3`：

- 配置 `endpoints.s3`、`use_path_style`、`skip_credentials_validation`、`skip_requesting_account_id`、`skip_region_validation`、`use_lockfile = true` [1]。
- 设置 checksum 环境变量 [4]。

需要长期承担的风险：

- 锁会静默失效。
- 服务端升级可能带来回归，每次升级后都要重跑 T5。

## 决策矩阵（1–5 分，可以重新加权）

| 维度（权重） | pg | SeaweedFS+s3 | versitygw+s3 | nimbolus http |
|---|---|---|---|---|
| 锁可靠性（5） | 5 | 3 | 3 | 3 |
| 版本历史（3） | 2 | 5 | 4 | 1 |
| 备份与恢复（3） | 4 | 3 | 3 | 3 |
| 单人运维（3） | 4 | 2 | 3 | 3 |
| 认证与 TLS（2） | 5 | 3 | 3 | 3 |
| 依赖少（2） | 5 | 3 | 4 | 3 |
| 维护状态（2） | 3 | 4 | 4 | 2 |
| **加权总分（满分 100）** | **81** | 65 | 67 | 52 |

说明：

- "鸡生蛋"一项对各候选相同，由 R3 解决，所以不计分。
- versitygw 的分数建立在较少的证据上，不要据此直接越过 SeaweedFS；如果选 S3 系，两者都做 T5 测试。

**反对推荐方案的最强理由：**

- `pg` backend 在 Terraform 内部属于社区维护，跨 schema 锁的修复 PR 两年没人审 [18][32]，依赖的 lib/pq 也比较旧 [19]。
- 如果 HashiCorp 将来弃用它，就要再迁移一次。
- 对冲办法：state 本身是可移植的 JSON，`-migrate-state` 到 s3 或 local 都是一条命令，退出成本低。

## 验收测试（迁移前必须完成；这些是开放问题的答案来源）

- **T1 `pg` 锁：**
  - 两个并发 `apply`，第二个必须报 "already locked"。
  - 对持锁进程 `kill -9` 后，`pg_locks` 里的锁应释放。
  - 确认 `-lock-timeout` 的等待行为。
- **T2 只读角色：** Mac 用 `tf_reader` 加三个 `PG_SKIP_*` 变量，能完成 `init`、`plan -lock=false` 和 `state pull`；`apply` 必须被拒。
- **T3 历史触发器：** 连续 apply 三次，历史表里有三个连续的 serial；从任意一行 `state push`，在测试 root 上能恢复。
- **T4 版本往返：** 1.17.1 写入 state 后，1.14.4 能 `plan` 和 `state pull`；1.16.0 能 `-migrate-state`。
- **T5（只在选 S3 系时做）：** 连续两次带 `If-None-Match: *` 的 PUT，第二次返回 412；两个并发 `terraform plan` 确实互斥；checksum 环境变量下的 `init`、读和写都正常。

## 开放问题

- **Mac 只读角色能否完成 `init`：** 取决于 `pg` backend 在 skip 选项全开时是否完全不写。答案来自 T2。
- **state 的跨版本读取：** 目前只是代码推断 [24]，答案来自 T4。
- **R3 的取舍：** 独立的小 root，还是留在 `terraform/proxmox` 并失败关闭，需要用户决定。
- **TLS 证书签发与轮换方式：** 留给实现。
- **OTF 是否正式停止维护：** 没找到正式声明 [27]，任务背景里的说法未能证实。这不影响结论。
- **没有检索：** Ceph RGW（规模过大）；Terrateam、Burrito 等其他平台（预算所限，而且大概率都带执行面）。

## 来源附录

| # | 支撑的发现 | 发布者 | 发布日期 | 访问日期 | 置信度 |
|---|---|---|---|---|---|
| [1] | s3 backend 对兼容存储"尽力支持"；建议开版本控制；非 AWS 参数；DynamoDB 锁弃用 | [HashiCorp docs](https://developer.hashicorp.com/terraform/language/backend/s3) | 当前（v1.17.x） | 2026-12-16 | 高 |
| [2] | `use_lockfile` 于 1.11.0 正式可用 | [HashiCorp CHANGELOG v1.11](https://raw.githubusercontent.com/hashicorp/terraform/v1.11/CHANGELOG.md) | 2025-02-27 | 2026-12-16 | 高 |
| [3] | lockfile 用 If-None-Match 加锁，出错即视为被占用；解锁先 GET 再 DELETE；1.14.4 和 1.17.1 都有 | [hashicorp/terraform s3/client.go v1.17.1](https://github.com/hashicorp/terraform/blob/v1.17.1/internal/backend/remote-state/s3/client.go) | v1.17.1 | 2026-12-16 | 高 |
| [4] | S3 兼容存储 checksum 回归，未修；环境变量绕法 | [GitHub issues #37130 / #36704 / #38337](https://github.com/hashicorp/terraform/issues/37130) | 2025–2026 | 2026-12-16 | 中（绕法只有一份报告） |
| [5] | 开版本控制后 `.tflock` 版本堆积 | [GitHub issue #36445](https://github.com/hashicorp/terraform/issues/36445) | 2025 | 2026-12-16 | 高 |
| [6] | Garage PutObject 不处理 If-None-Match | [deuxfleurs-org/garage put.rs (main-v2)](https://github.com/deuxfleurs-org/garage/blob/main-v2/src/api/s3/put.rs) | 2026-11 | 2026-12-16 | 中高（只查了 put.rs，待 T5 实测） |
| [7] | Garage 不支持版本控制和 object lock | [Garage S3 兼容表](https://garagehq.deuxfleurs.fr/documentation/reference-manual/s3-compatibility/) | 当前 | 2026-12-16 | 高 |
| [8] | SeaweedFS 条件写返回 412，在 filer 层原子执行 | [SeaweedFS wiki: S3 Conditional Operations](https://github.com/seaweedfs/seaweedfs/wiki/S3-Conditional-Operations) | 2026 | 2026-12-16 | 高 |
| [9] | SeaweedFS 版本控制与恢复；按版本的 lifecycle 不完整 | [SeaweedFS wiki: S3 Object Versioning](https://github.com/seaweedfs/seaweedfs/wiki/S3-Object-Versioning) | 2026-09-29 | 2026-12-16 | 中 |
| [10] | SeaweedFS 4.58 于 2026-12-14 发布；4.56 改了 If-None-Match | [SeaweedFS releases](https://github.com/seaweedfs/seaweedfs/releases) | 2026-12-14 | 2026-12-16 | 高 |
| [11] | MinIO 仓库已归档，不再维护 | [minio/minio](https://github.com/minio/minio) | 2026-04-25 | 2026-12-16 | 高 |
| [12] | MinIO 进入 maintenance mode 并归档（第二来源） | [It's FOSS](https://itsfoss.com/news/minio-moves-away-from-open-source/) | 2025–2026 | 2026-12-16 | 中 |
| [13] | versitygw 条件写和 posix 版本存储；v1.12.0 | [versity/versitygw](https://github.com/versity/versitygw/releases) | 2026-12-07 | 2026-12-16 | 中 |
| [14] | RustFS 自称通过条件写和版本控制测试 | [rustfs implemented_tests.txt](https://github.com/rustfs/rustfs/blob/main/scripts/s3-tests/implemented_tests.txt) | 2026-12 | 2026-12-16 | 低 |
| [15] | pg 使用会话 advisory lock，自动释放，不支持 force-unlock；libpq 环境变量 | [HashiCorp docs: pg](https://developer.hashicorp.com/terraform/language/backend/pg) | 当前（v1.17.x） | 2026-12-16 | 高 |
| [16] | pg 只存单行、每次覆盖；使用 `*sql.DB` 连接池；全局锁 `-1` | [hashicorp/terraform pg/client.go v1.17.1](https://github.com/hashicorp/terraform/blob/v1.17.1/internal/backend/remote-state/pg/client.go) | v1.17.1 | 2026-12-16 | 高 |
| [17] | 全局锁 `-1` 导致跨 schema 互相阻塞，未修 | [GitHub issue #33217](https://github.com/hashicorp/terraform/issues/33217) | 2023-05-19 | 2026-12-16 | 高 |
| [18] | pg backend 由社区维护 | [hashicorp/terraform CODEOWNERS](https://raw.githubusercontent.com/hashicorp/terraform/main/CODEOWNERS) | 2026-12 | 2026-12-16 | 中 |
| [19] | lib/pq v1.10.3 支持 verify-full、sslrootcert 和客户端证书 | [lib/pq ssl.go v1.10.3](https://github.com/lib/pq/blob/v1.10.3/ssl.go) | 2021 | 2026-12-16 | 高 |
| [20] | http backend 协议、认证与 mTLS | [HashiCorp docs: http](https://developer.hashicorp.com/terraform/language/backend/http) | 当前（v1.17.x） | 2026-12-16 | 高 |
| [21] | nimbolus v0.3.0：功能、没有历史、处于早期开发、认证方式；没有使用 SQLite 存储的 http 服务 | [nimbolus/terraform-backend](https://github.com/nimbolus/terraform-backend/releases/tag/v0.3.0) | 2026-11-17 | 2026-12-16 | 中 |
| [22] | 1.15.0 修复 #38181（影响迁移）和 #38144（http 锁信息） | [HashiCorp CHANGELOG v1.15](https://raw.githubusercontent.com/hashicorp/terraform/v1.15/CHANGELOG.md) | 2026-04-29 | 2026-12-16 | 高 |
| [23] | 1.14.4 修复 #38027 | [HashiCorp CHANGELOG v1.14](https://raw.githubusercontent.com/hashicorp/terraform/v1.14/CHANGELOG.md) | 2026-01-28 | 2026-12-16 | 高 |
| [24] | 读 state 时只检查格式版本 | [hashicorp/terraform statefile/read.go v1.17](https://raw.githubusercontent.com/hashicorp/terraform/v1.17/internal/states/statefile/read.go) | 2026-12 | 2026-12-16 | 中 |
| [25] | Terrakube 2.34.3；组织和项目层级的本地模式只在 2.35 beta | [terrakube-io/terrakube #3812](https://github.com/terrakube-io/terrakube/issues/3812) | 2026-12-08 | 2026-12-16 | 中 |
| [26] | Terrakube 部署组件 | [Terrakube docs: docker-compose](https://docs.terrakube.io/getting-started/deployment/docker-compose) | 当前 | 2026-12-16 | 中 |
| [27] | OTF 停滞；没有正式声明；没有接手的 fork | [leg100/otf](https://github.com/leg100/otf/releases) | 2026-07-16 | 2026-12-16 | 高 |
| [28] | GitLab 托管 state 的锁、历史和 token | [GitLab docs](https://docs.gitlab.com/user/infrastructure/iac/terraform_state/) | 当前（18.x） | 2026-12-16 | 高 |
| [29] | GitLab 硬件要求 | [GitLab install requirements](https://docs.gitlab.com/install/requirements/) | 当前 | 2026-12-16 | 高 |
| [30] | Lynx 最后一次发布在 2026-04 | [Clivern/Lynx](https://github.com/Clivern/Lynx) | 2026-04-29 | 2026-12-16 | 高 |
| [31] | terraform-backend-git 的锁和部署形态 | [plumber-cd/terraform-backend-git](https://github.com/plumber-cd/terraform-backend-git) | 2026-09-19 | 2026-12-16 | 中 |
| [32] | 修复跨 schema 锁的 PR #35069 自 2024-04-24 起未审 | [GitHub PR #35069](https://github.com/hashicorp/terraform/pull/35069) | 2024-04-24 | 2026-12-16 | 高 |
| [33] | 1.16 和 1.17 的 CHANGELOG 没有 backend、锁、迁移或 state 格式条目 | [HashiCorp CHANGELOG v1.16](https://raw.githubusercontent.com/hashicorp/terraform/v1.16/CHANGELOG.md) / [v1.17](https://raw.githubusercontent.com/hashicorp/terraform/v1.17/CHANGELOG.md) | 2026-10-22 / 2026-12-02 | 2026-12-16 | 高 |
| [34] | versitygw PutObject 解析条件头；posix 后端 `--versioning-dir` | [versitygw object-put.go](https://github.com/versity/versitygw/blob/main/s3api/controllers/object-put.go) | 2026-12 | 2026-12-16 | 中 |
| [35] | GitHub 搜索没找到 SQLite 存储的 state 服务 | [GitHub repository search](https://github.com/search?q=terraform+backend+sqlite&type=repositories) | 2026-12-16 | 2026-12-16 | 中 |
| [36] | pgsty/minio 发布节奏、提交者分布、PutObject 条件头处理 | [pgsty/minio](https://github.com/pgsty/minio/releases) | 2026-12-07 | 2026-12-16 | 中 |

调研原始摘录在 `digests/` 目录下，过程记录在 `.memlog.md`。

## 时效图

由 `recon_kit.py staleness` 计算。时效窗口：版本兼容 1 个月；锁行为、维护状态、备份 6 个月；运维 12 个月。

| 断言 | 复查日期 |
|---|---|
| [2] [4] s3 lockfile 与 checksum 回归 | 2027-01-01 |
| [27] OTF 停滞 | 2027-01-01 |
| [8] SeaweedFS 条件写 | 2027-03-01 |
| [21] nimbolus 状态 | 2027-05-01 |
| [6] [10] [15] [16] [18] [25] | 2027-06-01 |

工具把 [11]（MinIO 于 2026-04 归档）和 [22]（1.15.0 的修复）标为过期，但它们是已发生的历史事件，不是会变化的状态，不需要复查。

**最早的复查日期是 2027-01-01**：届时复查 s3 checksum 回归是否已修，以及 Terraform 1.18 是否改动了任何 backend。按 select 形态的规则，这份报告超过两个季度（2027-06 之后）就应先 Refresh 再据此行动。
