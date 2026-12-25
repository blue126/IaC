# 验证结果：vTPM 自动解封、self-init 和应急管理路径

2026-12-25 在 pve0 的临时 VM 129（`openbao-spike`）上实测，对应条目 1。所有密钥都是一次性测试密钥。

环境：Proxmox VE 9.3.1，swtpm 0.10.2，Ubuntu 24.04.5（内核 6.8.0-163，systemd 255.4-1ubuntu8.19），OpenBao 2.7.4 官方 deb（SHA-256 `7798f67147dbde874f3169ded29fa1fb9978034a5eda2f03c190e2f8e4361816`）。

**总结论：架构选的机制都能用。** 有一处顺序必须补上（先有 recovery key，才能轮换 seal key），一处判断标准会误报，其余是角色实现时要照做的细节。

| # | 验证项 | 结论 |
|---|---|---|
| 1 | TPM 依赖 | 成立；模板只缺 `libtss2-rc0t64` |
| 2 | 不绑 PCR 加密，磁盘无明文 | 成立 |
| 3 | self-init，不留 root token | 成立 |
| 4 | 重启后自动解封 | 成立 |
| 5 | recovery key 先核对后生效 | 成立 |
| 6 | 应急路径 | 成立 |
| 7 | seal key 轮换 | 有条件成立：必须先有 recovery key；成功的判断标准要改 |
| 8 | 审计写不了就拿不到 secret | 成立 |

## 1. TPM 依赖

模板已带 esys、mu、tcti-device，缺 rc。装之前 `systemd-creds has-tpm2` 输出 `partial`、`-libraries`，返回码 16；装 `libtss2-rc0t64` 后输出 `yes`，返回码 0。角色仍应显式安装四个包，不依赖模板。

## 2. 加密与明文

`systemd-creds encrypt --with-key=tpm2 --tpm2-pcrs= --name=<名称>` 生成的文件在换内核、重启和关机后都能解开。OpenBao 从 `/run/credentials/openbao.service/`（tmpfs）读到 32 字节的 key。扫描整块 20 GB 磁盘，原始值、base64、hex 都是 0 次；同一次扫描能找到 `server.hcl` 里的对照文本。

加密文件绑定了名称，改名后拒绝加载：`Embedded credential name ... does not match filename ..., refusing.` 所以 credential 要按 key id 命名（`openbao-seal-key-<key id>`），轮换时旧的一份不用重新加密。

## 3. self-init

- 首次启动后已初始化并 unsealed，临时 root token 被吊销，现存 token 里没有 root 策略。
- `iac-admin` 用自签证书能登录。证书必须有客户端认证用途（`extendedKeyUsage=clientAuth`）：只有 `serverAuth` 的证书能登记成功，但登录时才被拒绝，所以要在生成时就检查。
- 没登记的证书被拒绝。
- self-init 失败后改正配置再启动也没用，报 `self-initialization failed: refusing to unseal`。要清空数据目录才能重来。

## 4. 重启

两次重启、一次完全关机后开机，每次都在开机后约 13 秒自动 unsealed，测试值能读回。

## 5. recovery key

- 没有旧 key 时，`sys/rotate/recovery/init` 直接返回新 key 和 `verification_nonce`。
- 未验证的 key 不能授权生成 root token。验证时给错值被拒绝（`incorrect key shares supplied`），状态仍是等待验证。
- 中途放弃：`DELETE sys/rotate/recovery/init`，再重新 `init`。只删 `verify` 不够，轮换仍在进行中。放弃的 key 之后不能用。
- 已有 key 时，必须先用旧 key 调 `update`，旧 key 错误会被拒绝。

## 6. 应急路径

- 平时在 8200 上调 `sys/generate-root/attempt` 返回 405。
- 放入 `emergency.hcl` 后只发 SIGHUP 不会打开 8210，必须重启。
- 重启后只有 `127.0.0.1:8210` 能调用；8200 仍返回 405，从 VM 的内网地址连不上 8210。
- 用 recovery key 拿到 root token，修好故意删掉的 `iac-admin` 角色，吊销 root token，删除 `emergency.hcl` 并重启后，8210 不再监听，root token 数为 0，数据还在。
- 2.7.4 的 `bao operator generate-root` 走需要登录的新接口，应急时要用 curl 调旧接口。返回的 `encoded_token` 是 base64，要和 `otp` 逐字节异或才得到 token。

## 7. seal key 轮换

**没有 recovery key 时，轮换不会生效。** 配好 current 和 previous 后能正常启动，但日志是 `post-unseal upgrade seal keys failed: error="no recovery key found"`，存储仍用旧 key 加密。此时撤掉旧 key，OpenBao 就保持 sealed：`unknown key id for data`。配回旧 key 能恢复；旧 key 要是已经删了，数据就打不开。

有 recovery key 时轮换成立：撤掉 previous 重启后仍能解封，recovery key 也继续可用。共成功轮换两次。

**日志里总有一次失败记录，不代表轮换失败。** 单节点启动时，第一次尝试发生在选主之前，报 `node is not the leader`；`acquired lock, enabling active operation` 之后会重试并成功。可靠的判断方法：

1. `acquired lock` 之后有 `upgrading stored keys`，且再没有 `upgrade seal keys failed`；
2. 保留 previous 再重启一次，日志里不再出现 `upgrading` 和 `upgrade seal keys failed`。

## 8. 审计

- 正常读取有记录：身份 `cert-iac-admin`、时间、路径、来源地址，值是 HMAC。
- 两种故障都实测过：日志所在文件系统写满；日志文件打不开。本来允许的读取都返回 500 `internal error`，不带 secret；登录也被拒绝。
- 恢复可写后，不重启、不重载，同一读取立即成功。
- 故障期间 `sys/health` 仍返回 200、`sealed: false`，只查健康状态发现不了。

## 角色实现要照做的细节

- **官方 deb 的默认配置**：
  - 自带 `/etc/openbao/openbao.hcl`，会监听 `0.0.0.0:8200` 并使用另一种存储。按目录加载配置时必须删掉它；删掉后重装同版本不会恢复。
  - 自带的 systemd 单元只加载这一个文件，且以它存在为启动条件，所以 drop-in 要同时覆盖 `ExecStart` 和 `ConditionFileNotEmpty`。
- **配置目录归 root**：deb 把 `/etc/openbao` 设为 `openbao` 用户所有。改为 `root:openbao`、0750，服务进程就不能自己放入 `emergency.hcl`。
- **重启次数限制**：自带单元在 60 秒内最多启动 3 次，超过后报 `start-limit-hit` 并停在失败状态。连续手动重启前先 `systemctl reset-failed openbao`。
- **`/etc/hosts`**：Proxmox 的 cloud-init 带 `manage_etc_hosts: true`，每次开机重写 `/etc/hosts`。要让规范名称指向本机，得同时写进 `/etc/cloud/templates/hosts.debian.tmpl`；在 `/etc/cloud/cloud.cfg.d/` 里关掉它不起作用。
- **集群端口 8201** 默认监听所有地址。单节点在 listener 里设 `cluster_address = "127.0.0.1:8201"` 后只监听本机，启动和解封正常。
- **首次启动**：模板首次开机会做一次完整系统升级，用了约 4 分钟，并要求重启。部署要等 cloud-init 结束再开始。

## 内存占用（供条目 9 定规格）

OpenBao 空闲时常驻内存约 116 MB，数据目录 380 KB；整台 VM 已用约 334 MB（分配 2 GB）。没有测负载下的占用。

## 没有验证的

跨节点恢复后 vTPM 能否解密、PBS 备份带 TPM 的 VM（epic-openbao-recovery-drills）；Let's Encrypt、nftables、Tailscale（条目 4 至 8）；恢复用旧 seal key 加密的快照；升级到更高的 OpenBao 版本。
