---
type: initiative
title: CI-only 执行架构落地
parent: none
sources:
  - _bmad-output/initiative-ci-only-execution/spec-ci-only-execution/SPEC.md
  - _bmad-output/initiative-ci-only-execution/decisions-2026-11-05.md
  - _bmad-output/initiative-ci-only-execution/decisions-2026-11-06.md
  - docs/architecture/ci-only-execution-architecture.md
companions:
  - docs/architecture/ci-only-execution-architecture.md
after: []
risk: high
---

# CI-only 执行架构落地

## Description

把 Proxmox、OCI 的 Terraform 和 Ansible 执行从工作站移到 Jenkins peer，让每次变更都能追溯到同一 Git SHA、精确范围和审批记录。范围按 2026-11-05 的决策收窄：GitHub 保持权威，RemoteCC 继续走 `wsctl`，ESXi 和 NetBox 不在本次内。决策优先于 SPEC 和架构文档，架构文档待更新。

## Outcome

运维者不再从工作站变更受管环境：合并一个同时涉及 Terraform 和 Ansible 的代表性变更后，Jenkins 无需本地命令即可完成全流程（SPEC Success signal）。

## Requirements

- R1 (SPEC CAP-8, decisions-1106 #19–#21): CT110 peer 以 `iac-deploy`、`iac-apps` 两个隔离身份运行，Verify 通过，出站探测证明私有网段只能到声明的主机，首次 Terraform 变更只有 CT110 及其 inventory。
- R2 (SPEC CAP-8, decisions-1106 Watchdog): 运维者可用已验证备份手动恢复 Jenkins，恢复演练在隔离副本上有实测证据；没有已验证备份时，controller 变更和归零都不进行。
- R3 (decisions-1106 #16, #19, architecture AD-4): 运维者在批准前能看到 Proxmox 和 OCI 的真实 plan 预览；Jenkins 没有独立的只读 plan job。上 `pg` 前，proxmox 的预览是 Jenkins 审批前的 plan（Mac 上不能 plan proxmox），oci 在其写者 Mac 上 plan；上 `pg` 后，Mac 用只读角色 `tf_reader` 对真实 state 跑 plan，以验收测试 T2 通过为前提，T2 不过则只用 Jenkins 审批前的 plan。
- R4 (decisions 5): 全部存续 job 都在 peer 上运行并有调度和清理证据，获批后 controller executor 归零，正常 plan、deploy、agent 重连和重复运行都通过。
- R5 (SPEC CAP-1, decisions 1): PR 只验证、不改受管环境；只有不可变 `main` SHA 在绑定计划获批后才进入变更阶段。
- R6 (SPEC CAP-2, decisions 2, architecture AD-4): Jenkins 对 `terraform/proxmox` 和 `terraform/oci` 完成可审计的 plan 和 apply；每个 root 任一时刻只有一个写者（AD-4 写者表），目标 state 在带锁、有备份的 `pg` backend 上。过渡期 proxmox 由 CT107 controller 写本地 state，oci 由 Mac 写。
- R7 (SPEC CAP-3): 部署前独立批准刷新后的 inventory、主机、playbook、tags 和 limit，Verify 通过后流水线才算成功。
- R8 (SPEC CAP-4): Terraform import、state、destroy 和手动 playbook 都使用类型化参数、预览、审批、锁、审计和恢复证据，不存在任意命令入口。
- R9 (decisions 1, 取代 SPEC CAP-6): GitHub `main` 是 Jenkins 唯一的 IaC 代码来源，webhook 必须通过 GitHub 签名校验，且只能请求执行，不能选择代码或命令。
- R10 (decisions 2–3, decisions-1106 #13, architecture AD-1, AD-9): 移交完成后，受管环境变更只由 Jenkins 执行，例外只有 AD-9 记录的 bootstrap 或灾难恢复、AD-1 的 `control-plane` 操作（从 Mac 运行并按 AD-9 格式记录），RemoteCC 的 `wsctl`，以及 oci 交给 Jenkins 之前由 Mac 作为唯一写者（AD-4 过渡期）；本地只读 plan 按 R3 允许，其他本地写操作不允许。
- R11 (decisions-1106 Gitea): Gitea 运行在独立 LXC 上，服务和数据迁移后验证通过，CT107 可以整 CT 恢复。

## Constraints

- 移交完成前，本地执行和合并前真实 dry run 照旧（decisions 3）。
- PR 验证是质量检查，不是安全边界；改动 workflow、`scripts/ci/`、`tests/ci/` 的 PR 在合并时审查；PR 不得获得 mutation 凭据、部署 SSH 身份或 controller 文件系统（SPEC Constraints, decisions-1106 #6）。
- deploy、apps 使用独立非 root 身份、service 和私有 workspace，没有共享可写路径（SPEC Constraints, decisions-1106 #20）。
- Terraform 和 Ansible 分别审批，绑定不可变 SHA、plan 摘要或 inventory 快照、审批人和全局锁；同一运维者可以完成两次审批，但必须是两条独立记录（SPEC Constraints, decisions 4, decisions-1106 #10）。
- 每个 Terraform root 任一时刻只有一个写者；执行前核对写者和 lineage，不允许两份可写 state（architecture AD-4）。`pg` 主机在网关上，任何改动需用户明确授权（architecture AD-16）。
- Secret、原始 plan、tfvars、Vault 密码、OCI 私钥和 state backup 不进 Git、普通日志或持久 workspace（SPEC Constraints）。
- Controller 恢复只使用版本组合匹配、备份后没有生产写入的已验证备份；备份前先排空任务（SPEC Constraints, decisions-1106 #5, Watchdog）。
- 部署密钥存放在 Jenkins Credentials，审批后才注入；Mailer 的 Resend key 是唯一例外（decisions-1106 #17）。
- 取得真实恢复证据、完成全部 job 映射前，controller 保持 bootstrap=2，旧入口不下线（decisions 5）。
- CT110、真实密钥、controller 归零、提交和推送都要单独授权（decisions 授权边界）。

## Done when

- 代表性 Terraform 加 Ansible 变更经 Jenkins 完成计划、两阶段审批、apply、inventory 刷新、deploy 和 verify，全部追溯到同一 SHA。
- CT110 在生产运行，controller executor 为 0，恢复演练有真实证据。
- `terraform/proxmox` 和 `terraform/oci` 都由 Jenkins 完成过一次获批 apply。
- 维护操作只能经受限入口完成。
- `docs/architecture/ci-only-execution-architecture.md` 和 `AGENTS.md` 与上述现状一致。

## Boundaries

- 不做：Gitea 权威迁移和 GitHub 镜像、ESXi、RemoteCC 迁入 Jenkins、NetBox 事件（CAP-5）和 Terraform 接管（CAP-7）、跨节点 HA、HCP remote execution。
- 不把 apply、deploy、发布或其他外部写入当作 PR 验证。
- 私有应用代码归应用所有者，本 initiative 只交付接入契约。
- Must not change: RemoteCC 的 `wsctl` 和 `remotecc-ops` 执行路径。
- Tracer path: PR 验证 → 合并到 `main` → Jenkins peer 计划 → 审批 → apply → inventory 刷新 → 审批 → deploy 和 verify。

## References

- architecture — docs/architecture/ci-only-execution-architecture.md, AD-1 至 AD-12（待按 decisions 更新）
- spec — _bmad-output/initiative-ci-only-execution/spec-ci-only-execution/SPEC.md, CAP-1 至 CAP-8
- decisions — _bmad-output/initiative-ci-only-execution/decisions-2026-11-05.md

## Notes

- Source conflict: SPEC CAP-1、CAP-2、CAP-6 和架构 AD-2、AD-3、AD-4、AD-8、AD-11、AD-12 与 decisions 冲突，以 decisions 为准，等架构更新。
- Decision: 2026-11-05 第一个 epic 是 peer 生产落地（S1–S8）。
- Decision: 2026-11-05 Gitea 继续运行，只退出 IaC 权威，n8n job 仍用它做只读 SCM。
- Decision: 2026-11-05 GitHub Actions 不持有基础设施凭据，webhook 只能请求执行，不能选择代码或命令。
- Decision: 2026-11-05 移交后允许本地只读 plan，不允许写。
- Decision: 2026-11-05 用户同意解除 Jenkins 流水线冻结；本地证据显示 `IaC-Homelab-Pipeline` 已在 2026-10-27 解冻，无需动作，线上现状待登录确认。
- Decision: 2026-11-06 `decisions-2026-11-06.md` 优先于 SPEC 和 11-05 决策：Jenkins 改用标准 agent 流程，去掉 root runner、admission、watchdog 和只读 plan job。recovery 计划和 bootstrap 指南已删除，待按新设计重写；旧版见 Git 历史。
- Source conflict（已解决 2026-12-19）: R6 和 Constraints 里“每个 Terraform root 只对应一个 HCP workspace”，以及架构 AD-4、AD-5 的 HCP preflight 和 HCP 令牌，与 2026-12-09 停用 HCP 后的现状不符；架构已按 2026-12-16 决定更新（#366），R3、R6、R10 和 Constraints 随之修改。
- Decision: 2026-12-16 HCP 停用后改为单写者模型：每个 root 一个写者，另一侧只读副本；目标 state backend 为网关上的 `pg`；proxmox 在 CT110 接手前留在 CT107，state 只迁一次（CT107 文件 → `pg`）；oci 先迁到 `pg` 仍由 Mac 写，`pg` 和 CT110 就绪后写者换成 Jenkins。两份可写 state 已否决（local state 无跨机器锁和同步）。
- Decision: 2026-11-05 给 `/github-webhook/` 加 HMAC secret 并由 Jenkins 校验，列入第一个 epic，排在最前面，因为公网入口当前可能已经在触发流水线。
- Decision: 2026-12-23 用户同意把 proxmox 部署移交给 CT110 放在 Gitea 切换（迁移设计 P2）之后单独做，分成 6（peer 使用 pg state）、8（按改动选择部署范围）和 7（移交窗口），前两张只改仓库。P2 期间部署仍由 CT107 上的 `Jenkinsfile` 执行。
- Decision: 2026-12-26 用户同意在 8 和 7 之间加入 9（修好 caddy、homepage、rustdesk、局域网的 anki 和 netbox 的 playbook，再改归 Jenkins）。
- Source conflict: R9 和 Boundaries 写 GitHub `main` 是唯一代码来源、Gitea 权威迁移不在范围内；而已批准的迁移设计（2026-12-18）会让 Gitea 成为主仓库，且 7 依赖它。Gitea 切换仍由迁移设计负责；R9 和架构 AD-2、AD-3、AD-13 在切换时随 PR-B 更新，7 开始前必须解决。
