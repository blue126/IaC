---
type: epic
title: 两条恢复路径和应急路径经实测演练
parent: initiative-openbao-secret-service
covers: ["R9", "R10", "R11"]
sources: []
companions: []
after: []
refined: false
risk: high
---

# 两条恢复路径和应急路径经实测演练

## Description

按 AD-2 对路径 A（在 pve2 上做 PBS 整机恢复、回放快照、对账）和路径 B（从零重建）各演练一次并计时；实测应急 generate-root 和 YubiKey 托管解密；把演练步骤和记录写进运维手册。

## Outcome

单机故障和从零恢复都有经过实测的步骤和耗时（initiative R9、R10 演练部分、R11 恢复部分）。

## Done when

- 路径 A 演练：从 pve0 不可用开始计时，到客户端经规范 URL 读到预置标记为止，耗时在 RTO 目标内；跨节点 vTPM 能解密并自动解封。
- 路径 B 演练：从零重建后读到预置标记，并记录耗时。
- 应急 generate-root 在 2.7.4 上实测可用，用完吊销 root token；YubiKey 和口令两份托管都解密成功。
- 每次演练后，生产实例、Terraform state 和 inventory 都恢复一致；`openbao-operations.md` 写入了步骤和演练记录。

## Boundaries

- 不做：多节点 HA、异地副本（已推迟）。
- Must not change: 演练不得影响生产客户端；演练实例使用独立地址和 inventory。

## References

- parent — _bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md, Requirements
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-2、AD-4、AD-5、AD-11
- design — docs/architecture/openbao-secret-service.md

## Notes

- Waits on epic-openbao-server because: 需要 seal key 和 recovery key 的托管文件。
- Waits on epic-openbao-service-access because: 需要轮换和吊销记录的格式（恢复后要重放）。
- Waits on epic-openbao-backup-alerting because: 需要已验证的快照和 pve2 同步副本。
