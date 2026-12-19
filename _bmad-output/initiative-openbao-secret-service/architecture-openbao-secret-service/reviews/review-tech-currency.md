---
review: tech-currency
target: architecture-openbao-secret-service.md
date: '2026-12-18'
verdict: 'needs-revision（2 处与事实相反，3 处需补规则，其余已核实）'
---

# 技术现实核查：OpenBao 本地 secret 服务 spine

核查方式：OpenBao 文档和源码都取自 `v2.7.4` tag（`gh api repos/openbao/openbao/contents/...?ref=v2.7.4`），lego 取自 `v5.10.3` tag，其余用官方网页。下面“文档原文”都是英文原文的转述或短引。

## 总表

| # | 项目 | 结论 | 需改 spine |
| --- | --- | --- | --- |
| 1 | OpenBao 2.7.4 为最新稳定版 | 已核实 | 否（建议注明最低版本） |
| 2 | static seal + self-init + recovery key + generate-root | 大部分已核实；**generate-root 的前提与 spine 不符** | 是：AD-4 |
| 3 | cert auth 与 listener 客户端证书默认值 | 已核实 | 否（小补充） |
| 4 | 审计写失败会阻断请求；`audit "file"` + SIGHUP | 已核实（文档有写明）；发现健康检查盲区 | 是：AD-13、Deferred |
| 5 | systemd-creds tpm2 + Proxmox vTPM + PBS 恢复 | 部分核实；**默认绑定 PCR 7 未写进规则** | 是：AD-3、AD-2 |
| 6 | lego 版本、Cloudflare 变量、续期 hook | **版本号与事实相反**；CLI 在 v5 有改名 | 是：Stack、AD-6、AD-13 |
| 7 | AppRole `token_num_uses=1`、`token_ttl=60s`、CIDR 绑定 | 已核实 | 否 |
| 8 | raft snapshot 所需 capability | 已核实（只要 `read`，不要 `sudo`） | 否（补恢复说明） |
| 9 | Resend `POST https://api.resend.com/emails` | 已核实 | 否 |

---

## 1. OpenBao 2.7.4 是否最新稳定版

- **结论：已核实。**
- `gh api repos/openbao/openbao/releases`：`v2.7.4` 发布于 2026-12-17，非 prerelease，是最新版本。2.6 线最新是 `v2.6.6`（2026-11-19）。
- 2.7.4 的安全修复：参数规范化（GHSA-6746-jjxj-w8mv，修 `allowed_parameters`/`denied_parameters`，并禁止策略名路径穿越）、policy Control Group 合并、namespace root key 轮换时的 Shamir KEK 覆盖（GHSA-xjrm-7q3h-qvj3）、MySQL `allowAllFiles`、pprof `debug=2`、UI 的 OIDC 重定向。
- 和本 spine 直接相关的修复：
  - `audit/file: Allow successful writes after file reopening`（GH-4575，合入 2026-11-25）。修复前，文件审计设备一次写失败后会关闭并重开文件，但重试仍写旧句柄，导致**此后永远写失败**。2.6.6 早于该修复。
  - `core: Fix panic in generate-root handling when using an expired PGP key`（GH-4724）。
- 来源：<https://github.com/openbao/openbao/releases/tag/v2.7.4>，<https://github.com/openbao/openbao/pull/4575>
- **建议：** Stack 一行注明“最低 2.7.4（含审计文件重开修复 GH-4575）”。WILL-29 测试床是 2.6.2，审计失败相关的验证结果不能直接套到生产版本，第一个 story 的验证要在 2.7.4 上做。

## 2. static seal、self-init、recovery key、generate-root（关键风险）

### 2a. static seal

- **结论：已核实。**
- 文档原文要点：key 必须 32 字节，用作 AES-256-GCM-96；`current_key` 可带 `env://` 或 `file://` 前缀；`current_key_id` 必填；支持 `previous_key`/`previous_key_id` 做 n-1→n 轮换；它本身就是一种 Auto Unseal。
- 文档另有警告：只建议在环境里已有可信来源（如另一个 secret manager）时使用，并强调 key 材料必须正确注入。本 spine 用 TPM 加密的 systemd credential 充当这个可信来源，说得通。
- `file:///run/credentials/openbao.service/<name>` 是普通文件路径，`file://` 语法适用。
- spine 没写 `current_key_id`，它是必填项。
- 来源：`website/content/docs/configuration/seal/static.mdx`（<https://openbao.org/docs/configuration/seal/static/>）

### 2b. 声明式 self-init

- **结论：已核实。**
- 文档原文要点：
  - 必须配合 auto-unseal 使用。
  - 不生成 recovery key，改用“认证后的 recovery key rotation”端点。
  - root token 不返回给调用方，用完即吊销。
- 请求数据可用 `eval_source = "file"` 或 `"env"` 引用文件和环境变量（`concepts/profiles.mdx`），所以 `iac-admin` 证书可以从文件读进 `auth/cert/certs/iac-admin`。
- 来源：<https://openbao.org/docs/configuration/self-init/>，<https://openbao.org/docs/concepts/profiles/>

### 2c. self-init 之后能否补发 recovery key

- **结论：已核实（文档写明）。spine Deferred 里的第一条假设，其“能产出 recovery key”这一半可以去掉“待验证”。**
- `api/system/rotate/index.mdx` 原文要点：作为特例，用声明式 self-init 加 auto-unseal 初始化时，默认没有 recovery share；这时调用 `sys/rotate/recovery/init` 会**立即**按给定的 `secret_shares`/`secret_threshold` 返回新的 key share，因为不存在旧 share。
- `rotate/init.mdx` 也写明：没有 recovery key 时，`sys/rotate/root/init` 不可用，要轮换 root key 改用 `sys/rotate/root`。
- 源码（`internal/vault/logical_system.go` 的 `PathsSpecial.Root`）：`rotate/recovery/*` 不在 sudo 列表里，`rotate/root` 在。所以调用方的策略只需对 `sys/rotate/recovery/init` 有 `update`（读进度再加 `read`），不需要 sudo。
- 源码（`logical_system_generate_root.go`）：seal 支持 recovery key 时（auto-unseal 都支持），generate-root 用的是 recovery 配置。也就是说，补发的 recovery key 正是 generate-root 要用的 share。

### 2d. generate-root 的前提（与 spine 不符）

- **结论：与 spine 的写法不符。**
- AD-4 写的是“应急时用离线托管的 recovery key 执行 `generate-root`”，隐含的意思是：只要有 recovery key 就能拿回控制权。2.7.4 的实际情况是：
  1. **从 v2.6.0 起，`bao operator generate-root` 改调需要认证的 `/sys/generate-root-token/*`**（`commands/operator/generate-root.mdx` 原文；源码 `api/sys_generate_root.go` 确认 CLI 请求的是 `/v1/sys/generate-root-token/attempt` 和 `/update`）。这两个路径不在 `Unauthenticated` 列表里，调用方必须持有 token，并且 token 的策略对这两个路径有 `update`/`read`。
  2. 旧的未认证端点 `/sys/generate-root/*` 已弃用。从 v2.5.3 起，listener 参数 `disable_unauthed_generate_root_endpoints` 默认为 `true`，这些端点被关闭（`configuration/listener/tcp.mdx`、`community/deprecation/unauthed-generate-root.mdx`）。
  3. 弃用说明给出的替代做法是：用有 `sudo` 的 token 调 `auth/token/create` 直接签发 root token。
- 后果：如果真正要应急的场景是“`iac-admin` 证书私钥和 `operator` 密码都用不了”，那么按 spine 现在的写法，光有 recovery key **拿不回**控制权。
- 补发 recovery key 本身（2c）也要先有一个已认证的身份去调用，这一步同样要写清楚由谁做。
- **spine 需改（AD-4，以及 AD-15 的写入方表）：**
  1. 写明应急路径的两种情形：
     - **(a) 还有可用身份：** 用 `operator` 或 `iac-admin` 登录。被授权的策略要么包含 `sys/generate-root-token/*`，再配合 recovery key 执行 `bao operator generate-root`；要么有 `sudo` 能调 `auth/token/create`。
     - **(b) 所有身份都丢失：** 临时加一个只在本机可达的 listener（例如 `unix` listener 或 `127.0.0.1`），设 `disable_unauthed_generate_root_endpoints = false`，重启（auto-unseal 会自动解封）。然后用 curl 调 `/v1/sys/generate-root/attempt` 和 `/update`，提交 recovery key share。拿到 token 后吊销它，并删除这个 listener。注意 CLI 已不走旧端点，所以必须用 curl。
  2. 明确 recovery key 只为情形 (b) 托管，并注明：旧端点已弃用，后续版本可能删除，**每次升级 OpenBao 都要重新确认这条路径还在**（写进“版本升级要单独开 story”的检查项）。
  3. 指定补发 recovery key（`sys/rotate/recovery/init`）的执行者和时机：建议首次部署后由运维者手工执行一次，输出直接进入离线托管，不经过 Ansible 日志。在 AD-15 写入方表里加上这一行。
  4. Deferred 里的这条假设改写为：在 2.7.4 上演练情形 (b)，确认旧端点在 auto-unseal 下接受 recovery key share。
- 顺带说明：`iac-admin` 策略要启用 auth 方法和审计相关路径，需要 `sudo` 能力，因为 `sys/auth/*` 和 `sys/audit/*` 都在 sudo 列表里。这不是本次核查的范围，在 story 里写策略时注意即可。

## 3. cert auth 与 listener 客户端证书

- **结论：已核实。**
- `auth/cert.mdx` 原文要点：
  - 要使用该方法，`tls_disable` 和 `tls_disable_client_certs` 都必须为 false。
  - 客户端证书须带 `ExtKeyUsage` = `ClientAuth` 或 `Any`，可以是自签证书。
  - 登录时客户端在 TLS 握手里出示证书，然后请求 `POST /v1/auth/cert/login`（可附 `name`）。
- `configuration/listener/tcp.mdx` 原文要点：
  - `tls_require_and_verify_client_cert` 默认 `"false"`。
  - `tls_disable_client_certs` 默认 `"false"`。默认行为是有证书时请求客户端出示，但不强制（文档原话：TLS client verification remains optional with default settings）。
  - 所以 AppRole 客户端（Hermes、probe）不带证书也能正常连接。保持这两个参数为默认值即可，spine 不需要改。
- 2.7.3 的安全修复（GHSA-h8fh-pmch-cjww）涉及 standby 转发时的客户端证书头。单节点部署不受影响。
- **小补充（建议写进 story）：** `iac-admin` 客户端证书的有效期一到，所有自动化同时失效，后果与丢失私钥相同。建议在 AD-5 写明证书有效期和轮换方式，或者让 probe 也检查这张证书的剩余天数。
- 来源：<https://openbao.org/docs/auth/cert/>，<https://openbao.org/docs/configuration/listener/tcp/>

## 4. 审计失败行为、声明式 `audit "file"`、SIGHUP

- **结论：已核实。spine 说“OpenBao 文档未写明”，这一点与事实不符，文档有明确说明。**
- `audit/index.mdx` 的 “Blocked audit devices” 一节原文要点：
  - 当没有任何已启用的审计设备能记录请求时，OpenBao 不会响应该请求。
  - 有多个设备时，只要至少一个写成功，请求就能完成。
  - 如果某个设备“阻塞式”失败（写入一直不返回），请求会挂住，直到阻塞解除。
- `configuration/audit.mdx` 原文要点：
  - `audit "<type>" "<path>" {}` 声明的设备在重启和 SIGHUP 时由活动节点启用或禁用。
  - 这类设备不能修改，也不能与 API 创建的设备重名。
  - 从配置里删掉 stanza，设备就会被禁用。
- `audit/file.mdx` 原文要点：
  - 设备本身不做日志轮转，建议用现成工具。
  - SIGHUP 会让 `file` 设备关闭并重新打开文件，轮转后应发 SIGHUP。
  - API 创建 file 设备要 `unsafe_allow_api_audit_creation=true`（默认关），文档也推荐用声明式配置。所以 AD-14 “不用 API 开关”在默认配置下本来就成立。
- **新发现的盲区（需改 spine）：** PR #4575 的描述写明，所有审计设备都失败时，`/sys/health` 仍返回 `200`（上游 issue #762 至今 OPEN）。所以 AD-13 里 probe 的“服务是否健康或处于 sealed”这一项**发现不了**“审计盘满、所有请求被拒”这种故障。
  - 现有规则里能间接发现它的只有两项：probe 每小时一次的快照拉取（这是认证请求，会失败），以及 VM watcher 的磁盘用量检查。最坏情况下要约 1 小时才发现，而且发现时报的是“快照失败”。
  - **建议：**
    1. AD-13 的 probe 健康检查改为至少做一次认证请求（例如 `ops-backup` 的 `auth/token/lookup-self`，或者直接以快照拉取结果为准），并在规则里写明 `/sys/health` 不反映审计故障。
    2. 磁盘告警阈值要先于审计盘写满触发。
    3. 只配一个审计设备时，审计失败就是全站停服。可以考虑声明第二个设备（例如 `file_path = "stdout"` 进 journald），符合文档“强烈建议多个设备”的提示。是否这样做由架构决定，并在 AD-14 里写明取舍。
- Deferred 里“审计写失败时 OpenBao 会拒绝请求”这条假设：文档已写明，可以从待验证假设降为“演练确认”。但必须在 2.7.4 上演练，因为 2.7.4 之前文件设备在失败后无法恢复（见第 1 项）。
- 来源：<https://openbao.org/docs/audit/>，<https://openbao.org/docs/configuration/audit/>，<https://openbao.org/docs/audit/file/>，<https://github.com/openbao/openbao/pull/4575>，<https://github.com/openbao/openbao/issues/762>

## 5. systemd-creds tpm2 + Proxmox vTPM + PBS 跨节点恢复

- **结论：部分核实。机制成立，但有两处规则缺口，“跨节点恢复后还能解密”要靠演练确认。**
- Ubuntu 24.04 的 `systemd-creds(1)` 显示版本为 `255.4-1ubuntu8.19`，原文要点：
  - `--with-key=` 可取 `host`、`tpm2`、`host+tpm2`、`auto` 等。默认 `auto`：有 TPM2 且不在容器里时使用 TPM2，并且可能同时绑定 host key（`/var/lib/systemd/credential.secret`）。spine 指定 `--with-key=tpm2`，只依赖 TPM，不依赖 host key。这一点是对的。
  - **`--tpm2-pcrs=` 不指定时默认绑定 PCR 7**（原文：defaults to PCR 7 only），传空串则不绑定任何 PCR。
  - 加密时输出文件名会作为 credential 名嵌入，解密时名称不一致就失败（可用 `--name=` 显式指定）。所以 `LoadCredentialEncrypted=<name>:<path>` 里的 `<name>` 要和加密时嵌入的名称一致。
  - 用 TPM2 加密的 credential 只能在持有原 TPM2 的机器上解密。
- `LoadCredentialEncrypted=` 和 `systemd-creds` 从 systemd 250 起就有，255 可用。
- Proxmox 侧：
  - 原始补丁（fix #3075，swtpm 支持）的提交说明写明，备份时会把 TPM 的后备文件以只读盘挂进 QEMU，与其他磁盘一致地备份（临时盘名为 `drive-tpmstate0-backup`）；恢复时会处理 `tpmstate0`。除非 `tpmstate0` 设了 `backup=0`，tpmstate 默认在 vzdump/PBS 备份里。
  - swtpm 状态文件里有 TPM 的种子，恢复后就是同一个 TPM。按机制推断，跨节点恢复后可以解密。**没有找到 Proxmox 官方文档写明这一点**，只能靠 AD-2 路径 A 的演练确认。
  - PVE 9 曾有“带 TPM 的 VM 备份卡在 0%”的问题（论坛 thread 170045，2025-08 至 2025-12，staff 已复现，上游修复已评审，但该 thread 里没有确认修复版本）。**建议：** 第一个 story 在 pve0 当前 PVE 版本上对带 vTPM 的测试床实际跑一次 PBS 备份和跨节点恢复。
- bpg/proxmox `0.118.1` 支持 `tpm_state`（`datastore_id`、`version` 默认 `v2.0`）。文档注明：增删 TPM 时 VM 必须停机，provider 会自动关机再开机；改 `version` 需要重建 VM。因此 TPM 应在创建 VM 时就配上。仓库模块默认 `bios = "ovmf"`，满足 TPM 和 PCR 测量的前提。provider 最新版是 `0.126.0`，仓库钉在 0.118.1，不影响本设计。
- **spine 需改：**
  1. **AD-3 写明 PCR 策略。** 默认的 PCR 7 记录 Secure Boot 状态和 db/dbx 等变量。在 VM 里更新 dbx 或 shim，或者恢复到 EFI 变量不同的环境，都可能让 PCR 7 变化，seal key 就解不开，OpenBao 起不来。二选一，并写进规则：
     - (a) `--tpm2-pcrs=`（空），只绑定 TPM，不绑定 PCR。这已经满足“只拿到磁盘镜像不能解封”的威胁模型。
     - (b) 保留 PCR 7，同时把“PCR 变化后用 Ansible Vault 中的 seal key 重新加密”写进运维手册，并让 watcher 或 probe 能发现 sealed 状态（probe 已能发现）。
  2. **AD-2 / AD-5 写明后果：** PBS 备份同时包含磁盘和 tpmstate，所以拿到 PBS 备份就等于拿到了解封能力，PBS datastore 实际上成了 seal key 的托管方。要么接受并写明，要么要求该作业启用 PBS 客户端加密（客户端加密密钥本身又是一份 bootstrap 材料，要放进 AD-5）。
- 来源：<https://manpages.ubuntu.com/manpages/noble/man1/systemd-creds.1.html>，<https://lore.proxmox.com/all/20211004152921.2839809-4-s.reiter@proxmox.com/t>，<https://forum.proxmox.com/threads/backups-hanging-when-vm-has-tpm-device.170045/>，bpg 文档 `docs/resources/virtual_environment_vm.md@v0.118.1`

## 6. lego

- **结论：版本号与事实不符；Cloudflare 支持已核实；v5 CLI 有改名。**
- 版本：`gh api repos/go-acme/lego/releases` 显示最新为 **`v5.10.3`**（2026-12-14）。v5 在 12 月内连续发布了 5.8.2、5.9.0、5.10.0–5.10.3。spine 写的 `5.4.1`（来自 Debian tracker）已落后 6 个次版本。发布资产有 `lego_v5.10.3_linux_amd64.tar.gz` 和 `lego_5.10.3_checksums.txt`，可以按 spine 的约定钉版本并校验 sha256。
- Cloudflare DNS-01（`providers/dns/cloudflare`，v5.10.3 文档）：
  - provider 代码 `cloudflare`。
  - 推荐用 `CF_DNS_API_TOKEN`（别名 `CLOUDFLARE_DNS_API_TOKEN`），需要 DNS:Edit 权限；可选 `CF_ZONE_API_TOKEN`（Zone:Read）。
  - **所有变量都支持 `_FILE` 后缀**，从文件读取值。所以 ACME DNS token 也可以走 `LoadCredentialEncrypted`，以 `CF_DNS_API_TOKEN_FILE=/run/credentials/<unit>/...` 引用，与 AD-3 的做法一致，磁盘上不留明文。
- v5 CLI 变化（`docs/content/migration/cli.md`）：
  - 签发和续期都用 `lego run`，`renew` 子命令已删除。
  - `--renew-hook` 和 `--run-hook` 都改名为 `--deploy-hook`；另有 `--pre-hook`、`--post-hook`。
  - `--days` 改名为 `--renew-days`。
  - hook 的环境变量改名，例如 `LEGO_CERT_PATH` 改为 `LEGO_HOOK_CERT_PATH`，`LEGO_CERT_DOMAIN` 改为 `LEGO_HOOK_CERT_NAME`。
  - 目录结构变了，旧数据要先跑 `lego migrate`。新部署不涉及。
  - 续期 hook 机制成立：`--deploy-hook` 里执行 `systemctl reload` 或 `kill -HUP` 即可。OpenBao 也提供 `tls_auto_reload`，作为不依赖 hook 的替代方案。
- **续期时机与告警阈值冲突（需改 AD-13）：**
  - lego v5 默认动态续期（`cmd/internal/clock/renewclock.go`）：在到期前 lifetime/3 ±5% 时续期。90 天证书约在剩余 25.5–34.5 天时续期，和 probe 的“剩余不到 30 天”告警**正好重叠**，大约一半周期会误报。
  - Let's Encrypt 的 `classic` profile 从 **2027-02-10 起改发 64 天证书**，2028-02-16 起改为 45 天（staging 2026-10-14 起已是 64 天）。64 天证书约在剩余 21 天时续期，30 天阈值会在每个周期都触发。
  - **建议：** AD-13 的证书阈值改为相对值（例如剩余不到 lifetime 的 1/6），或固定一个低于续期点的值（例如 7–10 天）。AD-6 写明续期方式是“lego 默认动态续期”，不手写 `--renew-days`。
- **spine 需改：** Stack 中 lego 改为 `5.10.3`，去掉 `[ASSUMPTION]`；AD-6 注明 v5 的 `lego run` 和 `--deploy-hook`；AD-13 改证书阈值。
- 来源：<https://github.com/go-acme/lego/releases/tag/v5.10.3>，<https://go-acme.github.io/lego/dns/cloudflare/>，<https://go-acme.github.io/lego/migration/cli/>，<https://letsencrypt.org/2025/12/02/from-90-to-45>，<https://letsencrypt.org/2026/10/07/64-day-certs>

## 7. AppRole：`token_num_uses=1`、`token_ttl=60s`、CIDR 绑定

- **结论：已核实。**
- `api/auth/approle.mdx` 和 partial `tokenstorefields.mdx`、`tokenfields.mdx` 原文要点：
  - `secret_id_bound_cidrs`：设置后，只有这些地址段能执行登录。
  - `token_bound_cidrs`：只有这些地址段能登录成功，并把签发的 token 也绑定到这些地址段。
  - `token_num_uses`：token 在有效期内最多可用次数，0 表示不限。需要创建子 token 时必须设为 0。
  - `token_ttl`：token 的有效期。
  - `secret_id_ttl` 和 `secret_id_num_uses` 为 0 时表示不过期、不限次数。
- 登录请求本身不消耗返回 token 的使用次数，之后一次 `GET kv/data/services/<svc>/env` 正好用掉那一次。取值脚本不需要创建子 token，所以 `num_uses=1` 可行。
- 提醒：`token_strictly_bind_ip` 与 `token_bound_cidrs` 互斥，不要同时设。CIDR 区分不了来源（都是 192.168.1.1 SNAT）的问题，spine 已放进 Deferred。
- 来源：<https://openbao.org/docs/api/auth/approle/>

## 8. raft snapshot 需要的 capability

- **结论：已核实。`read` on `sys/storage/raft/snapshot` 就够，不需要 `sudo`。**
- 源码 `internal/vault/logical_system_raft.go`：`storage/raft/snapshot` 的 `ReadOperation` 是取快照，`UpdateOperation` 是恢复。`storage/raft/snapshot-force` 只有 `UpdateOperation`。
- `logical_system.go` 的 sudo 列表（`PathsSpecial.Root`）里没有 `storage/raft/*`。
- API 文档：`GET /sys/storage/raft/snapshot` 以二进制返回快照。
- 路径 B 的补充：
  - 非强制恢复会用当前 seal 校验快照的哈希文件。路径 B 用同一把 static seal key（取自 Ansible Vault）重建，所以普通 `POST /sys/storage/raft/snapshot` 能通过校验，不需要 `snapshot-force`。
  - 如果 seal key 不一致，接口会报 “possibly the snapshot is using a different autoseal key; use the snapshot-force API”。
  - 恢复由 `iac-admin` 执行，其策略需要对 `sys/storage/raft/snapshot` 有 `update`。
  - 恢复会把 self-init 刚建的状态整体替换成快照里的状态（旧的 `iac-admin` 证书配置、`operator` 等）。
  - 建议在 AD-2 路径 B 里写明这两点。
- 2.7.3 修复了“重定向到活动节点时快照输出被丢弃、恢复静默失败”的问题，单节点不受影响。2.7.4 已包含该修复。
- 来源：<https://openbao.org/docs/api/system/storage/raft/>，源码 `internal/vault/logical_system_raft.go@v2.7.4`

## 9. Resend HTTPS API

- **结论：已核实。**
- `POST https://api.resend.com/emails`，头部 `Authorization: Bearer re_...`，必填 `from`、`to`、`subject`。
- 支持 `Idempotency-Key` 头（24 小时有效）。probe 重发邮件时可以用“状态 + 时间窗”作 key，避免重复发送。
- 来源：<https://resend.com/docs/api-reference/emails/send-email>

---

## 需要修改 spine 的清单（按优先级）

1. **AD-4：** 应急 generate-root 的前提改为“有已认证身份”，或者“临时开一个本机 listener 并设 `disable_unauthed_generate_root_endpoints=false`，用 curl 调旧端点”。指定补发 recovery key 的执行者（AD-15）。每次升级都要复核旧端点是否还在。
2. **AD-3：** 明确 `--tpm2-pcrs=`（建议空，即不绑 PCR），或写明 PCR 7 变化后的重新加密流程。
3. **Stack / AD-6：** lego 改为 `5.10.3`，采用 v5 的 `lego run` 和 `--deploy-hook`；Cloudflare token 用 `CF_DNS_API_TOKEN_FILE` 配合 systemd credential。
4. **AD-13：** 证书阈值改为低于 lego 的续期点（LE 自 2027-02 起发 64 天证书）。健康检查要包含认证请求，因为审计全失败时 `/sys/health` 仍返回 200。
5. **AD-2 / AD-5：** PBS 备份含 tpmstate，等于含解封能力。写明接受这一点，或启用 PBS 客户端加密。路径 B 用普通 snapshot restore，并写明恢复会覆盖 self-init 状态。
6. **Stack / Deferred：** OpenBao 写明最低 2.7.4（含 GH-4575）。两条“待验证假设”改为在 2.7.4 上演练确认，其中 generate-root 那条按第 1 项改写。
