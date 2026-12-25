# OpenBao 本地 secret 服务设计

**更新日期**：2026-12-24；**状态**：设计已定，尚未实施。

本文是 [initiative-openbao-secret-service](../../_bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md) 的中文设计说明，讲清楚各项设计是什么、为什么这样做。实现时应遵守的规则（AD-1 至 AD-16）以[架构 spine](../../_bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md) 为准，本文引用这些编号，不复述细节。

## 1. 要解决的问题

homelab 需要一套本地、自托管的 secret 服务，替代云端的 Bitwarden Secrets Manager，让 API key 不再以明文散落在各台机器上。第一个接入方是 N100 上的 Hermes 网关，需要存放的是它的 `API_SERVER_KEY`。

现有的 WILL-29 测试床（VM112/113）不能直接用于生产，原因如下（2026-12-18 核查）：

- 处于 sealed 状态，每次重启都要人工输入 5 份里的 3 份解封密钥；
- 证书已于 2026-11-25 过期；
- 解封材料以明文存在 Mac 上；
- 用的是 `file` 存储，没法做原子快照；
- 从没做过恢复验证。

生产 VM 新建，不复用测试床。测试床是为 WILL-5（集中式认证与授权平台）搭的，该项目已搁置，去留等生产 OpenBao 上线后随它一起定，本设计不碰它。

## 2. 总体思路：分层信任根

secret 服务是“基础设施的基础设施”，最容易出现的问题是循环依赖：OpenBao 启动要的东西存在 OpenBao 里。因此设计分三层，每层只依赖它下面的层（AD-1）：

| 层 | 放什么 | 在哪 |
| --- | --- | --- |
| bootstrap 层 | seal key、recovery key、管理证书、运维身份凭据、告警和证书续期用的 token | Ansible Vault，外加 Bitwarden 与 Apple 密码两份备份 |
| secret 层 | OpenBao 实例 | pve0 上的一台 VM |
| 消费层 | Hermes 等服务，各自拉取自己的 secret | 各服务主机 |

“启动、解封、恢复、告警”要用的材料一律放在 bootstrap 层，OpenBao 没在运行时也拿得到。

## 3. 部署与可用性

**单节点，不做集群（AD-2）。** 能常开的物理机实际上只有 pve0：pve1 已离线，pve2（T7910）由 Home Assistant 调度器管理电源，只在周三、周六开机备份。N100 是网关。Raft 集群至少需要 3 个常开节点，现有条件做不到，所以采用单节点，靠备份和恢复流程兜底。

**存储用 Raft 集成存储。** 即使只有一个节点也用它，因为它支持原子快照（`sys/storage/raft/snapshot`）。

**版本最低 2.7.4。** 2.7.4 修复了“文件审计写失败一次后就再也恢复不了”的问题，测试床的 2.6.2 没有这个修复。

## 4. 自动解封与根凭据

**static seal + vTPM（AD-3）。**

- seal key 是 32 字节的随机数，用 `systemd-creds` 加密并绑定到 VM 的 vTPM。开机时由 systemd 解密到 `/run/credentials/`（内存文件系统），OpenBao 从那里读取。
- 磁盘上没有明文；只拿到磁盘镜像而没有 vTPM 状态，是解不开的。
- 只绑定 TPM，不绑定 PCR。Ubuntu 默认会绑 PCR 7，shim 或 dbx 一更新 PCR 7 就会变，OpenBao 将起不来。在 VM 场景里 PCR 能带来的保护有限，这个代价不值得。

**不保留 root token（AD-4）。**

- 用 OpenBao 2.4 起支持的声明式 self-init 初始化，root token 用完就被吊销。
- 自动化（Ansible 或 Jenkins）用 cert auth 的 `iac-admin` 身份，运维者本人用 userpass 的 `operator` 身份。
- 初始化后由你在 Mac 上签发 recovery key：先存进 Bitwarden 和 Apple 密码，从两处分别取出核对，再让新 key 生效。这样不会出现“key 已生效但没人存下来”。
- recovery key 丢了不能补发，因为换新 key 必须先提供旧 key。所以每次演练都要核对两份备份仍能取出且一致。
- `iac-admin` 用自签的客户端证书，有效期 1 年，和对外的 Let's Encrypt 证书是两回事。剩余不到 60 天时，部署后的检查会失败，提醒你轮换。

**seal key 轮换（AD-3）。** 前提是 recovery key 已经生效。没有它时，OpenBao 照常启动，但不会改用新 key，这时撤掉旧 key 就解不开封（2026-12-25 实测）。由你来做，按这个顺序：

1. 生成新的一对（key 和 key id），写入 Ansible Vault，旧的留着；
2. 更新 Bitwarden 和 Apple 密码里的两份备份，分别取出核对；
3. 用 Ansible 部署新的一对，刚换下的一对作为 previous；
4. 重启，确认自动解封，且日志显示存储的密钥已改用新 key 加密；再重启一次，确认不再出现升级或失败记录，之后才能删旧 key；
5. 记入运维记录。

OpenBao 的配置只放得下一对旧 key，所以常规轮换要等上一对的快照全部过期。怀疑泄露时可以立即再换。

**应急路径。** OpenBao 2.5.3 起，`generate-root` 默认要先登录，光有 recovery key 不够用。应急时的做法是：

1. 在 VM 本机放一个单独的 `emergency.hcl`，里面是只监听 `127.0.0.1` 的 listener，只在这个 listener 里设 `disable_unauthed_generate_root_endpoints=false`，然后重启 OpenBao；
2. 用 recovery key 生成临时 root token；
3. 修复管理身份；
4. 吊销临时 root token，删除 `emergency.hcl`，再重启一次。

应急配置单独放一个文件，是为了不改动 Ansible 管理的 `server.hcl`。部署后的检查会确认这个文件不存在，防止忘记撤掉。

每次升级都要复核这条路径还能用。

**密码管理器备份（AD-5）。** seal key 和 recovery key 存两处，内容相同：你的 Bitwarden 个人库和 Apple 密码。

- 两者都是端到端加密，所以不再另加一层加密，也不用装额外的工具。
- 两家服务互相独立，一个账号出问题还有另一个。为此，两个账号不能互相依赖，比如 Bitwarden 主密码不能只存在 Apple 密码里。两个账号都要开两步验证。
- OpenBao 启动、解封和日常部署都不读这两份备份，只有恢复和应急才用，所以不违反“运行不依赖外部云服务”。
- 每对 seal key 一个条目，recovery key 单独一个条目。

Ansible Vault 里另存一份 seal key，供部署和自动重建使用。

代价是没有离线的实体备份；任一账号失窃，两个 key 都要立即轮换，旧快照里的 secret 也要轮换。原方案是 age 加密到 YubiKey，另做一份口令加密的文件，2026-12-25 因操作繁琐改掉。

**已接受的信任边界：**

- PBS 整机备份里含 vTPM 状态，能读 PBS 的人可以恢复出一台会自动解封的 OpenBao。PBS 权限本来就等同 root，这一点接受。
- 只有在“整机备份也损坏”的灾难下，才用 Mac 上的 vault 密码走灾备例外。

## 5. TLS 与网络

**一个规范 URL：`https://openbao.willfan.me:8200`（AD-6）。**

- 证书由 Let's Encrypt 签发，在 VM 上用 lego v5 走 Cloudflare DNS-01 续期。客户端用系统信任库校验，Hermes 容器里的 curl 不用额外装 CA。
- 续期只是外围依赖：证书还在有效期内时，外网断了 OpenBao 照常启动和服务。
- 如果续期一直失败直到证书过期，新启动的服务会取不到值，已在运行的不受影响。只能修好续期再重新签发，不允许跳过证书校验。
- 首次签发要在 OpenBao 首次启动之前完成。续期时证书和私钥成对原子替换，失败就保留旧的那一对。
- Let's Encrypt 从 2027-02-10 起改发 64 天证书，2028 年起默认 45 天；lego 在剩约 1/3 有效期时续期，所以证书告警阈值定为“剩余不到 10 天”。如果按 30 天设，几乎每个周期都会误报。

**两个入口（AD-7）：**

- LAN：nftables 只对 `192.168.1.0/24` 放行 8200 端口。
- tailnet：VM 自己装 tailscale，打 `tag:openbao`，由 ACL 决定谁能访问。这样不依赖网关的 tailscale 子网路由。

**AppRole 的 CIDR 绑定，必须填 OpenBao 实际看到的源地址。**

- Hermes 目前经 Docker NAT 出来，源地址显示为 `192.168.1.1`。网关继续使用 OpenWrt，Hermes 不迁出网关，源地址保持 `.1`。
- 现在网关的子网路由会把 tailnet 客户端也 SNAT 成 `.1`。tailscale 装到 VM 上之后，tailnet 客户端以自己的 `100.x` 地址出现，就能和 Hermes 区分开了。

**名称解析**：LAN 侧用网关 dnsmasq，改网关需要你授权，在部署 story 里做。tailnet 侧本期不做：目前没有不在内网的客户端。以后需要时，候选做法是在 Cloudflare 公网 DNS 加一条指向 VM `100.x` 地址的 A 记录，内网由 dnsmasq 覆盖。

## 6. secret 布局与服务身份

- **布局（AD-8）**：
  - KV v2 挂在 `kv/`，并开启 CAS，防止两次写入互相覆盖。
  - 每个服务的环境变量放在 `kv/services/<service_id>/env`，字段名就是 dotenv 的 KEY。
  - 走 dotenv 交付的值，只允许 `[A-Za-z0-9._~+/=-]` 这些字符。这样纯 sh 脚本也能可靠地解析 JSON，输出时也不用处理转义。其他格式的 secret 放在同一服务目录下的其他路径。
- **身份（AD-9）**：
  - inventory 里有一份服务清单 `openbao_services`，Ansible 按它为每个服务生成一个 AppRole 和一条只读策略。
  - token 有效期 60 秒、只能用 1 次，因此吊销 secret_id 实际上立即生效。
  - secret_id 不设过期时间，避免因为忘了续期而自己把服务弄停；需要轮换时按流程手动做。
- **写入方（AD-15）**：每类对象只有一个写入方，见 spine 里的表格。要点有四条：
  - IaC 永远不写 secret 值，secret 值只由 `operator` 写；
  - self-init 只在初始化那一刻创建 `iac-admin`，之后所有对象由 Ansible 管理；
  - seal key、`iac-admin` 证书和两份密码管理器备份只由你生成和更新；
  - 服务的 secret_id 只能经 `openbao_issue_secret_id` 这个 tag 签发。轮换时先签发新的，服务所有者装好并确认后，再用另一个 tag 吊销旧的。
- **运维身份（AD-9）**：`ops-backup` 和 `ops-probe` 的 secret_id 以 Ansible Vault 里的值为准，由 Ansible 登记到 OpenBao，再交付到宿主。恢复旧快照后重跑一遍就能恢复一致。两个身份各只有一项权限：前者只能拉快照，后者只能读探测标记 `kv/ops/canary`。

## 7. 客户端接入契约

所有服务用同一个取值脚本 `openbao-env-fetch`（AD-10），它只依赖 POSIX sh、curl 和系统 CA，正好满足 Hermes 的接入条件（容器里有 curl，没有 OpenBao CLI，硬超时 3 秒）：

```text
openbao-env-fetch --service hermes --credentials /run/hermes-openbao --require API_SERVER_KEY
```

- 成功时一次性输出 `API_SERVER_KEY=...`，退出码 0。
- 必需键缺失、校验失败、超时，任何一种失败都让 stdout 为空、退出码非零；stderr 只写错误类别。
- 超时设置：连接 0.5 秒，登录、读取各 1 秒，整次不超过 3 秒。

**服务不可用时的行为（AD-11）**：

- 一律 fail-closed：客户端不在磁盘上缓存 secret；运行中的服务继续用内存里的值；启动时取不到就不启动。
- 一次轮换分三步：写新值 → 重启消费方，并确认它已用上新值 → 在上游让旧值失效。做完第三步才算完成。
- 每次签发、写入、轮换、吊销都要记入运维记录，但不记值。恢复快照后，开放访问之前要按记录对账（见第 8 节）。

Hermes 侧的接入（凭据文件放在哪、启动适配器怎么写、删除 N100 上的旧明文）由 Hermes 项目负责（AD-16）。

## 8. 备份、恢复与告警

**RPO 分两档（AD-2、AD-12）。** 这是你在 2026-12-18 选择“放宽 RPO”之后的结果：

| 故障 | 恢复点 | 来源 |
| --- | --- | --- |
| VM 损坏、mainpool 故障 | ≤ 1 小时 | pve0 宿主每小时从 OpenBao 拉一次快照，存到 rpool（和 VM 磁盘所在的 mainpool 是两个池） |
| pve0 整机损失 | 最多约 4 天 | pve2 每周三、周六开机时同步快照；同时用 PBS 做整机备份 |

快照先写临时文件，校验通过后再原子发布，并保证始终保留最后一份已验证的快照。

**恢复路径按故障选（AD-2）：**

| 故障 | 路径 | 恢复到哪 |
| --- | --- | --- |
| VM 损坏或 mainpool 故障，pve0 宿主还在线 | A1：用 PBS 恢复整机，再应用 pve0 上的最新快照 | pve0，mainpool 不可用时放 rpool |
| pve0 整机损失 | A2：用 PBS 恢复整机，再应用 pve2 上的同步快照 | 临时放 pve2，pve0 修好后迁回 |
| 没有可用的整机镜像 | B：从 Mac 走灾备例外，从零重建 | 任一可用节点 |

- **为什么分 A1 和 A2。** 每小时快照在 pve0 上。pve0 还在线时就地恢复，才能兑现 1 小时的恢复点，也不用把服务搬到平时不开机的 pve2。
- **A2 期间快照和告警不能断。** 这两件事平时由 pve0 宿主做，所以要把 `openbao-ops` 角色临时部署到 pve2，并让 pve2 保持开机，直到迁回。
- **PBS 在 pve2 上。** 走路径 A 要先确认 pve2 已开机；pve0 坏了，Home Assistant 也不在，需要手动开机。
- **路径 A 有前置条件。** 生产 VM 至少要有一份校验通过的 PBS 镜像，pve2 的 vTPM 相关软件版本不能低于 pve0。2026-12-24 核对时，两台版本一致。
- **路径 B 用 `qm` 手动建 VM。** `terraform/proxmox` 只能在 Jenkins 上跑，而 Jenkins 也在 pve0 上。等 Jenkins 恢复后，再把 VM 导入 state。导入要用的 Jenkins 维护模式还没建成；建成之前，这台 VM 留在 state 之外。

共同的收尾步骤是：重跑 Ansible 收敛 → 对账快照之后的变更 → 开放访问。所有路径都要实测演练并计时，RTO 目标是 1 小时以内。

**恢复后怎么对账（AD-11）。** 恢复快照会让快照之后的变更全部消失。运维记录里没有值，所以要按记录重新做一遍：

- 吊销过的 secret_id，再吊销一次；
- 新签发的服务 secret_id 已经不存在，重新签发并由服务所有者装好；
- 新写入的 secret 值，由你从上游重新取得并写入，取不到就在上游重新生成；
- 删除过的 secret，再删除一次。

**轮换和旧快照的关系（AD-3、AD-5）。** 快照只能用生成它时的 seal key 恢复，里面的 `iac-admin` 证书也是当时的。所以轮换之后，所有旧的 seal key（连同 key id）和旧证书都要保留到对应的快照全部过期。

**告警（AD-13）**：

- pve0 宿主上的探测程序每 5 分钟检查一次，各项分别维护状态：
  - OpenBao 健康状况：用专门的 `ops-probe` 身份做一次真实读取。原因是审计全部失败时 `/sys/health` 仍然返回 200，只做健康检查发现不了；
  - 证书剩余天数；
  - 快照是否按时成功；
  - 快照所在盘的空间。
- VM 本机的 watcher 检查 VM 磁盘用量，以及 lego 续期是否失败。
- 告警通过 Resend 发邮件：只在状态变化时发；发送失败会重试；故障持续期间每 6 小时提醒一次。

**审计（AD-14）**：

- 审计设备写在配置文件里，不能通过 API 关掉。审计全部写失败时，OpenBao 不会返回任何 secret；本来就会被拒绝的请求，此时不保证留下记录。
- 证书续期和日志轮转都要发 SIGHUP，统一经 `openbao-reload.service` 串行执行，避免两边撞车。

## 9. 已知缺口与后续

- **pve0 整机故障时没有告警。** 探测程序在 pve0 宿主上，会跟 pve0 一起宕掉。等监控栈建成再补上。
- **pve0 整机损失时，最多丢约 4 天的数据。** 这是不让 pve2 常开的代价。
- **生产 VM 的 VMID 和 IP**：建 VM 时从空号里选。
- **不在内网的 tailnet 设备还不能解析规范名称**：等有需要时再加，见第 5 节。
- **生产 VM 的规格**：建 VM 时再定，以测试床的 2 vCPU / 4 GB / 20 GB 为起点。
- **还要在演练里实测的两件事：** 恢复到另一节点后 vTPM 能否正常解密；PVE 9 备份带 TPM 的 VM 是否稳定。
- **不在本期范围：** 其他 IaC secret 迁入 OpenBao、RemoteCC 的 BWS 凭据迁移、多节点 HA、动态 secret 引擎、SSH 证书签发（WILL-5 恢复时需要）。

## 10. 参考

- 需求原文：[requirements-2026-12-18.md](../../_bmad-output/initiative-openbao-secret-service/requirements-2026-12-18.md)
- 现状核查与决策：[decisions-2026-12-18.md](../../_bmad-output/initiative-openbao-secret-service/decisions-2026-12-18.md)
- 评审记录：[reviews/](../../_bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/reviews/)
- OpenBao 文档：[static seal](https://openbao.org/docs/configuration/seal/static/)、[self-init](https://openbao.org/docs/configuration/self-init/)、[审计配置](https://openbao.org/docs/configuration/audit/)、[AppRole API](https://openbao.org/docs/api/auth/approle/)、[TCP listener](https://openbao.org/docs/configuration/listener/tcp/)、[releases](https://github.com/openbao/openbao/releases)
- 相关规划：[CI-only 执行架构](./ci-only-execution-architecture.md)、[Ansible Vault 架构](./ansible-vault-architecture.md)
