---
type: epic
title: 生产 OpenBao 实例上线并能无人值守重启
parent: initiative-openbao-secret-service
covers: ["R1", "R5", "R11"]
sources: []
companions: ["_bmad-output/initiative-openbao-secret-service/tickets/epic-openbao-server/vtpm-self-init-findings.md"]
after: []
refined: true
status: in-progress
risk: high
---

# 生产 OpenBao 实例上线并能无人值守重启

## Description

在 pve0 上由 IaC 建成 OpenBao 2.7.4 生产实例：用 vTPM 绑定 static seal 自动解封，声明式 self-init 建立 `iac-admin`，不保留 root token；规范 URL 用公网 ACME 证书，在内网可用，8200 也对获准的 tailnet 设备开放；文件审计在配置文件里声明。它是本 initiative 的平台基线，后面三个 epic 都建在它上面。

## Outcome

运维者有了一台重启无需人工、证书有效、带审计的生产 OpenBao，后续 epic 可以在上面接服务和做备份（initiative R1、R5、R11 日常重启部分）。

## Requirements

编号沿用 initiative 的编号，便于对照。

- R1 (parent R1): 运维者能在一处集中存储和管理家庭基础设施的 API key、token、密码等 secret。
- R5 (parent R5): 每次 secret 访问都能查到是谁、何时、访问了哪个 secret。
- R11 (parent R11): 日常重启后服务自动可用，不需要从用户电脑上的明文文件取材料。故障恢复部分归 epic-openbao-recovery-drills。

## Constraints

- 启动和解封不依赖外部云服务，也不依赖 OpenBao 自己保管的 secret（NFR-1、NFR-5）。
- 根凭据和解封材料不以明文存放（NFR-6）。
- 所有访问都加密，客户端能验证服务端身份（NFR-7）；只在内网和 tailnet 内可达（NFR-8）。
- 通过 IaC 可重复部署；仓库是公开的，不写入明文 secret（NFR-10）。
- `terraform/proxmox` 只在 Jenkins 上运行；apply、部署、提交、推送都要单独授权（AGENTS.md）。

## Done when

- 生产 VM 由 Jenkins apply 建成（带 vTPM），由 `deploy-openbao.yml` 部署，Verify play 通过。
- 重启 VM 后无人工介入即 unsealed；全过程没有 root token 留存。
- 从内网访问 `https://openbao.willfan.me:8200`，证书校验通过；获准的 tailnet 设备能连上 VM 的 8200，未获准的连不上。
- 审计日志在写；审计全部写失败时，一次本来允许的读取拿不到 secret，这一点有实证。
- `kv/`（`cas_required`）、`iac-admin`、`operator` 可用；seal key 与 recovery key 已存进 Bitwarden 和 Apple 密码两份备份，并分别取出核对；recovery key 在核对之后才验证生效；`docs/guides/openbao-operations.md` 已创建并写入备份和 seal key 轮换流程。
- 按 AD-3 的步骤实际轮换过一次 seal key，重启后自动解封。
- Verify play 会检查 `iac-admin` 证书的剩余天数，不足 60 天就失败。

## Boundaries

- 不做：不在内网的 tailnet 设备解析规范名称（推迟到有需要时）；服务身份、取值脚本和 Hermes（epic-openbao-service-access）；快照与告警（epic-openbao-backup-alerting）；恢复演练（epic-openbao-recovery-drills）。
- Touch point: N100 网关 DNS、tailnet ACL — 改动前需用户授权。
- Touch point: `terraform/modules/proxmox-vm` — 只加可选 `tpm_state`，默认关闭，不改写历史。
- Must not change: 测试床 VM112/113（供已搁置的 WILL-5 使用）。

## References

- parent — _bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md, Requirements
- architecture — _bmad-output/initiative-openbao-secret-service/architecture-openbao-secret-service/architecture-openbao-secret-service.md, AD-1 至 AD-7、AD-14、AD-15
- design — docs/architecture/openbao-secret-service.md
- findings — _bmad-output/initiative-openbao-secret-service/tickets/epic-openbao-server/vtpm-self-init-findings.md, 角色实现要照做的细节

## Notes

- Decision: 2026-12-18 WILL-29 出结果前不整体等待：只有“建生产 VM 并部署”这个 story 挂起，其余先做。
- Decision: 2026-12-18 规范名称的 DNS 和 tailnet 配置归本 epic，作为需要用户授权的人工步骤。
- Decision: 2026-12-18 第一个 story 是在临时 VM 上验证 static seal + vTPM + self-init 和应急 generate-root 路径的 spike。
- Decision: 2026-12-24 spike 还要覆盖：`libtss2` 依赖、recovery key 的 `require_verification` 流程，以及用单独的 `emergency.hcl` 走应急路径（AD-3、AD-4）。
- Decision: 2026-12-24 拆为 12 个条目。先做 spike（条目 1），再做贯通路径；贯通路径是条目 5：一条 playbook 从空 VM 走到能存取 secret、重启自动解封的实例。这个顺序沿用 2026-12-18 的决定，与“第一条就是贯通路径”的惯例不同。
- Decision: 2026-12-24 条目 4 至 8 改同一个 `openbao` 角色、共用同一台临时 VM，所以依次进行；条目 2 和条目 3 可以与它们并行；条目 3 和 4 都改 `vault.yml`，先合并一个再改另一个，因为加密文件无法合并冲突。
- Decision: 2026-12-24 角色 story 都在临时 VM 上验证，只用一次性测试密钥和 Let's Encrypt staging，不用生产材料（Cloudflare DNS token 除外）。临时 VM 不进 `terraform/proxmox`，在条目 9 通过后销毁。它的主机名是 `openbao-spike`，用单独的临时静态 inventory，自带测试密钥对和 key id、ACME staging 地址和 auth key，并属于 `tailscale` 组；不用 `openbao` 这个名字，免得读到生产的 host_vars。
- Decision: 2026-12-24 角色调用 OpenBao API 的任务在 VM 本机执行：`/etc/hosts` 把规范名称指向本机地址（同时写进 cloud-init 的 hosts 模板，否则重启后丢失），照常校验证书；`iac-admin` 的证书和私钥只在运行期间放进 tmpfs，结束或失败都删除。这样部署不依赖网关 DNS，路径 B 也能用。
- Decision: 2026-12-24 Ansible Vault 按 key id 存密钥对；`ansible/inventory/host_vars/openbao.yml` 只写当前和上一对的 key id（不是 secret）。原因：`Jenkinsfile` 会把 `host_vars/<host>.yml` 的改动对应到 `deploy-<host>.yml`，只改 Vault 或 `group_vars` 不会触发部署。
- Decision: 2026-12-24 `host_vars/openbao.yml` 用 `tailscale_auth_key: "{{ vault_openbao_tailscale_auth_key }}"` 引用带 tag 的 auth key，值只在 Vault 里；不能放 `group_vars/openbao/`，因为同级的 `group_vars/tailscale.yml` 按字母顺序会覆盖它。`tailscale_accept_dns: false` 也写在这里。auth key 会过期，条目 9 部署前重新签发。不改共享的 `tailscale` 角色；它会打开 Tailscale SSH，所以 ACL 不给 `tag:openbao` 任何 SSH 规则。
- Decision: 2026-12-24 seal key 的实际轮换放在 epic-openbao-backup-alerting 开始拉快照之前，此时没有旧快照要等过期（AD-3）。
- Decision: 2026-12-24 条目 9 之前，合并角色改动也会让 Jenkins 请求批准 `deploy-openbao.yml`。可以批准：inventory 里还没有 `openbao` 主机，不会部署任何东西；拒绝或超时会让构建失败，这些改动会在之后每次构建里再出现。
- Decision: 2026-12-25 生产 VM 新建，不复用测试床；WILL-29 只是搭建测试床，早已完成，没有要等的结果；VMID 和 IP 在条目 9 里从空号中选。取代 2026-12-18 “建生产 VM 的 story 挂起”的决定。
- Decision: 2026-12-25 seal key 与 recovery key 的备份存 Bitwarden 个人库和 Apple 密码，取代 age/YubiKey 离线托管（AD-5）。
- Decision: 2026-12-25 条目 10 只做内网解析；tailnet 侧解析等有不在内网的客户端时再加，候选做法记在架构的 Deferred 里。
- Decision: 2026-12-25 spike 完成，机制都可用，结果见 vtpm-self-init-findings.md。条目 5 在临时 VM 上测 seal key 轮换之前，要先签发一把测试 recovery key；生产上条目 11 本来就是先 recovery key、后轮换，顺序不变。
- Unknown: 生产 VM 的 CPU、内存、磁盘，在条目 9 里决定，以测试床的 2 vCPU / 4 GB / 20 GB 为起点；pve0 内存偏紧，定之前先看实际可用量。
