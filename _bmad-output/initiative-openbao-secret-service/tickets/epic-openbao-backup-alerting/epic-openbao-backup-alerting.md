---
type: epic
title: 快照按时落地，故障和到期有邮件告警
parent: initiative-openbao-secret-service
covers: ["R10", "R12"]
sources: []
companions: []
after: []
refined: false
risk: medium
---

# 快照按时落地，故障和到期有邮件告警

## Description

pve0 宿主上的 `openbao-ops` 角色每小时拉取并验证 raft 快照，存到 rpool，pve2 周期开机时同步；生产 VM 加入 T7910 整机备份；探测程序和 VM 本机 watcher 通过 Resend 发邮件告警。

## Outcome

备份按时落地并经过校验，服务不可用、证书将到期、备份失败时运维者会收到邮件（initiative R10 备份部分、R12）。

## Done when

- rpool 上每小时有一份新的已验证快照，保留策略生效；pve2 在 T7910 周期里同步到了副本；生产 VM 出现在周期的 vzdump 作业中，且已有一份校验通过的 PBS 镜像（路径 A 的前置条件）。
- 服务不可用、证书剩余不到 10 天、快照失败或过期三类告警各实测触发一次，运维者收到了邮件，恢复后状态也正确复位。
- `kv/ops/canary` 由 `openbao` 角色写入，`ops-probe` 能读到它。
- `openbao-ops` 角色能部署到 pve0 以外的宿主（AD-2 路径 A2 要临时部署到 pve2）。
- `deploy-openbao-ops.yml` 的 Verify play 通过。

## Boundaries

- 不做：恢复演练（epic-openbao-recovery-drills）；pve0 整机故障时的告警（已推迟）。
- Touch point: T7910 周期（HA 调度器、vzdump 作业、pve2 同步）— 加入生产 VM 和快照目录。

## References

- parent — _bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md, Requirements
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-12、AD-13、AD-14
- design — docs/architecture/openbao-secret-service.md

## Notes

- Waits on epic-openbao-service-access because: 需要 `ops-backup`、`ops-probe` 身份及其已登记的 secret_id。
