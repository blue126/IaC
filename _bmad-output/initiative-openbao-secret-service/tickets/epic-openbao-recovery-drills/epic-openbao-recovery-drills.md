---
type: epic
title: 各条恢复路径和应急路径经实测演练
parent: initiative-openbao-secret-service
covers: ["R9", "R10", "R11"]
sources: []
companions: []
after: []
refined: false
risk: high
---

# 各条恢复路径和应急路径经实测演练

## Description

按 AD-2 对路径 A1（pve0 就地恢复）、A2（在 pve2 上恢复并迁回）和 B（从零重建）各演练一次并计时；实测应急 generate-root，并从两份密码管理器备份取用 key；把演练步骤和记录写进运维手册。

## Outcome

单机故障和从零恢复都有经过实测的步骤和耗时（initiative R9、R10 演练部分、R11 恢复部分）。

## Done when

- 路径 A1 演练：在 pve0 上恢复整机并应用最新快照后读到预置标记，并记录耗时。
- 路径 A2 演练：从 pve0 不可用开始计时，到客户端经规范 URL 读到预置标记为止，耗时在 RTO 目标内；跨节点 vTPM 能解密并自动解封；在 pve2 上运行期间快照和探测照常，并能迁回 pve0。
- 路径 B 演练：从零重建后读到预置标记，并记录耗时。
- 至少一次演练在快照之后签发 secret_id、写入 secret 值、吊销 secret_id 各一次，恢复后按 AD-11 对账，结果与恢复前一致。
- 应急 generate-root 在 2.7.4 上实测可用，用完吊销 root token；Bitwarden 和 Apple 密码两份备份都能取出，且内容一致。
- 每次演练后，生产实例、Terraform state 和 inventory 都恢复一致；`openbao-operations.md` 写入了步骤和演练记录。

## Boundaries

- 不做：多节点 HA、异地副本（已推迟）。
- Must not change: 演练不得影响生产客户端；演练实例使用独立地址和 inventory。

## References

- parent — _bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md, Requirements
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-2、AD-4、AD-5、AD-11
- design — docs/architecture/openbao-secret-service.md

## Notes

- Waits on epic-openbao-server because: 需要 seal key 和 recovery key 的密码管理器备份。
- Waits on epic-openbao-service-access because: 需要运维记录的格式和恢复后的对账步骤。
- Unknown: Jenkins 的 `import` 维护模式还没建成（CI-only 架构交付）；没建成时，路径 B 演练建的 VM 用完即删，不纳入 state。
- Waits on epic-openbao-backup-alerting because: 需要已验证的快照和 pve2 同步副本。
