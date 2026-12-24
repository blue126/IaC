# PVE 主机人工升级流程

## 范围与顺序

`ansible/playbooks/upgrade-pve-hosts.yml` 仅供操作者人工触发，没有 timer、cron 或其他定时入口。流程固定为 `pve1`、`pve2`、`pve0`；每台主机完成升级和重启后立即执行验收，任一步失败均停止后续主机。运行前会先确认三台主机都存在于 inventory。

不要使用 `--check` 执行升级流程。此次交付只定义离线可验证的流程，不代表已对任何主机执行或验证过升级。

## 执行门控

升级操作在任何备份或软件包操作前检查：

- `pve_host_nics`、`pve_host_bridges` 的接口名称、桥类型、桥成员端口必须明确；每个桥的 `pve_host_upgrade_bridge_addresses` 必须配置为全局 IP/CIDR 列表，无地址时显式填 `[]`。目前三台主机的这个字段均为 `null`，需要在现场确认后填写，未填写会拒绝升级。
- `pve_host_upgrade_console_or_onsite_confirmed=true` 必须作为 extra var 显式传入。pve1/pve2 的 GRUB/LVM 回退不支持一次性回滚；pve0 的自动回退也尚未验证，因此当前所有主机都走人工控制台/现场确认路径。
- pve0 还必须通过 `pve_host_upgrade_pve0_maintenance_confirmed=true` 确认已通知受影响人员并安排维护窗口。
- pve2 的 `pve_host_upgrade_backup_window` 必须在 `ansible/inventory/host_vars/pve2.yml` 配置：`timezone`、`weekdays`（周一为 0 至周日为 6）、本地时区的 `start`/`end`（`HH:MM`）。目前为 `null`，没有猜测具体时间。操作者还必须以 `pve_host_upgrade_pve2_backup_window_clear=true` 确认预计升级维护会在备份窗口开始前结束。当前落在窗口内时无论确认值如何都会拒绝。

三台主机的桥 IP 与 pve2 备份窗口未确认前，本 playbook 会在只读 preflight 阶段停止，不会运行备份、apt、systemd-run 或重启任务。

## 升级与备份行为

每台主机先生成 `/var/backups/pve-upgrade/`（可用 `pve_host_upgrade_backup_dir` 覆盖）中的权限受限压缩档，并以 `stat` 检查档案存在且非空。为避免复制秘密，备份使用明确白名单：只收录安全的 `/etc/pve` 集群配置、网络 interfaces、内容扫描后的 `/etc/systemd/network` 普通文件、GRUB/内核启动配置及主机名/hosts；不收录 `/etc/pve/priv`、`storage.cfg`、`user.cfg`、guest 配置。白名单文件如出现疑似密码、token、私钥或 URL 凭据标记（例如含 WireGuard 私钥的 `.netdev`），则备份拒绝并只报文件路径，不回显文件内容，也不会继续升级。档案还包括已安装包名和版本，不包含包数据库的其他内容。

随后以 `apt-get -s dist-upgrade` 模拟。受保护包清单在 `pve_host_upgrade_protected_packages` 变量中维护；解析结果会阻止受保护包移除、无法识别的空模拟输出以及 PVE 主版本变化。升级不锁定版本、不执行 apt hold、不改 apt 源。升级仅由 `systemd-run` 启动，Transient service 保留完成状态，以便断开 SSH 后仍可继续，并由 Ansible 轮询读取 systemd 结果；失败不会进入重启。升级命令明确使用 `Dpkg::Options::=--force-confdef` 与 `Dpkg::Options::=--force-confold`：对已本地修改且包提供了不同版本的配置文件，非交互升级保留当前本地版本，避免 transient service 的 `/dev/null` 标准输入触发 dpkg conffile EOF；未修改配置文件仍按 dpkg 默认策略处理。

## 重启与验收

当前不执行 GRUB `grub-reboot`，因为 pve1/pve2 的 GRUB 环境位于 LVM 时无法可靠清除 `next_entry`。也不执行 `proxmox-boot-tool kernel pin --next-boot`：pve0 的 pin 行为尚未通过本任务允许的离线证据确认。pve0 暂时采用与其他主机相同的现场/控制台人工确认门控；在选择自动回退手段前，需要 Will 决策并对该行为做现场验证、记录文档。

重启后先显式运行 Ansible `setup` 刷新 facts（Verify play 不自动采集），再复用 C3 的漂移检查，要求运行内核与 `/boot` 中最新已安装内核一致、NIC MAC/名称与 host_vars 一致、桥及预期成员口存在且 UP、systemd failed unit 列表为空；另以 host_vars 的全局 IP/CIDR 核对每个桥地址。pve1/pve0 还需 `pvecm status` 报告 `Quorate: Yes`；独立节点 pve2 不运行 corosync 检查，并额外要求 VM 249 状态为 running、`tank` 健康状态为 `ONLINE`。仲裁、PBS VM 与 ZFS 池检查在最多 18 次、每次间隔 10 秒内等待就绪；仍不健康则失败并停止后续主机。任何验收失败均停止后续主机。

## 人工触发与待决策项

只有桥 IP、pve2 备份窗口等现场配置确认并提交后，操作员才可人工运行。完整顺序的例子（必须在已确认现场条件后执行；本例不会自动通知人员）：

```bash
ansible-playbook playbooks/upgrade-pve-hosts.yml \
  -e '{"pve_host_upgrade_console_or_onsite_confirmed":true,"pve_host_upgrade_pve0_maintenance_confirmed":true,"pve_host_upgrade_pve2_backup_window_clear":true}'
```

仍待 Will 决策：

1. 是否以及如何验证并采用 pve0 的 `proxmox-boot-tool kernel pin --next-boot`；确认前继续要求控制台/现场人工回退能力，不自动 pin。
2. pve2 实际备份窗口的时区、星期和起止时间；确认前 `pve_host_upgrade_backup_window: null`，拒绝升级。
3. pve0 维护通知的接收人、提前量和通知方式；当前 playbook 不发送通知，只要求操作者完成通知和维护安排后显式确认。
4. 三台主机各 bridge 的实际全局 IP/CIDR 及 pve2 `vmbr0` 类型和成员映射；缺少该现场事实时拒绝升级。
5. 是否扩大 `/etc/pve` 备份范围以覆盖当前明确排除的 `storage.cfg`、`user.cfg` 和 VM/CT guest 配置；当前只备份安全白名单，避免纳入凭据或不必要的集群/guest 数据。扫描器将 corosync.conf 中纯数字 `totem` `token:` 视为非秘密的时序参数，其他敏感标记仍会拒绝备份。
