---
type: epic
title: 生产 OpenBao 实例上线并能无人值守重启
parent: initiative-openbao-secret-service
covers: ["R1", "R5", "R11"]
sources: []
companions: []
after: []
refined: false
risk: high
---

# 生产 OpenBao 实例上线并能无人值守重启

## Description

在 pve0 上由 IaC 建成 OpenBao 2.7.4 生产实例：用 vTPM 绑定 static seal 自动解封，声明式 self-init 建立 `iac-admin`，不保留 root token；规范 URL 用公网 ACME 证书，LAN 和 tailnet 都能访问；文件审计在配置文件里声明。它是本 initiative 的平台基线，后面三个 epic 都建在它上面。

## Outcome

运维者有了一台重启无需人工、证书有效、带审计的生产 OpenBao，后续 epic 可以在上面接服务和做备份（initiative R1、R5、R11 日常重启部分）。

## Done when

- 生产 VM 由 Jenkins apply 建成（带 vTPM），由 `deploy-openbao.yml` 部署，Verify play 通过。
- 重启 VM 后无人工介入即 unsealed；全过程没有 root token 留存。
- 从 LAN 和 tailnet 访问 `https://openbao.willfan.me:8200`，证书校验都通过。
- 审计日志在写；审计全部写失败时，一次本来允许的读取拿不到 secret，这一点有实证。
- `kv/`（`cas_required`）、`iac-admin`、`operator` 可用；seal key 与 recovery key 的 YubiKey 和口令两份托管已制作，并经解密核对；recovery key 在核对之后才验证生效；`docs/guides/openbao-operations.md` 已创建并写入托管和 seal key 轮换流程。
- 按 AD-3 的步骤实际轮换过一次 seal key，重启后自动解封。
- Verify play 会检查 `iac-admin` 证书的剩余天数，不足 60 天就失败。

## Boundaries

- 不做：服务身份、取值脚本和 Hermes（epic-openbao-service-access）；快照与告警（epic-openbao-backup-alerting）；恢复演练（epic-openbao-recovery-drills）。
- Touch point: N100 网关 DNS、tailnet ACL 与 split DNS — 改动前需用户授权。
- Touch point: `terraform/modules/proxmox-vm` — 只加可选 `tpm_state`，默认关闭，不改写历史。
- Must not change: WILL-29 测试床 VM112/113。

## References

- parent — _bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md, Requirements
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-1 至 AD-7、AD-14、AD-15
- design — docs/architecture/openbao-secret-service.md

## Notes

- Decision: 2026-12-18 WILL-29 出结果前不整体等待：只有“建生产 VM 并部署”这个 story 挂起，其余先做。
- Decision: 2026-12-18 规范名称的 DNS 和 tailnet 配置归本 epic，作为需要用户授权的人工步骤。
- Decision: 2026-12-18 第一个 story 是在临时 VM 上验证 static seal + vTPM + self-init 和应急 generate-root 路径的 spike。
- Decision: 2026-12-24 spike 还要覆盖：`libtss2` 依赖、recovery key 的 `require_verification` 流程，以及用单独的 `emergency.hcl` 走应急路径（AD-3、AD-4）。
- Unknown: 生产 VM 的 VMID、IP 以及是否复用测试床，等 WILL-29；挂起“建生产 VM 并部署”。
- Unknown: 生产 VM 的 CPU、内存、磁盘，在“建生产 VM 并部署”里决定，以测试床的 2 vCPU / 4 GB / 20 GB 为起点。
