---
id: 5
type: story
title: "控制器侧去掉 admission、watchdog 和签名恢复门禁"
parent: initiative-ci-only-execution
covers: [R1, R2]
after: [2]
refined: true
hitl: false
risk: medium
---

# 控制器侧去掉 admission、watchdog 和签名恢复门禁

## Description

落实 2026-11-06 决定“结构决定”和 Watchdog 一节在 CT107 这一侧的部分：CT110 侧已在第 2 张票完成。删除从未部署的 admission（`jenkins-plan-gateway` role）和 watchdog（`jenkins-watchdog` role）及只为它们存在的脚本和测试；`jenkins` role 改动控制器配置时，不再要求 watchdog、签名的恢复演练证据和 `/opt/jenkins-recovery` 下的门禁脚本，改为要求 AD-9 的人工授权和备份记录。CT107、CT110 上都没有部署这些组件（2026-12-21 核对），本票只改仓库。

## Requirements

1. **仓库里没有 admission 和 watchdog** (R1)
   **Given** `ansible/roles/`、`scripts/jenkins/`、`ansible/tests/` 和 `tests/ci/`
   **When** 查找 admission、watchdog、plan gateway 的 role、服务模板、脚本和测试夹具
   **Then** 都不存在，任何 playbook 和夹具也不引用它们
   **And** agent 侧仍在用的共用控制库保留，`deploy-jenkins-agent.yml` 的语法检查和 lint 照常通过

2. **控制器配置改动只要求 AD-9 授权和备份记录** (R2)
   **Given** `deploy-jenkins.yml` 要改动控制器配置（CasC、服务覆盖、插件）
   **When** 没有提供改动授权或备份记录标识
   **Then** 在写入任何文件之前失败，并说明需要 AD-9 授权和已校验的备份
   **And** 提供两者时照常写入，不再要求 watchdog 就绪、恢复演练证据或 watchdog 包哈希，也不再部署或执行 `/opt/jenkins-recovery` 下的门禁脚本

3. **配置不变时不需要授权**
   **Given** 控制器上的 CasC、服务覆盖和受管插件与仓库一致
   **When** 运行 `deploy-jenkins.yml`
   **Then** 不进入写入路径，也不要求授权或备份记录；是否一致不再取决于 `/opt/jenkins-recovery` 下的脚本

4. **Webhook-Router 不受影响**
   **Given** 2026-11-06 决定提到 admission 里有 Webhook-Router 用到的校验
   **When** 删除 admission
   **Then** 每一项校验都说明了去向：已由 Jenkinsfile、job 清单或 CI 覆盖，或不再需要，写进本票 Notes
   **And** Webhook-Router 的 job 定义和流水线不变

5. **验证照常通过**
   **Given** 本票改动
   **When** 运行 repo-validation（含 `tests/ci/` 下 Jenkins 契约测试、ansible syntax-check 和 ansible-lint）
   **Then** 全部通过；删掉的只是只针对已删组件的测试用例，其余用例保留且不放宽
   **And** 合并前从 Mac 对 CT107 运行 `deploy-jenkins.yml --check --diff`，结果写进本票 Notes：不报错，且不进入写入路径；若进入写入路径，说明是哪项配置不一致

## Boundaries

- Must not change: `Jenkinsfile`、`Jenkinsfile-peer`、`ci/agent-jobs.yml` 的行为。
- Must not change: CT110 的 `jenkins-agent` role 及其共用控制库。
- Must not change: `upgrade-jenkins.yml` 和 `jenkins` role 的升级任务（它们有自己的门禁）。
- Must not change: 首次安装（bootstrap）路径对已有控制器的拒绝。
- Touch point: 架构文档 AD-11 的文字不在本票更新，另行处理。
- Must not change: 任何部署或控制器写入；`--check --diff` 是唯一接触现网的步骤，且只读。

## References

- parent — _bmad-output/initiative-ci-only-execution/initiative-ci-only-execution.md, Requirements
- decision — _bmad-output/initiative-ci-only-execution/decisions-2026-11-06.md, 结构决定、第 20 项、Watchdog
- sibling — _bmad-output/initiative-ci-only-execution/tickets/story-ct110-standard-agent-flow.md, Boundaries（admission、watchdog 留给控制器侧的票）
- architecture — docs/architecture/ci-only-execution-architecture.md, AD-9

## Notes

- Decision: 2026-12-21 用户批准本票范围，并决定把 `jenkins` role 的签名恢复门禁一并去掉，改为 AD-9 人工备份记录。
- Decision: 2026-12-21 现网核对：CT107、CT110 上没有 admission、watchdog 的服务、定时器、监听端口，CT107 上没有 `/opt/jenkins-recovery`。
- 涉及位置（供实现参考）：`ansible/roles/jenkins-plan-gateway/`、`ansible/roles/jenkins-watchdog/`、`scripts/jenkins/controller-admission.py`、`watchdog.py`、`validate-materials.py`、`controller-maintenance.py`（只服务于门禁时删除）；`ansible/roles/jenkins/tasks/config.yml`、`config-write.yml`、`defaults/main.yml`；`ansible/tests/jenkins-peer-fixture.yml`；`tests/ci/` 下 `jenkins-peer-repair-test.py`、`jenkins-source-preflight-test.py`、`jenkins-controller-state-test.py`、`jenkins-role-fixture-test.py`。保留 `scripts/jenkins/control.py`。
- 高风险之外的额外检查：合并前的 `--check --diff`（criterion 5）。
