# OCI Hub 隔离原型验证

仅使用合成地址、密钥、临时 SQLite 与 backend-free Terraform root。不得复制真实 `settings.json`、Vault、BWS 令牌、requests/runs/state/bundles 到验证环境。

PR 校验在相关路径变化时经下面的入口运行本目录的回归测试，本地用同一入口：

```bash
scripts/ci/validate-test-suites.sh oci-hub
# 需要 root 的 test-spoke-reconcile.py 与 test-network.py 只在一次性 Linux 主机上运行：
REPO_VALIDATION_ALLOW_ROOT=1 scripts/ci/validate-test-suites.sh oci-hub
```

`test-native-authorization.py` 依赖 Linux 的同名用户组，macOS 上报 `NOT RUN`。

`test-spoke-boot-order.py` 执行 `oci-hub-spoke/tasks/vpn.yml` 里的 nginx drop-in 任务（合成 systemctl；vpn.yml 经 `oci-hub-mosh` 在开户和设备变更时都会运行），检查 nginx 排在并拉起 `wg-quick@wg-workspace.service` 之后、仅在 drop-in 变化时 `daemon-reload`。桌面 nginx 监听 overlay 地址，没有这个顺序时重启后 `nginx -t` 因地址尚不存在而失败。不验证真实开机顺序。

Terraform mock-provider 测试在 PR 校验内运行：`scripts/ci/validate-terraform.sh` 对 `terraform/oci` 和 `terraform/remotecc` 先跑准备脚本生成临时 root，再在其中 `terraform init -backend=false` 和 `terraform test`，结束后删除临时 root。改动 `terraform/oci/*`、本目录除 `startup.tftest.hcl` 外的 `*.tftest.hcl`、`prepare-oci-terraform.py`、`restored-hub/` 或校验脚本本身会选中 `terraform/oci`；改动本目录其他文件（含 `startup.tftest.hcl`）会选中 `terraform/remotecc`。本地用同一入口（已用 CI 固定的 Terraform 1.14.9 和 1.17.1 验证）：

```bash
scripts/ci/validate-terraform.sh terraform/oci terraform/remotecc
```

两个 root 都只用 mock provider（OCI 固定 8.3.0，Proxmox 固定 bpg 0.118.1），不加载 HCP backend，不读取凭据或 state，不 apply。

Ansible lint/syntax 由 PR 校验用 `tests/ci/fixtures/` 的配置与 inventory 统一执行；不运行 deploy/publish 流水线。网络测试创建唯一命名的 namespace/veth/bridge，结束时只移除本次 namespace；正向验证本人 TCP22/TCP8443 可达、PVE 保留私有源地址的纯路由，负向验证跨用户、管理端口、Hub input、PVE 伪造源、受保护 OCI 服务与 IPv6。移除 ACL 后再验证拒启和负向对照的连通性。内核缺少 VLAN 支持时明确打印 `NOT RUN`，不将该场景标通过。此测试不使用真实 WireGuard peer，不证明 cryptokey routing、Portal 恢复、PVE SDN Apply 或真实桌面已通过。

私有管理员工程：在仅源码副本生成合成 settings 后运行现有相关测试、`test-oci-hub.py`、`test-oci-hub-release.py` 与 `test-hub-store-artifact.py`。服务代码只经 `wsctl oci-hub-release` 发布，发布包按清单校验固定文件和 SHA-256；真实 Portal 的隔离测试 `test-live-portal.py` 随发布在 Hub 的临时 namespace 中运行；禁止整目录同步到 OCI。

公开客户端独立 checkout 最新 `origin/main`（已包含 PR #1 的 v2 支持及 PR #2 的迁移指引），运行 `python3 tests/test_bootstrap.py -v`。新增 v2 同设备 ID 状态隔离、native SSH 参数、严格 profile/字段以及 Unix 合成目标 TLS pin；现有 Windows CI 执行 v1/v2 check/setup 契约，Windows TLS/真实 WireGuard 仍需独立环境验收。

R8 增补 `management_access` 合同：只允许明确远端来源 `/32` + 已分配 VMID 的 uplink 转发 TCP22；缺省无 grant 保持拒绝。离线测试覆盖来源/目标校验和控制端 `--require-management-vmid` 部署前门控；真实 netns 覆盖管理员 TCP22 端口及回包、非管理员/其他端口/其他 VM 拒绝、跨工作区拒绝、VM 主动访问管理端拒绝、无 grant 拒绝。PVE 本机管理不受支持，input 没有广泛 established 放行。

## 无 GA2 的 Mosh 试点增量

以上命令均在已有授权的验证 Sandbox 内执行，不携带生产凭据。`test-native-authorization.py` 运行实际 Ansible 任务，验证原生公钥协调、重跑幂等、逐设备撤销、空清单及无效/旧授权的拒绝；`test-native-mosh.py` 运行已渲染启动器的参数测试，并渲染 `sshd_config.d/10-mosh.conf`（`Match User employee` 的 `SetEnv MOSH_SERVER_NETWORK_TMOUT` 与 `LC_CTYPE=C.UTF-8`），不创建真实 Mosh 会话或密钥。

`test-network.py` 另检查隧道内 UDP 往返、同一员工多台设备共享本人 VM 的 UDP 60000–61000、其他员工设备到该 VM 一律拒绝（隔离靠目标 VM 地址）、Hub input 拒绝，以及已有 UDP conntrack 下撤销 Mosh grant 后立即阻断、保留其他设备及 SSH。这使用 veth 模拟 WG 接口，仍不代表实际 WireGuard 或 Mosh 协议验收。

`prepare-oci-terraform.py` 把 `terraform/oci` 除 `versions.tf`、`provider.tf` 外的全部 `.tf`（不含 tfvars）、本目录除 `startup.tftest.hcl` 外的全部 `*.tftest.hcl` 和 `restored-hub/` 复制到临时 root，写入无 backend 的 `versions.tf` 和合成 SSH 公钥。`ingress.tftest.hcl` 检查直连源、旧 GA 源兼容、歧义来源和过宽网段拒绝，以及隔离开关 `oci_hub_isolated` 打开时只移除两条 WireGuard 入站规则、保留 NSG，不读取 OCI 凭据、不 apply。规则是有状态的，删除后已建立的 WireGuard 会话是否被切断，mock 测试和 plan 都证明不了，要在恢复演练里用一个在线对端确认。

`hub-instance.tftest.hcl` 覆盖 `compute.tf` 和 `oci-hub-backup.tf`：备份策略只有一个每周计划、保留不超过 28 天（2419200 秒）；`preserve_boot_volume` 为 true；备份告警规则只匹配 `data.additionalDetails.status` 为 `operationFailed` 的启动卷备份结束事件（字段位置取自 2026-12-08 的真实事件），并发往邮件主题。另用 `restored-hub/` 以 `state_key` 先造出换卷后的状态（实例从恢复的启动卷启动，策略绑定还在旧卷上），再对真实配置出 plan，断言 `source_details` 不被改回镜像、策略绑定跟到恢复的卷。mock provider 不做 provider 自身的 plan，所以证明不了“不替换实例”，这一点仍以 apply 前只读的真实 plan 为准。

旧 `test-existing-spoke-egress.py` 属于被替代的 VM500 过渡试验，已移至管理员私有执行历史，不属于当前独立 Hub 提交或执行入口。以上检查均不接触宿主或真实网关规则。

私有管理员源码还新增 `test-hub-mosh.py`；显式用 `IAC_TEST_ROOT` 指向无凭据 IaC 源码副本后执行。它校验现有 VM 只读绑定、无 Terraform apply、源代码/输入/执行目标/inventory 变更拒绝、两网关审批、中断恢复、错误 Ansible host 不推进，以及终端候选包、独立 Mosh 验收与邮件模板。测试不会访问真实 BWS、上传或发信。


2026-10-30 原生终端收口：私有 test-hub-mosh.py 已改为独立 VM 原生开户测试，覆盖邮箱/规格、旧身份复用、设备地址及端口分配、所有权冲突、动态来源边界、受保护冷创建复用和修订计划路径；不再要求 VM500 两网关过渡。当时云入口 mock 测试7项包含显式 dynamic 仅开放用户 UDP51824、拒绝放宽 Spoke 来源。用户跳过的专项验收另记 acceptance_waived，不与上述测试通过混同。

## 桌面信任说明的离线合成演练（已退役）

`test-desktop-trust.py` 只演练[设备信任说明](../../docs/guides/employee-browser-lifecycle.md)里的核验规则，不读取仓库内任何运行时代码，于 2026-11-18 退役；历史版本见 Git 记录。

## Story10 真实桌面协议演练（已退役）

`test-desktop-network.py` 依赖管理员私有 helper 和 2026-10-31 固定的载荷与摘要，只能在预装 KasmVNC/XFCE/Firefox/nginx 的 Linux root 环境手工执行，于 2026-11-18 退役；历史版本见 Git 记录。外部隔离矩阵仍由 `test-network.py` 覆盖，真实桌面、浏览器信任与本人 UAT 须在现场另行验收。
