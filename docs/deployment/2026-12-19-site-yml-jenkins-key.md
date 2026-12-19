# 2026-12-19 全量 `site.yml`：下发 Jenkins key 并收敛 common 漂移（AD-9 记录）

| 项 | 内容 |
|---|---|
| 操作者 | 仓库所有者授权，Claude Code 在 Mac 上执行 |
| 代码 | `origin/main` 82c636c（PR #384 把 `jenkins@homelab` 加入 `common_authorized_keys`） |
| 工具链 | worktree 自己的 `.venv`（ansible-core 2.19），Vault 密码取自主 checkout 的 `ansible/.vault_pass` |
| 原因 | Jenkins（controller CT107）用 `jenkins@homelab` 对受管主机运行 Ansible，此前只有 gitea（119）装了这把 key，其他主机报 Permission denied。用户决定同时收敛 `common` role 的旧漂移，所以跑全量 `site.yml`，而不是只下发 key |
| 范围 | `site.yml` 只有 `common` role（基线包、authorized_keys、`%sudo` 免密），不含 tailscale；`hosts: all:!network_appliance:!esxi_hosts`，网关不在范围内 |

## 命令与结果（UTC）

| 时间 | 命令（在 `ansible/` 下） | 目标 | 结果 |
|---|---|---|---|
| 05:15 | `site.yml --check --diff` | 全部 | 与 12-19 早先的 dry run 一致：16 台主机加 key、9 台补基线包、7 台 `%sudo` 改免密（三个数都不含 fileserver：它缺 `python3-apt`，在 check 模式第一步就失败了）；没有新的变更类型 |
| 05:20 | `site.yml --limit anki --diff` | anki | rc=0，changed=3（key、htop/net-tools/sudo/vim、`%sudo` 免密） |
| 05:21 | `site.yml --limit 'all:!anki:!pve1:!container-lab' --diff` | 其余 18 台 | rc=2：17 台成功；jenkins（CT107）在第一步 `apt update_cache` 失败，没有改动 |
| 05:24 | `site.yml --limit jenkins --tags ssh_keys --diff` | jenkins（CT107） | rc=0，changed=1（只加 key；dry run 里 CT107 本来只有这一项变更） |

实际改动：

- 加 `jenkins@homelab`：anki、caddy、fileserver、homepage、immich、jenkins、jenkins-agent、mcp-gateway、netbox、openbao-testbed-bao、openbao-testbed-control、oracle-cloud-ubuntu2404、pbs、proxmox-datacenter-manager、pve0、pve2、rustdesk。gitea、n8n 原来就有。
- 补基线包：anki、fileserver（先自动装了 `python3-apt`）、homepage、immich、netbox、openbao-testbed-bao/control、pbs、proxmox-datacenter-manager、rustdesk。
- `%sudo ALL=(ALL:ALL) ALL` 改为 `%sudo ALL=(ALL) NOPASSWD: ALL`：homepage、immich、netbox、openbao-testbed-bao/control、proxmox-datacenter-manager、rustdesk，以及本次才装上 sudo 的 anki、pbs、fileserver。后三台用 root 登录，sudo 组没有成员。

跳过：pve1、container-lab 已关机，不可达，未运行。已于 07:11 UTC 补跑，见下文“补跑：pve1、container-lab”。

## 验收

- 在 CT107 上以 `jenkins` 用户、只用 `/var/lib/jenkins/.ssh/id_ed25519`（`IdentitiesOnly=yes`、`BatchMode=yes`）SSH 到上述 19 台并执行 `python3`：全部返回 pong。
- 05:26 全量 `site.yml --check --diff` 重跑：19 台可达主机全部 `changed=0`、`failed=0`；只有 pve1、container-lab 不可达。

## 补跑：pve1、container-lab（07:11 UTC）

- 代码：`origin/main` caea2af。pve1 已开机；container-lab（pve2 VM 234）平时保持关机，经仓库所有者同意临时拉起一次，跑完后已关机。
- 命令：`site.yml --limit 'pve1,container-lab' --check --diff`，再去掉 `--check` 真实运行。两次都是每台 changed=1，只加 `jenkins@homelab`。
- 验收：两台去重后的 key 集合各多 1 把、没有减少（pve1 的文件里原有大量重复行，模块写入时一并去重）；重跑 `--check --diff` 为 changed=0；在 CT107 上以 `jenkins` 用户登录两台并 `sudo -n true` 成功。

## 补充：CT107 的 HashiCorp apt 源（05:40 UTC）

- 原因：2026-12-06 为安全原因手动 apt upgrade 时，Terraform 从 1.14.4-1 升到 1.16.0-1（同时升了 temurin-21/25）；之后 HashiCorp 轮换了签名 key，CT107 的 keyring 仍是旧的，`apt-get update` 报 `NO_PUBKEY FC9CA96ACA026560`。
- 命令（经 Ansible ad-hoc 在 CT107 以 root 执行）：备份 `/usr/share/keyrings/hashicorp-archive-keyring.asc` 为 `.bak-20261219`；从 `https://apt.releases.hashicorp.com/gpg` 下载新 key（指纹 `D55C0D1AC78A8D8126CB631CFC9CA96ACA026560`）替换；`apt-get update`；`apt-mark hold terraform`。
- 结果：`apt-get update` 无 W/E；terraform 保持 1.16.0-1 并 hold；`site.yml --limit jenkins`（不带 tag）rc=0、changed=0。
- 代码侧：Terraform 统一为 1.16.0，bootstrap 每次刷新 keyring，见 PR #391。CT110 仍是 1.14.4，下次运行 `deploy-jenkins-agent.yml`（需新离线工具包）时升级。

## 补充核对：CT110 用的凭据

CT110 磁盘上没有这把私钥。`Jenkinsfile-peer` 在 Ansible 阶段通过 Jenkins 全局凭据 `ansible-deploy-ssh` 注入私钥（`sshUserPrivateKey`，只用 `keyFileVariable`）。在 CT107 上用 `master.key` 解出这个凭据，在 `/dev/shm` 临时目录里只算公钥指纹，随即删除：凭据类型为 `BasicSSHUserPrivateKey`（DirectEntry，用户名字段为 `root`，Ansible 不使用），指纹 `SHA256:pgAWCRe3BXDYIMpt+VWa+sBLVQ5BAxy5U029FU5ryt8 jenkins@homelab`，与 CT107 的 `/var/lib/jenkins/.ssh/id_ed25519` 相同。所以 CT110 的 Ansible 用的就是本次下发的那把 key。
