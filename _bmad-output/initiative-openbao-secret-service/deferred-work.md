- source_plan: `_bmad-output/initiative-openbao-secret-service/tickets/epic-openbao-server/tickets/story-proxmox-vm-vm-vtpm-plan.md`
  summary: `AGENTS.md` 介绍 PR 检查的那段，补上 `tests/proxmox-vm/` 的 mock 测试。
  evidence: 该段只列出 `terraform/oci` 的 mock 测试；现在选中 `terraform/proxmox` 时也会运行 `proxmox-vm` 模块的测试。
