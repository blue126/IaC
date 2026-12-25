---
type: epic
title: 服务按统一契约取自己的 secret，Hermes 首个接入
parent: initiative-openbao-secret-service
covers: ["R2", "R3", "R4", "R6", "R7", "R8"]
sources: []
companions: []
after: []
refined: false
risk: medium
---

# 服务按统一契约取自己的 secret，Hermes 首个接入

## Description

用 inventory 里的 `openbao_services` 清单生成各服务的 AppRole 和只读策略，在 `openbao` 角色里单独定义 `ops-backup`、`ops-probe`；服务的 secret_id 用两个固定 tag 分别签发和吊销；发布 `openbao-env-fetch` 取值脚本和接入规范；Hermes 作为第一个接入方完成取值验证。

## Outcome

新服务按一份接入规范就能拿到只属于自己的 secret；Hermes 能在 3 秒内取到 `API_SERVER_KEY`（initiative R2–R4、R6–R8）。

## Done when

- 服务清单生成的 AppRole 和策略与清单一致；越权读取被拒绝；从清单删除一项后，它的 secret_id 失效。
- 在 Hermes 的实际源地址和容器内，用它的凭据运行 `openbao-env-fetch`，3 秒内输出 `API_SERVER_KEY=...`；缺键、超时、凭据错误时 stdout 为空且退出码非零。
- `ops-backup`、`ops-probe` 的 secret_id 已从 Ansible Vault 登记到 OpenBao，两个身份都能从 pve0 宿主登录，策略各只有 AD-9 写明的那一条。
- Hermes 的凭据已交付给 Hermes 项目。
- `docs/guides/openbao-client-onboarding.md` 已发布；`openbao-operations.md` 追加了签发、写入、轮换、吊销的流程和记录格式，以及恢复快照后的对账步骤（AD-11），并按流程实际轮换、吊销过各一次。

## Boundaries

- 不做：Hermes 侧的切换和 N100 上旧明文的删除（Hermes 项目执行，作为外部交接跟踪）。
- Must not change: epic-openbao-server 建立的 `iac-admin` 管理权限。

## References

- parent — _bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md, Requirements
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-8 至 AD-11、AD-15、AD-16
- design — docs/architecture/openbao-secret-service.md

## Notes

- Waits on epic-openbao-server because: 需要运行中的实例、`iac-admin` 与 `operator` 身份、`kv/` 挂载。
- Decision: 2026-12-18 本 epic 完成线到“Hermes 容器内取值成功、凭据已交付”为止；Hermes 切换和明文删除作为外部交接。
- Open question: `openbao_services` 按架构放在 `group_vars/openbao/`，但 `Jenkinsfile` 不会因 `group_vars` 的改动部署 `deploy-openbao.yml`；签发和吊销 secret_id 的 tag 也没有 Jenkins 入口。细化本 epic 时定；清单可以改放 `host_vars/openbao.yml`。
