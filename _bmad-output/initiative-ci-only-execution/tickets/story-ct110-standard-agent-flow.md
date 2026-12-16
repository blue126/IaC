---
id: 2
type: story
title: "CT110 去掉 runner，peer 流水线改为标准 agent 流程"
parent: initiative-ci-only-execution
covers: [R1, R4]
after: [1]
refined: true
hitl: false
risk: high
---

# CT110 去掉 runner，peer 流水线改为标准 agent 流程

## Description

落实 2026-11-06 决定第 20 项在 CT110 这一侧的部分：去掉 agent 上的 root runner 链，`Jenkinsfile-peer` 的各阶段直接在 agent 上作为 `sh` 步骤运行，`iac-deploy`、`iac-apps` 两个身份保留。出站规则、标记目录的权限加固、从 Mac 更新的门禁、BOM 插件钉版本放在下一张票（第 3 张）。本票只改仓库，peer 的 job 保持禁用，CT110 不部署。

## Requirements

1. **CT110 上没有 runner 链** (R1)
   **Given** agent 的 role、部署 playbook、peer 流水线和 `scripts/jenkins/`
   **When** 查找 root runner、它的 socket 和 slice、runner 客户端、job 入口、job 网络、隔离探针、交接证据收集，以及只给 runner 用的事务脚本（含 HCP API 调用）
   **Then** 这些都不存在，部署时也不会装、不会启动
   **And** controller 侧还在用的脚本照常保留，包括材料校验、控制公共库和 toolchain 脚本

2. **agent 服务能跑标准流程** (R1, AD-10)
   **Given** 两个身份的 agent 服务定义
   **When** 读它的 unit
   **Then** 不再依赖 runner，也不再以 runner 的就绪文件、隔离文件为启动条件
   **And** 内存上限能容纳同一 cgroup 里的 Terraform 和 ansible-playbook 子进程
   **And** 可写路径只有本身份的 home、workspace、tmp，加上本身份的标记子目录
   **And** 账户仍是非 root；home、workspace、tmp 都是 0700，两个身份之间没有可共同写入的路径

3. **peer 流水线按标准流程运行** (R1, R4, AD-2, AD-4, AD-5)
   **Given** `Jenkinsfile-peer`
   **When** 静态检查它
   **Then** 关闭 lightweight checkout，并保留 `skipDefaultCheckout(true)`；流水线运行时也核对 job 清单记录的这一设置，不一致就停止（决定第 3 项）
   **And** 整个变更过程持有 `lock('iac-global')`；拿到锁之后，用 `git` 解析 `origin/main` 的 head 并取下这个不可变 SHA；正在运行的流水线文件和该 SHA 上的不一致时，停止
   **And** 次序为 plan → Terraform `input` → apply 已保存的 plan → 刷新 inventory → Ansible `input` → ansible → verify；审批的 `timeout` 放在锁里面，`input` 只允许 `iac-approvers`
   **And** 绑定凭据之前，只有确认两个身份的标记都不存在才继续，读不到按存在处理；然后写本身份的标记
   **And** 凭据按阶段用 `withCredentials` 绑定，不跨 `input`；Terraform 调用带 `-lock-timeout`
   **And** 设了 `disableResume()` 和 `disableRestartFromStage()`；清理放在锁里面的 `try`/`finally`
   **And** 只有证明以下几点后才清除标记：workspace 里的 plan、tfvars、凭据文件已删，`TMPDIR` 已清空，本构建没有残留子进程；任何一项证明不了，标记就留着，构建以失败结束

4. **proxmox 仍是 local backend 时，Terraform 阶段失败关闭** (R1, AD-1)
   **Given** `terraform/proxmox` 仍是 CT107 上的 local backend，guard 也还在
   **When** peer 流水线走到 Terraform 阶段
   **Then** 在 init 和 plan 之前就失败，并说明要先切到共享 backend
   **And** 绝不在 CT110 上对着空 state 做 plan，也不通过网络去拷 CT107 上的 state

5. **job 清单不再有 HCP 凭据和 runner 字段** (R1, AD-5, AD-10)
   **Given** `ci/agent-jobs.yml`
   **When** CI 校验它
   **Then** 校验覆盖到嵌套的各阶段凭据
   **And** 清单里没有 HCP 凭据，没有 runner 专用字段；Terraform 阶段只有 Proxmox 部署凭据；peer 的 job 记录了关闭 lightweight checkout
   **And** peer 的各个 job 都是 `enabled: false`
   **And** 下列任一情况都让 CI 失败：job 引用 HCP 凭据、引用不存在的流水线文件、绑定了节点却不是那两个身份之一（Webhook-Router 的 `node: null` 合法）、`enabled` 不是布尔值

6. **锁名有 CI 检查** (AD-4)
   **Given** 仓库里所有 Jenkinsfile
   **When** CI 检查
   **Then** 凡是调用 `lock(...)` 的，锁名都必须是字面量 `iac-global`；peer 流水线必须调用它
   **And** 现行的 `Jenkinsfile` 和 Webhook-Router 流水线不受这条检查影响

7. **验证照常通过**
   **Given** 本票改动
   **When** 在 Linux CI 上跑 repo-validation（含 `tests/ci/` 下的 Jenkins 契约测试、ansible syntax-check、ansible-lint、`terraform fmt -check` 和 `validate`）
   **Then** 全部通过
   **And** 导入了被删脚本的测试只删 runner 链的用例，admission、watchdog、gateway 和 controller 的用例保留，不放宽
   **And** 第 3 到第 6 条的新行为都有对应测试

## Boundaries

- Must not change: `terraform/proxmox` 的 backend、state 位置和 guard；在 pg 共享 backend 就绪前，`terraform/proxmox` 只在 CT107 的 controller 上运行。
- Must not change: CT110 在 `terraform/proxmox` 里的资源参数；`jenkins-agent.tf` 只改注释，不加 import 块。
- Must not change: `Jenkinsfile`（CT107 上现行的 IaC-Homelab-Pipeline）和 Webhook-Router 的行为。
- Must not change: CT107 上的 admission（jenkins-plan-gateway role）、watchdog（jenkins-watchdog role）、`jenkins` role 和它们的测试；它们在仓库里留下的对 CT110 runner 的引用，由 controller 侧的下一个 story 清理。
- Touch point: 本票去掉 unit 里只放行 CT107 的 `IPAddressAllow`，出站限制由第 3 张票的 nftables 接上。第 3 张完成之前，CT110 不部署，也不接收真实凭据（AD-10）。
- Must not change: 任何部署、apply、凭据和 controller 配置；本票只改仓库。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements R1、R4
- predecessor — _bmad-output/initiative-ci-only-execution/tickets/story-remove-read-only-plan-path.md
- decision — _bmad-output/initiative-ci-only-execution/decisions-2026-11-06.md, 结构决定第 20 项，逐项第 3、16 项，中等问题 R-11
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-2、AD-4、AD-5、AD-10
- state — terraform/proxmox/versions.tf, backend 和 `state_host_guard`（HCP 自 2026-12-09 停用后的现状）

## Notes

- Decision: 2026-12-16 controller 侧的 admission 和 watchdog 另开 story；本票只做 CT110。
- Decision: 2026-12-16 `Jenkinsfile-peer` 写完整骨架并保持禁用：范围先用 job 清单里固定的 `root:proxmox`、`service:n8n`；切到 pg 时要改 backend、guard、第 4 条的失败关闭，还有 inventory 刷新（`scripts/refresh-terraform-state.sh` 在 CT110 上会走 SSH 去读 CT107 的 state），这些都归 pg 那张票。execution map、水位和 manifest helper 另开票。
- Decision: 2026-12-16 CT110 这次不准备 OCI 凭据。
- Decision: 2026-12-16 代码里不带 CT110 的 import 块。
- Decision: 2026-12-16 经 agy 审核后，用户决定把原来的一张票拆成第 2、3 张。
- Source conflict: HCP 相关的冲突记在 initiative Notes 里；本票不引用 HCP。
- Extra check (high risk): 合并前人工通读一遍 `Jenkinsfile-peer` 里锁、`input` 和 `try`/`finally` 的嵌套结构。
- Open question: 线上 CT110 是否已经装过 runner。若已装，部署时要另行授权卸载。
- 涉及位置（供实现参考）：`Jenkinsfile-peer`、`ci/agent-jobs.yml`、`ansible/roles/jenkins-agent`（含 `templates/jenkins-agent.service.j2`）、`ansible/playbooks/deploy-jenkins-agent.yml`、`ansible/tests/jenkins-agent/`、`terraform/proxmox/jenkins-agent.tf`；删除 `scripts/jenkins/` 下 job-runner、runner-client、job-entry、job-network、isolation-probe、collect-handoff-evidence、transaction；保留 validate-materials、control、toolchain、prepare-toolchain 和 controller 脚本；导入了被删脚本的测试有 `tests/ci/` 下 jenkins-peer-test、jenkins-peer-repair-test、jenkins-role-fixture-test、jenkins-runner-boundary-test、jenkins-inventory-scope-test、jenkins-proc-root-test，可以原地删用例；另改 jenkins-agent-jobs-test；同步更新 `scripts/ci/validate-repository.sh` 和 `scripts/ci/validate-ansible.sh` 里的测试清单。
