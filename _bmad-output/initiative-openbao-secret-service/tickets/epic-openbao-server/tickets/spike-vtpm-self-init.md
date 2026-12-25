---
id: 1
type: spike
title: "验证 vTPM 自动解封、self-init 和应急管理路径可行"
parent: epic-openbao-server
covers: [R5, R11]
after: []
hitl: true
risk: medium
refined: true
---

# 验证 vTPM 自动解封、self-init 和应急管理路径可行

## Description

架构的 AD-3、AD-4 和 AD-14 依赖几项还没在 OpenBao 2.7.4、Ubuntu 24.04 和 Proxmox VE 9 上一起实测过的机制。本 spike 要回答：这些机制照架构写的方式能不能用；不能用的，该怎么改。条目 3（生产密钥材料）和条目 4（证书）等这个答案，之后的角色 story 都照它写。

需要用户做的一步：批准在 pve0 上建临时 VM。

## Approach

1. 用户批准后，在 pve0 上从 `ubuntu-24.04-template` 完整克隆临时 VM `openbao-spike`（规格见 Notes），加上 vTPM v2.0。
2. 安装 OpenBao 2.7.4 并校验下载文件。用一次性测试 CA 给规范名称签发服务端证书，在 VM 的 `/etc/hosts` 里把该名称指向本机。
3. 按 Acceptance Criteria 的顺序逐项实测。每项记下命令、关键输出（去掉密钥、token 和证书私钥）和结论。
4. 某一项不成立时，查明原因，试出可行的改法并实测。没有可行改法就停下，请用户决定。
5. 结果写成附件 `vtpm-self-init-findings.md`，放在 epic 文件夹，并列入 epic 的 `companions`。与架构不符的地方，先改架构和设计文档。

够好的标准：每一项都有“成立”或“不成立及改法”，后面的 story 不用再猜。

## Acceptance Criteria

1. **TPM 依赖已确定**
   Verify: 附件写明模板默认是否带 `libtss2` 的 esys、mu、rc、tcti-device 四个包，缺哪些；装好后 `systemd-creds has-tpm2` 通过。
2. **不绑 PCR 的加密可用，磁盘上没有明文 seal key**
   Verify: 用 AD-3 的命令加密测试 seal key，OpenBao 经 systemd credential 读到它；重启后加密文件仍能解开；在 VM 磁盘上搜不到明文的原始值和 base64 值。
3. **self-init 一次完成，不留 root token**
   Verify: 首次启动后已初始化并 unsealed；`iac-admin` 能用自签客户端证书登录；没有可用的 root token；附件写明证书需要的扩展，以及 self-init 失败后怎样重来。
4. **重启后无人工介入自动解封**
   Verify: 重启 VM 两次，再完全关机后开机一次，每次都自动 unsealed，之前写入的测试值能读回。
5. **recovery key 先核对、后生效**
   Verify: 以 `iac-admin` 身份、带 `require_verification=true` 签发后，未验证的 key 不能用；用错误的值验证被拒绝；用正确的值验证后才生效；附件写明中途放弃后怎样重来。
6. **应急路径只在本机临时开放**
   Verify: 平时在 8200 上调用 `sys/generate-root/attempt` 被拒绝；放入 `emergency.hcl` 并重启后，只有本机 8210 能调用，8200 仍被拒绝；用 recovery key 拿到 root token，修好故意弄坏的 `iac-admin`，再吊销 root token；删除 `emergency.hcl` 并重启后，8210 不再监听。
7. **seal key 能轮换**
   Verify: 换成新的一对、旧的一对配成 previous，重启后自动解封，日志有 `upgrading stored keys` 且没有失败记录；再去掉 previous 重启，仍能解封。
8. **审计写不了就拿不到 secret，恢复后自动正常**
   Verify: 让审计日志写失败后，一次本来允许的读取拿不到 secret；恢复可写后不重启 OpenBao，同一读取成功；附件写明此时 `sys/health` 返回什么。
9. **结论落到等待它的票据能找到的地方**
   Verify: 附件在 epic 的 `companions` 里；不成立的项已改进架构和设计文档，或有用户的决定；附件给出 OpenBao 空闲时的实际内存占用，供条目 9 定规格。

## Boundaries

- 不做：Let's Encrypt 证书、nftables、Tailscale、Ansible 角色（条目 4 至 8）；跨节点恢复 vTPM 和 PBS 备份（epic-openbao-recovery-drills）。
- Must not change: pve0 上的其他 VM 和容器、测试床 VM112/113、`terraform/proxmox` 及其 state、网关、tailnet、DNS。
- 只用一次性测试密钥，不使用任何生产凭据。

## References

- parent — _bmad-output/initiative-openbao-secret-service/tickets/epic-openbao-server/epic-openbao-server.md
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-3、AD-4、AD-14
- docs — https://openbao.org/docs/configuration/seal/static/, Key rotation
- docs — https://openbao.org/docs/configuration/self-init/
- docs — https://openbao.org/docs/api/system/rotate/, Rotation verification
- docs — https://openbao.org/docs/api/system/generate-root/
- docs — https://openbao.org/docs/configuration/audit/

## Notes

- 临时 VM 规格：VMID 129，`192.168.1.129`，2 vCPU，内存固定 2 GB，磁盘 20 GB 和 vTPM 都在 `vmdata`，不设开机自启。2026-12-25 只读核查：pve0 可用内存约 12.9 GB、没有 swap；`vmdata` 剩约 502 GB；129 没有 VM 占用，ping 无响应，仓库里没有引用，也不在网关的 DHCP 范围（150–230）内。121 已有其他计划，不用。
- 撤销：在 pve0 上停掉并销毁 VM 129，磁盘和 vTPM 一起删除。它不进 Terraform，不进任何启用中的 vzdump 作业，没有别的东西依赖它。按 epic 的决定，正常情况下保留到条目 9。
- 官方文档核对（2026-12-25）：`sys/generate-root/*` 从 2.5.3 起默认禁用。2.7.4 的 `bao operator generate-root` 改走需要登录的新接口，所以应急时要直接用 curl 调旧接口。
- 官方文档核对（2026-12-25）：cert auth 的客户端证书必须带 ExtKeyUsage 的客户端认证用途；self-init 首次失败后，OpenBao 会拒绝再次启动，要清空存储重来。
