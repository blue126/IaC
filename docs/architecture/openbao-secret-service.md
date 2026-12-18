# OpenBao 本地 secret 服务设计

**更新日期**：2026-12-18；**状态**：设计已定，尚未实施。

本文是 [initiative-openbao-secret-service](../../_bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md) 的中文设计说明，讲清楚各项设计是什么、为什么这样做。实现时应遵守的规则（AD-1 至 AD-16）以[架构 spine](../../_bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md) 为准，本文引用这些编号，不复述细节。

## 1. 要解决的问题

homelab 需要一套本地、自托管的 secret 服务，替代云端的 Bitwarden Secrets Manager，让 API key 不再以明文散落在各台机器上。第一个接入方是 N100 上的 Hermes 网关，需要存放的是它的 `API_SERVER_KEY`。

现有的 WILL-29 测试床（VM112/113）不能直接用于生产，原因如下（2026-12-18 核查）：

- 处于 sealed 状态，每次重启都要人工输入 5 份里的 3 份解封密钥；
- 证书已于 2026-11-25 过期；
- 解封材料以明文存在 Mac 上；
- 用的是 `file` 存储，没法做原子快照；
- 从没做过恢复验证。

测试床的去留等 WILL-29 测试结束后再定，本设计不碰它。

## 2. 总体思路：分层信任根

secret 服务是“基础设施的基础设施”，最容易出现的问题是循环依赖：OpenBao 启动要的东西存在 OpenBao 里。因此设计分三层，每层只依赖它下面的层（AD-1）：

| 层 | 放什么 | 在哪 |
| --- | --- | --- |
| bootstrap 层 | seal key、recovery key、管理证书、运维身份凭据、告警和证书续期用的 token | Ansible Vault，外加 YubiKey 离线托管 |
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
- 初始化后再生成 recovery key，交给离线托管。

**应急路径。** OpenBao 2.6 起，`generate-root` 默认要先登录，光有 recovery key 不够用。应急时的做法是：

1. 在 VM 本机临时开一个只监听 `127.0.0.1` 的 listener，并临时打开 `disable_unauthed_generate_root_endpoints=false`；
2. 用 recovery key 生成临时 root token；
3. 修复管理身份；
4. 吊销临时 root token，撤掉临时配置。

每次升级都要复核这条路径还能用。

**离线托管（AD-5）。** seal key 和 recovery key 用 age 加密，做成两个文件：

- 一个加密给你的 YubiKey（age-plugin-yubikey），解密时要插 key 并输 PIN；
- 一个用 age 口令加密作为兜底。只有一把 YubiKey 时，key 丢了也能恢复；age 的口令方式不能和其他收件人放在同一个文件里，所以分成两个文件。

以后有第二把 YubiKey，就改成同时加密给两把。Ansible Vault 里另存一份 seal key，供自动重建使用。

**已接受的信任边界：**

- PBS 整机备份里含 vTPM 状态，能读 PBS 的人可以恢复出一台会自动解封的 OpenBao。PBS 权限本来就等同 root，这一点接受。
- 只有在“整机备份也损坏”的灾难下，才用 Mac 上的 vault 密码走灾备例外。

## 5. TLS 与网络

**一个规范 URL：`https://openbao.willfan.me:8200`（AD-6）。**

- 证书由 Let's Encrypt 签发，在 VM 上用 lego v5 走 Cloudflare DNS-01 续期。客户端用系统信任库校验，Hermes 容器里的 curl 不用额外装 CA。
- 续期只是外围依赖：证书还在有效期内时，外网断了 OpenBao 照常启动和服务。
- 首次签发要在 OpenBao 首次启动之前完成。续期时证书和私钥成对原子替换，失败就保留旧的那一对。
- Let's Encrypt 从 2027-02-10 起改发 64 天证书，lego 在剩约 1/3 有效期时续期，所以证书告警阈值定为“剩余不到 10 天”。如果按 30 天设，几乎每个周期都会误报。

**两个入口（AD-7）：**

- LAN：nftables 只对 `192.168.1.0/24` 放行 8200 端口。
- tailnet：VM 自己装 tailscale，打 `tag:openbao`，由 ACL 决定谁能访问。网关迁移规划已经定了要退役 tailscale 子网路由，所以不依赖网关。

**AppRole 的 CIDR 绑定，必须填 OpenBao 实际看到的源地址。**

- Hermes 目前经 Docker NAT 出来，源地址显示为 `192.168.1.1`；网关迁移后它在 VM121 上，源地址是 `192.168.1.121`。切换当晚要同步修改服务清单。
- 现在网关的子网路由会把 tailnet 客户端也 SNAT 成 `.1`。tailscale 装到 VM 上之后，tailnet 客户端以自己的 `100.x` 地址出现，就能和 Hermes 区分开了。

**名称解析**：LAN 侧现在用网关 dnsmasq，迁移后用 AdGuard 重写；tailnet 侧用 split DNS。两边都要改网关或 tailnet 配置，需要你授权，留到部署 story 再定。

## 6. secret 布局与服务身份

- **布局（AD-8）**：
  - KV v2 挂在 `kv/`，并开启 CAS，防止两次写入互相覆盖。
  - 每个服务的环境变量放在 `kv/services/<service_id>/env`，字段名就是 dotenv 的 KEY。
  - 走 dotenv 交付的值，只允许 `[A-Za-z0-9._~+/=-]` 这些字符。这样纯 sh 脚本也能可靠地解析 JSON，输出时也不用处理转义。其他格式的 secret 放在同一服务目录下的其他路径。
- **身份（AD-9）**：
  - inventory 里有一份服务清单 `openbao_services`，Ansible 按它为每个服务生成一个 AppRole 和一条只读策略。
  - token 有效期 60 秒、只能用 1 次，因此吊销 secret_id 实际上立即生效。
  - secret_id 不设过期时间，避免因为忘了续期而自己把服务弄停；需要轮换时按流程手动做。
- **写入方（AD-15）**：每类对象只有一个写入方，见 spine 里的表格。要点有三条：
  - IaC 永远不写 secret 值，secret 值只由 `operator` 写；
  - self-init 只在初始化那一刻创建 `iac-admin`，之后所有对象由 Ansible 管理；
  - secret_id 只能经 `openbao_issue_secret_id` 这个 tag 签发。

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
- 每次轮换和吊销都要记入运维记录。恢复快照后，开放访问之前要先重放这些记录。

Hermes 侧的接入（凭据文件放在哪、启动适配器怎么写、删除 N100 上的旧明文）由 Hermes 项目负责（AD-16）。

## 8. 备份、恢复与告警

**RPO 分两档（AD-2、AD-12）。** 这是你在 2026-12-18 选择“放宽 RPO”之后的结果：

| 故障 | 恢复点 | 来源 |
| --- | --- | --- |
| VM 损坏、mainpool 故障 | ≤ 1 小时 | pve0 宿主每小时从 OpenBao 拉一次快照，存到 rpool（和 VM 磁盘所在的 mainpool 是两个池） |
| pve0 整机损失 | 最多约 4 天 | pve2 每周三、周六开机时同步快照；同时用 PBS 做整机备份 |

快照先写临时文件，校验通过后再原子发布，并保证始终保留最后一份已验证的快照。

**两条恢复路径（AD-2）：**

- **路径 A（单机故障）**：隔离原 VM → 在 pve2 上用 PBS 恢复整机（vTPM 跟着一起恢复，自动解封）→ 应用最新快照 → 对账快照之后做过的轮换和吊销 → 切换 DNS → 开放访问。
- **路径 B（整机备份也不可用）**：从 Mac 走灾备例外，新建 VM → 用 Ansible 部署 → seal key 从托管取出，重新封装到新的 vTPM → 还原快照 → 对账 → 开放访问。

两条路径都要实测演练并计时，RTO 目标是 1 小时以内。

**告警（AD-13）**：

- pve0 宿主上的探测程序每 5 分钟检查一次，各项分别维护状态：
  - OpenBao 健康状况：用专门的 `ops-probe` 身份做一次真实读取。原因是审计全部失败时 `/sys/health` 仍然返回 200，只做健康检查发现不了；
  - 证书剩余天数；
  - 快照是否按时成功；
  - 快照所在盘的空间。
- VM 本机的 watcher 检查 VM 磁盘用量，以及 lego 续期是否失败。
- 告警通过 Resend 发邮件：只在状态变化时发；发送失败会重试；故障持续期间每 6 小时提醒一次。

**审计（AD-14）**：

- 审计设备写在配置文件里，不能通过 API 关掉。审计全部写失败时，OpenBao 会拒绝请求，不会出现“没有审计记录的访问”。
- 证书续期和日志轮转都要发 SIGHUP，统一经 `openbao-reload.service` 串行执行，避免两边撞车。

## 9. 已知缺口与后续

- **pve0 整机故障时没有告警。** 探测程序在 pve0 宿主上，会跟 pve0 一起宕掉。等监控栈建成，或网关迁移后能在 N100 上跑探测，再补上。
- **pve0 整机损失时，最多丢约 4 天的数据。** 这是不让 pve2 常开的代价。
- **生产 VM 的 VMID 和 IP、是否复用测试床**：等 WILL-29 结果。
- **还要在演练里实测的两件事：** 恢复到另一节点后 vTPM 能否正常解密；PVE 9 备份带 TPM 的 VM 是否稳定。
- **不在本期范围：** 其他 IaC secret 迁入 OpenBao、RemoteCC 的 BWS 凭据迁移、多节点 HA、动态 secret 引擎。

## 10. 参考

- 需求原文：[requirements-2026-12-18.md](../../_bmad-output/initiative-openbao-secret-service/requirements-2026-12-18.md)
- 现状核查与决策：[decisions-2026-12-18.md](../../_bmad-output/initiative-openbao-secret-service/decisions-2026-12-18.md)
- 评审记录：[reviews/](../../_bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/reviews/)
- OpenBao 文档：[static seal](https://openbao.org/docs/configuration/seal/static/)、[self-init](https://openbao.org/docs/configuration/self-init/)、[审计配置](https://openbao.org/docs/configuration/audit/)、[AppRole API](https://openbao.org/docs/api/auth/approle/)、[TCP listener](https://openbao.org/docs/configuration/listener/tcp/)、[releases](https://github.com/openbao/openbao/releases)
- 相关规划：[网关迁移](../planning/2026-11-17-gateway-routeros-migration.md)、[CI-only 执行架构](./ci-only-execution-architecture.md)、[Ansible Vault 架构](./ansible-vault-architecture.md)
