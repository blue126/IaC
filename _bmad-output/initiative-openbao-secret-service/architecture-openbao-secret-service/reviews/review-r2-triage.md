# 第二轮评审：核实与分级

> 评审对象：重写后的架构终稿，`main` 的 `c83d0290`。日期：2026-12-24。
> 输入：[清单评审](review-r2-architecture-rubric.md)、[一致性对抗评审](review-r2-architecture-consistency.md)、[技术核查](review-r2-tech-currency.md)。
> 三方结论：修正后通过、否决、修正后通过。
> 核实后的结论：**修正后通过**。总体设计不用重来，但下面 4 条高优先级问题要在拆 epic 1 的 story 之前改进架构。

> 处理：2026-12-24 按用户决定改入架构，“高”“中”“低”各条都已落到对应 AD。改后没有再送审。

“依据”一栏写明核实方式。没有写“源码”或“主机”的，是对照文档推理得出，没有实测。

## 高

| # | 问题 | 涉及 | 依据 | 建议修正 |
| --- | --- | --- | --- | --- |
| H1 | recovery key 丢了不能用同一流程重新生成。`sys/rotate/recovery/init` 只在还没有 recovery key 时直接返回新 key；已有 key 时必须先提供旧 key。首次签发若没启用验证，响应丢失就等于 key 丢失。 | AD-4、AD-15 | 2.7.4 源码 `rotate.go` 的 `rotateRecoveryNoKeyShares` | 首次签发用 `require_verification=true`，两份托管都解密核对后再提交验证；写明份数和门限；AD-15 改为“轮换需要旧 key，丢失后不能补发” |
| H2 | seal key 轮换后，旧快照仍要用旧 key 和对应的 key id 才能恢复，而架构没要求保留旧 key，也没要求同步更新离线托管。 | AD-2、AD-3、AD-5、AD-12 | static seal 源码：未知 key id 直接报错 | key 与 key id 成对保存；旧的一对保留到 pve0 和 pve2 上用它生成的快照全部过期；每次轮换都同步更新两份托管 |
| H3 | 路径 A 边界不清。它一律恢复到 pve2，但 pve0 还在线时没说快照怎么复制过去；也没说在 pve2 运行期间由谁做快照和告警（两者都在 pve0 宿主上）、怎么防止 pve2 被关机、怎么迁回。 | AD-2、AD-12、AD-13 | 两路评审独立指出前半部分；后半部分为核实时补充 | pve0 宿主在线时原地恢复到 pve0；pve0 整机损失才恢复到 pve2。补上：pve2 开机、首个 PBS 镜像为前置条件、`keep_on`、临时快照与探测、迁回步骤 |
| H4 | `ops-backup`、`ops-probe` 的 secret_id 没有签发、入库和轮换流程。现有签发 tag 只接受 `service_id`，而它不能以 `ops-` 开头。 | AD-5、AD-9、AD-15 | 架构原文；AppRole 文档有 `custom-secret-id` 接口 | 在 Ansible Vault 里生成 secret_id，由 `openbao` 角色经 `custom-secret-id` 写入，`openbao-ops` 角色只负责交付；AD-15 加一行；`ops-probe` 也写明绑定 `192.168.1.50/32` |

## 中

| # | 问题 | 涉及 | 依据 | 建议修正 |
| --- | --- | --- | --- | --- |
| M1 | 路径 B 从 Mac 新建 VM，但 `terraform/proxmox` 的守卫不允许在 Mac 上 plan。pve0 整机损失时 Jenkins（CT107）也不在。 | AD-2 | `terraform/proxmox/versions.tf` 的 `state_host_guard` | 写明用 `qm` 手动建 VM，Jenkins 恢复后再 import 对账 |
| M2 | 快照里的 `iac-admin` 证书可能早于最近一次轮换，恢复后用当前证书登录不上。`operator` 密码和 `ops-*` 凭据同理。 | AD-2、AD-15 | 推理：恢复会替换全部存储 | 旧证书保留到相关快照过期；登录失败时转 AD-4 应急路径 |
| M3 | 应急 generate-root 写得不够。开关按 listener 生效；新增 listener 要重启，SIGHUP 不够；重跑 Ansible 会覆盖临时配置。 | AD-4、AD-14 | 按 listener 生效已看源码 `handler.go`；要重启来自技术核查 | 开关只写在新的 loopback listener 里，用单独的配置文件，写明两次重启、TLS 用法，并要求期间不跑 Ansible |
| M4 | AD-15 让签发 tag “先装新的再吊销旧的”，又说凭据文件由服务所有者写，两行冲突。 | AD-15 | 架构原文 | tag 只签发；所有者装好并确认后，再单独执行一次吊销 |
| M5 | systemd 255 的 TPM2 功能需要 `libtss2-rc`，Ubuntu 24.04 云镜像默认没有。 | AD-3 | 技术核查读了镜像清单；仓库模板未查 | 角色显式安装 libtss2 相关包，加密前检查 `systemd-creds has-tpm2` |

## 低

- AD-14：`audit` stanza 要写类型和路径两个标签（文档已核对）。
- AD-14：审计写失败时，被拒绝的请求不保证有记录；演练要用允许的读取来测。
- AD-2：snapshot restore 的 API 先返回、后执行，要轮询到恢复完成（源码已核对）。
- AD-2：恢复前检查 pve2 的 libtpms 和 qemu-server 不低于 pve0。
- AD-3：模块变量要显式传 `tpm_state` 的 `datastore_id`。
- AD-5：把 age 和 age-plugin-yubikey 的版本写进 Stack。
- AD-5：systemd credential 清单漏了 watcher。
- AD-6：补一句 ACME 长期不可用、证书过期时怎么办。
- AD-10：凭据不能出现在 curl 的命令行参数里。
- AD-12：写明日快照由小时快照提升而来。
- AD-12：给 `rpool/openbao-snapshots` 设 quota。
- AD-16：两个新 playbook 要登记到 CI-only 架构要求的 execution map（该文件目前还不存在）。
- Stack：补上 Let's Encrypt 2028 年起默认 45 天证书。
- Deferred 和 `sources`：仍引用已作废的网关迁移（AdGuard 重写）。initiative 里也有一处。

## 不采纳或降级

| 评审意见 | 处理 | 原因 |
| --- | --- | --- |
| 路径 A 恢复到 pve2 违反“只在 pve0”（严重） | 降为 H3 | 这是有意的故障切换，问题在于边界没写清 |
| `ops-*` 凭据没有写入方（严重） | 降为 H4 | 缺口属实，改一处规则即可补上 |
| 快照放在 91% 占用的单盘上（高） | 降为低 | 2026-12-24 主机实读：`rpool` 可用 58.4 GB，占用主要来自 Time Machine 预留；预计快照很小（未实测）。需要两个池同时坏才会同时丢失 |
| pve2 的 libtpms 可能太旧（高，有条件） | 降为低 | 2026-12-24 主机实读：两台都是 libtpms0 0.10.2、qemu-server 9.2.24 |
| watcher 有两个所有者（高） | 不采纳 | 两个 epic 共用同一个 `openbao` 角色，且按顺序执行 |

一致性评审还声称 `ansible/roles/` 是空的，这不属实（现有 24 个条目）。它的其他结论都单独核对过，没有直接采信。

## 没有验证的

- 跨节点恢复后 vTPM 能否解密，仍要靠演练。
- Ubuntu 模板里是否已有 `libtss2-rc`。
- OpenBao 实际看到的 Hermes 源地址。
