# OpenBao 生产化：现状核查与用户决策（2026-12-18）

本文件是 Sofia 编写 initiative 和 `bmad-architecture` 起草架构的输入。现状是只读核查的结果，没有改动任何系统。

## 现状核查（只读）

- **VM112 `openbao-testbed-bao`**（pve0，192.168.1.112）：OpenBao 2.6.2，`storage "file"`，Shamir 解封（5 份取 3），sealed。只监听 `192.168.1.112:8200`，没装 tailscale。systemd 服务以 `openbao` 用户运行，配置在 `/etc/openbao/openbao.hcl`，数据在 `/var/lib/openbao`（含 `audit/`）。
- **证书**：由自签的 `WILL-29-Test-CA` 签发，SAN 只有 IP `192.168.1.112`，2026-11-25 过期。
- **VM113 `openbao-testbed-control`**：只装了 bao CLI，没有运行服务。
- **IaC**：`terraform/proxmox/openbao-testbed.tf` 声明两台 VM（`prevent_destroy`）和 `openbao_testbed` inventory 组；Ansible Vault 里有一个测试床 bootstrap token。没有角色、playbook 或文档。
- **备份**：PBS 上有 112/113 的整机备份（最近一次 2026-12-16）。pve0 那个包含它们的 00:00 作业是 disabled，现有备份来自别的作业。从没做过恢复。
- **解封材料**：5 份解封密钥和初始 root token 以明文存在用户 Mac 上的一个文件里（来自会话记忆，未复核）。
- **物理机**：pve1 离线，集群里在线的只有 pve0；pve2（T7910）独立运行，PBS（VM249 所在）在它上面；N100 是家庭网关（iStoreOS，192.168.1.1），Hermes 跑在它上面。
- **告警**：仓库里没有告警通道（`docs/architecture/proxmox-storage-monitoring-spec.md`）。Jenkins Mailer 经 Resend 发信（`initiative-ci-only-execution` decisions-1106 #17）。

## 用户决策

1. **TLS**：用公网 ACME 证书（Let's Encrypt DNS-01，Cloudflare 域名），客户端用系统信任库验证。只有续期时依赖外部服务。
2. **告警渠道**：邮件。
3. **测试床**：先做完 WILL-29 原定测试，再定 VM112/113 的去留。WILL-29 的测试范围在仓库、git 历史和记忆里都没有记录。
   - **2026-12-25 更正**（Multica 只读核查）：WILL-29 的任务是搭建这个测试床，不含测试，2026-10-09 已标为 Done。测试床供上级项目 WILL-5（集中式认证与授权平台）使用，WILL-5 停在 WILL-76。用户决定先搁置 WILL-5。
4. **流程**：走 BMad；架构走 Fast path；除架构文档外，另写一份中文设计文档放在 `docs/architecture/`。

## 授权边界

以上决策不授权部署。新建 VM、apply、部署、证书签发、网关改动、提交、推送都要单独授权。
