# pve2 VMID 重编号（与 IP 最后一段对齐）

> 2026-11-29。网关 DHCP 池已缩为 `192.168.1.150–.230`（`dhcp.lan.limit=81`，原为 97），
> `.231–.254` 留给 VM；pve2 上 VMID 取 IP 最后一段。

## 对应关系与卷清单

卷清单于 2026-11-29 在 pve2 现场核对：五台均已关机，没有快照（102 只有一个 `[PENDING]` 段），
新 ID 和目标卷名都未被占用；pve2 没有 HA、复制、jobs.cfg 和 VM 级防火墙文件引用这些 ID。

| 旧 → 新 | 名称 | IP | 需改名的卷（全部，含 unused） |
|---|---|---|---|
| 100 → 249 | proxmox-backup-server | `.249` 不变 | `local-lvm:vm-100-disk-0`（EFI，LV `pve/vm-100-disk-0`）、`mainpool:vm-100-disk-0` |
| 101 → 231 | Cat9800-WLC | 改为 `.231` | `mainpool:vm-101-disk-0` |
| 102 → 232 | Cisco-ISE | `.221` → `.232` | `mainpool:vm-102-disk-0` |
| 103 → 233 | laas-local-controller | 改为 `.233` | `mainpool:vm-103-disk-0` |
| 108 → 234 | containerlab | `.108` → `.234` | `pve2-ssd:108/vm-108-disk-{0,1,2}.raw`（0=EFI，1=系统盘，2=`unused0`） |

pve2 上已有的 250（laas-pnetlab 模板）和 251（pnetlab-c9k-lab）不动。
冻结种子 ISO `local:iso/containerlab-108-frozen-seed-20261026.iso` 只是文件名里带 108，保持不变。

## 0. 前置检查

1. 确认 `.231–.234` 上没有设备在用。缩池前分出的租约最长 24 小时后到期，所以在 2026-11-30 之后再启用这些静态地址。启用前在网关上执行：
   `grep -E ' 192\.168\.1\.23[1-4] ' /tmp/dhcp.leases; for i in 231 232 233 234; do ping -c1 -W1 192.168.1.$i; done; ip neigh | grep -E '192\.168\.1\.23[1-4] '`
   三项都应没有输出或没有响应。
2. 每台执行前重新执行 `qm config <old>`，确认磁盘行和上表一致。不一致就停下，先更新本表。
3. 暂停对 `iac-proxmox-lab` workspace 的其他写入（Jenkins、其他 checkout），直到第 3 节完成。

## 1. 在 pve2 上改 VMID

PVE 9.2 没有原生的改 VMID 命令。做法是关机，按上表逐卷改名，验证所有新卷都存在，最后才改写并移动配置。
下面的函数在 `root@pve2` 上执行，**每次只处理一台**，任何一步失败都会立即退出，不会继续修改配置。

```bash
# Usage: renum OLD NEW 'OLD_VOLID=NEW_VOLID' ...
# Each pair is a full PVE volume ID; the config is only rewritten after every
# volume has been renamed and resolves via pvesm path.
renum() (
  set -euo pipefail
  old="$1" new="$2"; shift 2
  conf="/etc/pve/qemu-server/$old.conf"
  qm status "$old" | grep -q 'status: stopped'
  [[ ! -e "/etc/pve/qemu-server/$new.conf" && ! -e "/etc/pve/lxc/$new.conf" ]]
  backup="/root/vmid-renumber-$old-to-$new.conf"
  [[ ! -e "$backup" ]]
  cp -a "$conf" "$backup"

  for pair in "$@"; do
    src="${pair%%=*}" dst="${pair#*=}"
    grep -qF "$src" "$conf"
    src_path="$(pvesm path "$src")"
    dst_path="$(pvesm path "$dst")"
    [[ -e "$src_path" && ! -e "$dst_path" ]]
    case "$src_path" in
      /dev/zvol/*) zfs rename "${src_path#/dev/zvol/}" "${dst_path#/dev/zvol/}" ;;
      /dev/pve/*)  lvrename pve "${src_path#/dev/pve/}" "${dst_path#/dev/pve/}" ;;
      /mnt/pve/*)  mkdir -p "$(dirname "$dst_path")"; mv -n "$src_path" "$dst_path"
                   [[ -e "$dst_path" && ! -e "$src_path" ]] ;;
      *) echo "unsupported volume path: $src_path" >&2; exit 1 ;;
    esac
    udevadm settle
    [[ -e "$(pvesm path "$dst")" ]]
  done

  tmp="$(mktemp)"
  cp "$conf" "$tmp"
  for pair in "$@"; do
    src="${pair%%=*}" dst="${pair#*=}"
    sed -i "s#${src}\([,[:space:]]\|\$\)#${dst}\1#g" "$tmp"
    if grep -qF "$src" "$tmp"; then echo "unreplaced: $src" >&2; exit 1; fi
  done
  cat "$tmp" > "$conf"
  rm -f "$tmp"
  mv "$conf" "/etc/pve/qemu-server/$new.conf"
  qm config "$new" | grep -E '^(scsi|sata|ide|virtio|efidisk|tpmstate|unused)[0-9]*:'
  echo "OK $old -> $new; original config kept at $backup"
)
```

逐台执行，每台确认输出 `OK` 后再执行下一台：

```bash
renum 101 231 'mainpool:vm-101-disk-0=mainpool:vm-231-disk-0'
renum 102 232 'mainpool:vm-102-disk-0=mainpool:vm-232-disk-0'
renum 103 233 'mainpool:vm-103-disk-0=mainpool:vm-233-disk-0'
renum 100 249 'local-lvm:vm-100-disk-0=local-lvm:vm-249-disk-0' \
              'mainpool:vm-100-disk-0=mainpool:vm-249-disk-0'
renum 108 234 'pve2-ssd:108/vm-108-disk-0.raw=pve2-ssd:234/vm-234-disk-0.raw' \
              'pve2-ssd:108/vm-108-disk-1.raw=pve2-ssd:234/vm-234-disk-1.raw' \
              'pve2-ssd:108/vm-108-disk-2.raw=pve2-ssd:234/vm-234-disk-2.raw'
```

108 的目录存储改完后，确认旧目录已空（`rmdir /mnt/pve/pve2-ssd/images/108`）。
PVE 配置里的 `ipconfig0` 只对 PVE 生成的 cloud-init 盘生效，containerlab 用的是冻结 ISO，所以这一行可以不改。

**中途失败**：函数在第一个失败处就退出，配置文件保持原样，最多只有一部分卷已经改名。
按 `pvesm path` 的报错，用同样的命令把已改名的卷改回旧名（`zfs rename` / `lvrename` / `mv` 交换参数），
再用 `qm config <old>` 核对后重试。原配置备份在 `/root/vmid-renumber-<old>-to-<new>.conf`。

**启动**：改完后手工开机，不要交给 Terraform。PBS 用 `qm start 249`，原因见 `pbs.tf` 中 `reboot_after_update` 的注释。
确认 PBS datastore 正常、pve2 上 `pbs` 存储重新变为 active 后，再进行第 3 节。

**PBS 改号时的 Home Assistant 依赖**：HA 上的 T7910 引擎负责给 pve2 开机、跑每周备份再关机，
它只认 PBS 这一台 VM。2026-11-30 到 12-05 备份链断掉，就是因为 PR #320 改号时漏了下面两项：

- [ ] HA 的客机授权（`ha@pve` 和 `ha@pve!homeassistant` 的 `HA_GuestPowerAudit`）由 `terraform/proxmox/pve2-ha-access.tf` 管理，
  路径取自 `proxmox_virtual_environment_vm.pbs.vm_id`。按第 3 节 apply `terraform/proxmox` 后，授权会跟着移到新 VMID。
  移动配置文件不会带走 `/vms/<旧ID>` 上的 ACL，plan 里应看到旧路径的 ACL 被替换为新路径。
  以后再给 PBS 改号时，plan 里除了第 3 节允许的变化，唯一额外允许的是替换
  `proxmox_virtual_environment_acl.ha_pbs_user` 和 `proxmox_virtual_environment_acl.ha_pbs_token`（`2 to add, 2 to destroy`）。
  这种情况下以本条为准，第 3 节的汇总（记录的是 2026-11 那次执行）和“没有 replace 或 destroy”的要求不适用于这两个资源。apply 后在 pve2 上执行
  `pveum acl list | grep HA_GuestPowerAudit`，确认只剩新的 PBS VMID，用户和 token 各一条。
- [ ] 把 `homeassistant/scripts/t7910_engine.py` 里的 `PBS_VMID` 改成新 ID（CI 的 `tests/ci/t7910-engine-contract-test.py`
  会核对它与 `pbs.tf` 的 `vm_id` 是否一致），合并后用 `scripts/ha-t7910-sync.sh deploy` 重新部署到 HA，
  再用 `scripts/ha-t7910-sync.sh check` 确认三个文件都是 `in_sync`。

## 2. 改客机 IP

- **containerlab（.234）**：通过 PVE 控制台操作（`qm terminal 234`），不要用 SSH 连旧 IP，否则改地址时连接会断开。
  1. `netplan get` 和 `ls /etc/netplan/`：确认当前生效的是哪个文件，不要假定一定是 `50-cloud-init.yaml`。
  2. 写入 `/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg`，内容为 `network: {config: disabled}`，防止 cloud-init 再次渲染网络配置。
  3. 把该文件中的地址改为 `192.168.1.234/24`，执行 `netplan try`，确认无误后按回车接受。
  4. 验证 `ip -4 addr`、默认路由 `via 192.168.1.1`、`resolvectl dns`，重启后再验证一次。
  5. 在 pve0 上把 `/root/.ssh/known_hosts-ubuntu-2604` 里已信任的主机公钥绑定到新 IP：复制 `.108` 那一行，把地址改成 `.234`。不要直接用 `ssh-keyscan` 盲目信任新扫到的公钥。
- **Cisco-ISE（.232）**：
  1. 维护窗口内，先改网关上 `ise.ccie.local` 的 DNS 记录（目前是 `.221`）及反向记录，再在 ISE CLI 里改 `interface GigabitEthernet 0` 的 IP，服务会重启。
  2. 先确认这是单节点部署；分布式部署需要先注销节点。
  3. 证书 SAN 不能原地修改：如果客户端按 IP 校验，且证书里包含旧 IP，需要重签证书；如果按 FQDN 校验，则不用换。
  4. 同步修改各 NAD 上的 RADIUS 服务器地址。
- **Cat9800-WLC（.231）**：改无线管理接口的 IP，已加入的 AP 需要重新 join。
- **laas-local-controller（.233）**：在客机系统内改静态 IP。

## 3. Terraform（`iac-proxmox-lab`）

`pbs.tf` 和 `container-lab.tf` 已改为新 VMID，并带有 `import` 块。bpg provider 把 `vm_id` 变更视为替换，所以要先移出旧 state，再按新 ID 导入。
导入只有 `apply` 才会写入 state，单跑 `plan` 不够。前提是第 1 节已完成，两台 VM 都已手工开机，并通过了各自的健康检查。

```bash
cd terraform/proxmox
terraform state pull > "$TMPDIR/iac-proxmox-lab-before-renumber.tfstate"   # recovery copy
terraform state rm proxmox_virtual_environment_vm.pbs proxmox_virtual_environment_vm.containerlab
terraform plan -out="$TMPDIR/renumber.tfplan"
terraform show "$TMPDIR/renumber.tfplan"
```

**验收**（不满足任何一条都不要 apply）：
- `proxmox_virtual_environment_vm.pbs` 和 `proxmox_virtual_environment_vm.containerlab` 只出现 **import**，没有 update、replace 或 destroy，尤其不能有 `hostpci`、EFI、系统盘、CD-ROM 或 `started` 的差异。
- 唯一允许的其他变化是 `ansible_host.container_lab` 的 `ansible_host` 改为 `192.168.1.234`，以及对应的 output。
- 汇总应为 `2 to import, 1 to change, 0 to destroy`。

通过后执行：

```bash
terraform apply "$TMPDIR/renumber.tfplan"
terraform state list | grep -E 'vm\.(pbs|containerlab)$'
terraform plan            # expect: No changes
cd ../.. && ./scripts/refresh-terraform-state.sh
```

出现问题时，用 `terraform state push` 推回第一步保存的副本恢复 state。101–103 不在 Terraform 管理范围内。

## 4. 收尾

- NetBox：`netbox_virtual_machine.pbs` 的 `comments` 在 `lifecycle.ignore_changes` 中，代码里改成 249 不会写到 NetBox，需要在 NetBox 上手工把备注改为 `VMID 249`。
- Homepage：重新部署 `deploy-homepage`，让 PBS 卡片指向 `pve2 / VM 249`。
- 验证 containerlab：`ansible-playbook playbooks/deploy-container-lab.yml --tags verify`。
- 网关：
  - DHCP 池已于 2026-11-29 缩小。回退时**不要**直接恢复 `limit=97`，否则 `.231–.246` 会重新进入 DHCP 池，和这些静态地址冲突。回退只能缩到 `.230` 以内，或先把这些 VM 迁走。`docs/planning/2026-11-22-gateway-routeros-draft.rsc` 里的地址池草稿已同步改为 `.150–.230`。
  - 待办：PBS 的静态租约（`dhcp.@host[7]`）MAC 写的是 `00:50:56:8F:91:F2`，实际是 `BC:24:11:00:01:13`，需要另行修正。

## 执行记录（2026-11-29）

- pve2 上五台的 VMID 都已改完，原配置备份在 pve2 的 `/root/vmid-renumber-<old>-to-<new>.conf`。
- **containerlab（234）**：通过 QGA 把 IP 改为 `.234`（原 netplan 备份在客机 `/root/50-cloud-init.yaml.pre-renumber`），重启后复核通过。pve0 的 `known_hosts-ubuntu-2604` 已把原主机公钥绑定到 `.234`（原文件备份为 `.pre-renumber`）。Terraform 用 targeted saved plan 导入了 `pve2/234`，导入时的差异（agent timeout、cdrom、operating_system）与改号前的 state 及现场配置一致。bpg provider 补写 cdrom 时会把 `ide2` 追加到启动顺序，又用一次 targeted apply 恢复为 `order=scsi0`；之后 plan 显示 `No changes`。`deploy-container-lab.yml --tags verify` 7/7 通过。
- **PBS（249）**：`qm start` 报 `no PCI device found for '0000:0c:00.0'`。pve2 在 2026-11-28 重启后，两块 SM963 的 PCI 地址又变了（S34ENY0J231801 → `0a:00.0`，S34ENY0J112117 → `0d:00.0`），与改号无关。经用户同意，用 `qm set` 按序列号改正 hostpci1/2，`pbs.tf` 同步修改。之后 PBS 正常启动，服务、`tank` pool 和 `backup` datastore 正常，pve2 的 `pbs` 存储恢复为 active。
- **注意**：`terraform state rm` 等写 state 的命令，输出不要接 `| head` 之类的管道。管道提前关闭会让 terraform 在释放 HCP 锁之前被 SIGPIPE 终止，留下锁住的 workspace。
- containerlab 的两次 targeted apply（补写 cdrom、恢复启动顺序）都让 provider 对 VM 做了一次 shutdown + start（PVE 任务日志里的 `root@pam!terraform`）。以后对这台 VM 做 cdrom 或启动顺序相关的变更，要预期它会重启。
- PBS 用 targeted saved plan 导入了 `pve2/249`。导入时只有 `reboot_after_update`（provider 本地设置）和 smbios UUID 两处差异，与改号前的 state 及现场配置一致；apply 后 hostpci 和 smbios1 都没有变化，也没有 pending 改动。
- pve2 于 2026-11-30 约 01:00 再次重启。PBS（onboot）自动起来，直通地址没有变化；containerlab（`on_boot=false`）由手工启动。之后对整个 workspace 执行 `terraform plan`，结果为 `No changes`。
- 231–233 加了 `serial0: socket` 后开机。ISE 和 laas 的串口上有登录提示，WLC 的控制台只在 VGA 上。
- **laas-local-controller（233）**：原来通过 DHCP 拿到 `.166`，现有 SSH 密钥都登录不了。经用户同意，在网关上加了静态租约 `laas-local-controller`，MAC `00:50:56:8F:9E:96` → `192.168.1.233`，重启后拿到 `.233`。
- **Cisco-ISE（232）**：网关 DNS 记录 `ise.ccie.local` 已改为 `.232`。用户在串口上登录后，通过串口 socket 执行 `interface GigabitEthernet 0` / `ip address 192.168.1.232 255.255.255.0`。ISE CLI 没有 startup-config，`copy running-config startup-config` 会被当成 URL 复制，不要执行。服务重启约 10 分钟后提示符恢复，running-config 已是 `.232`，Application Server 继续初始化，之后串口已登出。ISE 自己的 name-server 是 `192.168.1.8`（当时离线），那边如有 `ise.ccie.local` 记录需另行更新。证书 SAN 和 NAD 上的 RADIUS 地址未处理。
- **Cat9800-WLC（231）**：管理地址在 `Vlan1` SVI 上（`Gi1` 是二层口，故开机日志提示 Gi1 无 IP），原为 `192.168.1.223`（落在 DHCP 池内）。用户在 VGA console 登录后改为 `192.168.1.231/24` 并 `write memory`；验证 `.231` ping、22、443 均通，`.223` 不再响应。Vlan1 即 wireless management interface，原先指向 `.223` 的 AP 需重新 join。
- **WLC 默认路由**：原为 `ip route 0.0.0.0 0.0.0.0 192.168.1.99`（不可达），改为指向网关 `192.168.1.1` 并 `write memory`。
- **WLC 的 RADIUS**：配置里的 RADIUS/CoA 服务器是 DNAC 下发的 `192.168.1.220`（离线），从未指向 ISE 旧地址 `.221`，本次未改。
- **ISE 证书**：admin/portal 证书 SAN 只有 `DNS:ise.ccie.local`，不含 IP，改 IP 后无需重签。
- **网关 PBS 静态租约**：`dhcp.cfg0cfe63` 的 MAC 由 `00:50:56:8F:91:F2` 改为 PBS 实际网卡 `BC:24:11:00:01:13`。
- **NetBox**：VM `proxmox-backup-server`（id 15）的 comments 经 API 改为 `PBS (VMID 249) ...`；NetBox 中没有 `.108/.221/.223/.166` 的旧 IP 记录。
- **Homepage**：只用 `--tags config,verify` 部署，PBS 卡片现为 `pve2 / VM 249`。全量 playbook 的 dry run 还会改 sudoers（NOPASSWD）和 resolv.conf（覆盖 Tailscale DNS），属于与本次无关的漂移，未应用。
