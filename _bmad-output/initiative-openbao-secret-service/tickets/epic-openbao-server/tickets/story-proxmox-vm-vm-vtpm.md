---
id: 2
type: story
title: "proxmox-vm 模块能按需给 VM 加 vTPM"
parent: epic-openbao-server
covers: [R11]
after: []
hitl: false
risk: medium
refined: true
---

# proxmox-vm 模块能按需给 VM 加 vTPM

## Description

生产 OpenBao 靠 VM 的 vTPM 自动解封（AD-3），共享模块目前建不出带 vTPM 的 VM。本 story 给模块加一个可选输入，条目 9 用它建生产 VM。不用这个输入的 VM 不受影响。

## Requirements

1. **默认没有 vTPM** (R11)
   **Given** 一个没有设置 vTPM 输入的模块调用
   **When** 生成 plan
   **Then** VM 没有 TPM 设备
2. **启用后得到指定存储上的 v2.0** (R11)
   **Given** 模块调用启用了 vTPM，并给出存储名
   **When** 生成 plan
   **Then** VM 恰好有一个 TPM 设备，版本是 v2.0，状态盘在给出的存储上
   **And** 从模板克隆和从云镜像建的 VM 都是这样
3. **没给存储就报错，不用 provider 的默认存储** (R11)
   **Given** 模块调用启用了 vTPM，但没给存储名，或给的是 null 或空字符串
   **When** 生成 plan
   **Then** plan 失败，错误信息指出要给存储名
4. **以上行为由 PR 检查守住** (R11)
   **Given** 一个改动模块或这些测试的 PR
   **When** `pr/repo-validation` 运行
   **Then** 模块的 mock 测试会运行，任何一条失败，检查就失败
5. **现有 VM 不变** (R11)
   **Given** 改动已合并进 `main`
   **When** Jenkins 对 `terraform/proxmox` 生成 plan
   **Then** 现有 VM 没有任何因本改动产生的变更

## Boundaries

- 不做：建生产 VM（条目 9）；给任何现有 VM 加 vTPM。
- Must not change: 现有调用方的写法和结果；私有 remotecc 仓库按 SHA 引用这个模块，不改写历史。
- Must not change: `terraform/proxmox` 只在 Jenkins 上运行，测试不连 Proxmox，也不读 state 和凭据。

## References

- parent — _bmad-output/initiative-openbao-secret-service/tickets/epic-openbao-server/epic-openbao-server.md
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-3
- provider — https://github.com/bpg/terraform-provider-proxmox/blob/v0.118.1/docs/resources/virtual_environment_vm.md, tpm_state

## Notes

- Decision: 2026-12-26 用户要求做条目 2 并推进到结束；细化标准沿用已批准的条目，没有单独请用户过目。
- Decision: 2026-12-26 版本固定为 v2.0，不做成输入；provider 只支持在创建时设定版本，AD-3 也只用 v2.0。
