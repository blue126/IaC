---
title: 'proxmox-vm 模块能按需给 VM 加 vTPM'
type: 'feature'
ticket: '2'
created: '2026-12-26'
status: done
baseline_revision: '6b95efd83d7916429ea683627742290393a2018a'
route: 'oneshot'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** 生产 OpenBao 靠 vTPM 自动解封，但共享模块 `proxmox-vm` 建不出带 vTPM 的 VM。

**Approach:** 给模块加可选输入 `tpm_state`，默认关闭；启用时必须给出存储名，版本固定 v2.0。用模拟 provider 的测试守住这些行为，并接进 PR 检查。

</frozen-after-approval>

## Implementation Notes

走 oneshot：模块改动约 20 行，其余是测试和检查接线。

- `tpm_state` 是对象，`datastore_id` 声明为可选，再由 validation 拒绝缺失、null 和空白值。声明成必填时，null 仍会通过类型检查，provider 就会悄悄用 `local-lvm`。
- 测试放在 `tests/proxmox-vm/`，与 `tests/oci-ingress/` 并列。运行时把模块和 `terraform/proxmox/.terraform.lock.hcl` 复制到临时目录，provider 版本由锁文件固定，不另写一份。
- 选中 `terraform/proxmox` 时运行这些测试；只改测试或 `validate-terraform.sh` 时也会选中它。
- 本机的 `terraform/proxmox/secrets.auto.tfvars`（不入库）过不了 `fmt -check`，所以本地验证在不含它的临时副本里跑。

## Plan Change Log

## Review Triage Log

一轮 quick 评审（同模型，未做跨模型审核），2 条发现，没有功能错误：

- `medium`，patch：文档没说改动已有 VM 的 `tpm_state` 会怎样。provider 0.118.1 文档写明增加、移动、移除都会自动关机再开机；评审读源码确认移除会删掉 TPM 状态盘。已写进变量说明和模块 README。
- `low`，defer：`AGENTS.md` 列举 PR 检查时只提了 `terraform/oci` 的 mock 测试。属实，但修它要改规则文件，记入 `deferred-work.md`。

## Verification

**Commands:**
- `scripts/ci/validate-terraform.sh terraform/proxmox` -- expected: 6 个测试通过，`terraform_status=passed`
- `bash tests/ci/repo-validation-test.sh`（先激活 `.venv`）-- expected: `PASS: repository validation fixtures`
- `scripts/ci/validate-documentation.sh false` -- expected: `documentation_status=passed`

**Manual checks (if no CLI):**
- 合并后看 Jenkins 对 `terraform/proxmox` 的 plan：现有 VM 没有因本改动产生的变更。

合并后核对（2026-12-26）：homelab/IaC#462 合并为 `83bc2010`；Jenkins `IaC-Homelab-Pipeline` 第 351 次构建对整个 `terraform/proxmox` 的 plan 是 `No changes`，跳过了 apply。该构建最后显示 ABORTED，是因为与本 story 无关的 `deploy-pbs.yml` 部署被用户拒绝。
