# Architecture 索引

架构设计、规范与决策记录（合并自原 `designs/` 与 `specs/`）。

## 设计文档

- **[homelab-iac-architecture.md](./homelab-iac-architecture.md)** — 系统总体架构（Terraform + Ansible + Proxmox/OCI/Netbox）。
- **oci-employee-vpn-hub.md**（已移至私有 remotecc 仓库的 `IaC/docs/architecture/`）— 与现有接入平行建设的 OCI WireGuard Hub-and-Spoke 方案：独立 BWS 项目、私有管理员工程/WG Portal 集成、OCI 统一执行器与每用户 5 GB 双向月额度、PVE 纯路由及防火墙就绪启动门控；按 profile 分派，现有入口与 VM500 保留，先原型后开户。
- **[proxmox-qdevice-architecture.md](./proxmox-qdevice-architecture.md)** — 双节点集群与 N100 外部见证：1/1 + 1 投票、权限、启动门控、验证与回滚。
- **[2026-12-17-pve-cold-standby-architecture.md](./2026-12-17-pve-cold-standby-architecture.md)** — pve1 冷备决策、恢复优先级、节点差异、host_vars 结构与升级策略。
- **[hindsight-memory-architecture.md](./hindsight-memory-architecture.md)** — pve0 LXC 118 上的 Hindsight 共享记忆服务：拓扑、Codex 登录、端口与认证（含无登录的网页控制台）、资源与重排性能、逻辑导出方法、网络依赖与已知事故、网关旧部署的经验教训与未完成项。
- **[pve0-memory-design.md](./pve0-memory-design.md)** — pve0 内存快照、VM balloon 候选、ARC 容量预算与分阶段验证。
- **[cicd-architecture.md](./cicd-architecture.md)** — Jenkins CI/CD 流水线架构。
- **[ansible-vault-architecture.md](./ansible-vault-architecture.md)** — Ansible Vault 密钥管理设计。
- **[ansible-role-architecture.md](./ansible-role-architecture.md)** — Ansible Role 架构、边界与依赖。
- **[ci-only-execution-architecture.md](./ci-only-execution-architecture.md)** — CI-only 执行架构。
- **[openbao-secret-service.md](./openbao-secret-service.md)** — OpenBao 本地 secret 服务设计：分层信任根、static seal + vTPM 自动解封、无 root token、规范 URL 与公网 ACME 证书、AppRole 服务身份与统一取值契约、两档 RPO 与两条恢复路径、邮件告警；尚未实施。
- **[anki-desktop-role.md](./anki-desktop-role.md)** — Anki Desktop Role 设计。
- **[gitea-role.md](./gitea-role.md)** — Gitea Role 设计。

## 规范与决策记录

- **[deferred-work-sync.md](./deferred-work-sync.md)** — BMAD 延期工作清单与 GitHub Issues 的同步机制。
- **[doc-monitoring-scope.md](./doc-monitoring-scope.md)** — 文档 AI 监管范围：说明与决策记录（监管哪些目录、为什么、当前缺口）。
- **[hindsight-rerank-embedding-evaluation-2026-10-19.md](./hindsight-rerank-embedding-evaluation-2026-10-19.md)** — Hindsight 重排与嵌入第二轮评估（2026-10-19）：托管服务、本地 CPU/GPU/Apple 神经网络引擎上的 bge-reranker-v2-m3、候选池扫描、嵌入模型对比，以及上线的回退链与 bge-m3 迁移。
- **[hindsight-multilingual-reranker-evaluation.md](./hindsight-multilingual-reranker-evaluation.md)** — Hindsight 多语言重排模型评估（2026-10-10，第一轮，部分结论已被第二轮取代）：中文召回排序差的原因、6 个重排模型和 3 个嵌入模型的质量/延迟/内存对比、换成 mmarco-mMiniLMv2-L12 的上线变更与回滚、iGPU 评估。
- **[backup-architecture-consolidation-spec.md](./backup-architecture-consolidation-spec.md)** — 备份架构整合规范（含关键决策记录，取代 archive 下 PBS iSCSI/Veeam 文档）。
- **[proxmox-storage-monitoring-spec.md](./proxmox-storage-monitoring-spec.md)** — Homelab 统一监控与安全告警设计：存储、主机、备份、日志与通知（未实施）。

## 图

- **[cicd-pipeline-flowchart.excalidraw](./cicd-pipeline-flowchart.excalidraw)** — CI/CD 流程图。
