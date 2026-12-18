---
name: 'OpenBao 本地 secret 服务'
type: architecture-spine
purpose: build-substrate
altitude: initiative
paradigm: '分层信任根（bootstrap 层 → secret 层 → 消费层）+ 客户端拉取'
scope: 'OpenBao 生产实例的部署、解封、身份、TLS、网络、secret 布局、取值契约、备份恢复、告警、审计，以及 IaC 归属'
status: final
created: '2026-12-18'
updated: '2026-12-18'
binds: [R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R11, R12]
sources:
  - _bmad-output/initiative-openbao-secret-service/initiative-openbao-secret-service.md
  - _bmad-output/initiative-openbao-secret-service/requirements-2026-12-18.md
  - _bmad-output/initiative-openbao-secret-service/decisions-2026-12-18.md
  - docs/planning/2026-11-17-gateway-routeros-migration.md
  - homeassistant/packages/t7910-coordinator.yaml
---

# Architecture Spine — OpenBao 本地 secret 服务

## Design Paradigm

**分层信任根，客户端拉取。** 共三层，每层只依赖它下面的层：

| 层 | 内容 | 所在位置 |
| --- | --- | --- |
| bootstrap 层 | 启动、解封、管理、恢复、告警所需的全部材料 | Ansible Vault，外加 YubiKey 离线托管 |
| secret 层 | OpenBao 实例 | pve0 上的 VM |
| 消费层 | 各服务用自己的 AppRole 凭据按需拉取 | 各服务主机，首个是 Hermes |

```mermaid
flowchart TB
  subgraph L0["bootstrap 层：Ansible Vault + YubiKey 离线托管"]
    B0[seal key / recovery key / 管理证书 / 运行凭据]
  end
  subgraph L1["secret 层：OpenBao VM（pve0）"]
    BAO[OpenBao 2.7.4 · Raft]
  end
  subgraph L2["消费层"]
    HER[Hermes]
    SVC[后续服务]
  end
  OPS["pve0 宿主：快照拉取 + 探测"]
  BAO -- 依赖 --> B0
  OPS -- 依赖 --> B0
  OPS -- 依赖 --> BAO
  HER -- 依赖 --> BAO
  SVC -- 依赖 --> BAO
```

## Invariants & Rules

### AD-1 — 依赖只能向下 [ADOPTED]

- **Binds:** all
- **Prevents:** OpenBao 的启动、解封、恢复或告警依赖它自己保管的 secret，形成循环依赖（NFR-5）。
- **Rule:**
  - 启动、解封、续期证书、拉取快照、发送告警、灾难恢复所用的客户端侧材料，只从 bootstrap 层取得。OpenBao 没在运行时，这些材料必须照样拿得到。
  - OpenBao 签发的运维身份（例如 `ops-backup` 的 secret_id）允许存在，但它们的客户端副本归 bootstrap 层保管。

### AD-2 — 单节点；RPO 分两档；恢复有固定顺序

- **Binds:** R9, R10
- **Prevents:** 有人自行加节点；恢复点比现有最新数据还旧；新旧两个实例同时对外服务。
- **Rule:**
  - 生产实例只有一个，在 pve0 上，存储用 Raft。
  - **RPO 分两档：**
    - VM 或 mainpool 故障时 ≤ 1 小时，靠 rpool 上的每小时快照。
    - pve0 整机损失时，最多到上一次 T7910 周期，约 4 天。
  - **RTO 目标 ≤ 1 小时 [ASSUMPTION]。**
  - **路径 A（单机故障）：**
    1. 隔离原 VM，确认它不会再自己上线。
    2. 在 pve2 上用 PBS 恢复整机，tpmstate 跟着一起恢复，自动解封。
    3. 应用能拿到的最新已验证快照。
    4. 对账快照之后做过的轮换和吊销（见 AD-11）。
    5. 切换 DNS 和 inventory，然后开放客户端访问。
  - **路径 B（整机备份也不可用）：** 走灾备例外（CI-only 架构 AD-9），从 Mac 执行：
    1. 在可用节点上新建 VM。
    2. 用 Ansible 部署，seal key 取自 Ansible Vault 或离线托管，重新封装到新的 vTPM。
    3. 用 self-init 拿到临时管理权，执行 `raft snapshot restore`。
    4. 改用快照里的 `iac-admin` 身份登录验证，对账，然后开放访问。
  - 事后把 Terraform state 和 inventory 改成和现场一致。两条路径都要实测演练并计时。

### AD-3 — static seal，seal key 绑定 vTPM（不绑 PCR）

- **Binds:** R11
- **Prevents:** 解封要人工输入；明文 seal key 落盘；shim 或 dbx 更新后解不开封；各单元对 key 格式理解不一致。
- **Rule:**
  - VM 必须配 vTPM（v2.0）。
  - seal key 是 32 字节原始数据，Ansible Vault 里以 base64 存放，只在目标机上解码。
  - 加密命令：`systemd-creds encrypt --with-key=tpm2 --tpm2-pcrs= --name=openbao-seal-key`。
  - systemd 通过 `LoadCredentialEncrypted=openbao-seal-key` 解密，路径为 `seal "static" { current_key_id = "<YYYYMMDD-n>", current_key = "file:///run/credentials/openbao.service/openbao-seal-key" }`。
  - 轮换时用 `previous_key*` 配合，key id 要和 key 一一对应。
  - 磁盘上任何地方都不能出现明文 seal key。

### AD-4 — 不保留 root token；管理身份与应急路径

- **Binds:** R1, R4
- **Prevents:** 某处长期留着 root token；所有管理身份都丢了以后拿不回控制权。
- **Rule:**
  - 只用声明式 self-init 初始化，root token 用后即被吊销。
  - 自动化一律以 cert auth 的 `iac-admin` 身份调用 API；运维者本人用 userpass 的 `operator` 身份。
  - TCP listener 不强制客户端出示证书，只有 cert auth 登录才需要证书。
  - 初始化之后，由 `iac-admin` 调用 `sys/rotate/recovery/init` 生成 recovery key，并交给 AD-5 托管。
  - **应急路径**（所有管理身份都失效时）：
    1. 临时加一个只监听 `127.0.0.1` 的 listener，并临时设置 `disable_unauthed_generate_root_endpoints=false`。
    2. 在 VM 本机用 recovery key 调 `/sys/generate-root/*`。
    3. 修复管理身份。
    4. 吊销 root token，撤掉临时配置。
  - 每次升级 OpenBao 都要在演练中复核这条应急路径仍然可用。

### AD-5 — bootstrap 材料与托管

- **Binds:** R10, R11
- **Prevents:** 材料以明文散落；从零恢复时缺材料；托管位置各单元理解不一。
- **Rule:**
  - **Ansible Vault**（变量名以 `vault_openbao_` 开头）存放这些材料：
    - seal key；
    - `iac-admin` 证书私钥；
    - `operator` 初始密码；
    - 运维身份的 secret_id；
    - Resend API key；
    - Cloudflare DNS token。
  - **离线托管**只放 seal key 和 recovery key。用 age 加密，做成两个文件：
    - 一个加密给用户的 YubiKey（age-plugin-yubikey）；
    - 一个用 age 口令加密作为兜底。
    - 以后有了第二把 YubiKey，改成同时加密给两把。
  - 已接受的信任边界：
    - 能读 PBS 的人等同于能解封（整机备份里含 vTPM）；
    - 路径 B 使用 Mac 上的 vault 密码。
  - 部署时明文只经过管道或内存，任务一律 `no_log`。
  - 定时运行的服务（lego、探测、快照拉取）用 systemd 加密 credential 拿凭据，重启后仍可用。

### AD-6 — 只有一个规范 URL，证书走公网 ACME [ADOPTED]

- **Binds:** R2, R8
- **Prevents:** 不同客户端用不同地址，导致证书校验失败；首次启动没有证书；续期失败把证书弄坏；启动依赖外网。
- **Rule:**
  - 所有客户端只用 `https://openbao.willfan.me:8200`，用系统信任库校验证书，不准跳过校验。
  - 证书由 Let's Encrypt 签发，在 VM 上用 lego（`lego run`）走 Cloudflare DNS-01，DNS token 通过 `_FILE` 从 systemd credential 读取。
  - 首次签发要在 OpenBao 首次启动之前完成。
  - 续期时，证书和私钥成对写入新文件，再原子替换；失败就保留上一对。替换后经 AD-14 的统一重载入口重载。
  - 启动、重启和本地取值都不依赖 ACME、Cloudflare 或 Resend。证书还在有效期内时，外网断了也照常服务。

### AD-7 — 网络边界与源地址

- **Binds:** all
- **Prevents:** 服务暴露到公网；清单里的 CIDR 和 OpenBao 实际看到的源地址对不上。
- **Rule:**
  - 只有两个入口：
    - VM 的内网地址，nftables 只对 `192.168.1.0/24` 放行 8200 端口（22 端口同样只对这个网段放行）；
    - VM 自己的 `tailscale0`，打 `tag:openbao`，由 tailnet ACL 决定谁能访问 8200。
  - 不做端口转发，不接 cloudflared，不依赖网关的子网路由。
  - 服务清单里的 CIDR，一律填 **OpenBao 实际看到的源地址**：
    - Hermes 在网关迁移前是 `192.168.1.1/32`，迁移后是 `192.168.1.121/32`，切换当晚同步修改清单；
    - tailnet 客户端填它的 `100.x` 地址；
    - pve0 宿主填 `192.168.1.50/32`。

### AD-8 — secret 布局

- **Binds:** R1, R3, R5, R8
- **Prevents:** 路径、键名、字符集各单元理解不一；两次写入互相覆盖丢字段。
- **Rule:**
  - KV v2 挂在 `kv/`，并开启 `cas_required=true`。
  - 服务的环境变量放在 `kv/services/<service_id>/env`：
    - 字段名必须匹配 `^[A-Z_][A-Z0-9_]*$`；
    - 字段值必须是 JSON 字符串，且匹配 `^[A-Za-z0-9._~+/=-]+$`；
    - 更新时整包替换，带 CAS 版本号。
  - 不走 dotenv 交付的 secret 放在 `kv/services/<service_id>/<name>`，值不受字符集限制。
  - 运维用的数据放在 `kv/ops/`。
  - 审计粒度是“一次读取一个路径”：读 `env` 记为一条审计，不能细到单个字段，这一点已接受。

### AD-9 — 服务身份由服务清单生成

- **Binds:** R2, R3, R6
- **Prevents:** 手工建出来的身份和 IaC 漂移；跨服务越权；运维身份被通用生成器覆盖。
- **Rule:**
  - 服务清单是 inventory 变量 `openbao_services`。它是一个列表，每项包含：
    - `service_id`，匹配 `^[a-z][a-z0-9-]*$`，不能以 `ops-` 开头；
    - `source_cidrs`，CIDR 列表；
    - `required_keys`，必需键的列表。
  - Ansible 为每一项生成一个 AppRole（名为 `<service_id>`）和一条策略（名为 `svc-<service_id>`）：
    - 策略只允许 `read kv/data/services/<service_id>/*`；
    - AppRole 参数：`secret_id_bound_cidrs` 和 `token_bound_cidrs` 都取 `source_cidrs`，`token_ttl=60s`，`token_num_uses=1`，`secret_id_ttl=0`，`secret_id_num_uses=0`。
  - 从清单里删掉一项，Ansible 就删除对应的 AppRole 和策略，已签发的 secret_id 随之全部失效。
  - `ops-*` 身份（`ops-backup`、`ops-probe`）由 openbao 角色单独定义，不从清单生成。

### AD-10 — 统一的取值契约

- **Binds:** R2, R7, R8
- **Prevents:** 各服务各写一套取值逻辑；缺键时仍返回成功；脚本输出了一半就失败；日志泄露 secret。
- **Rule:**
  - 调用方式：`openbao-env-fetch --service <service_id> --credentials <dir> --require KEY [--require KEY…]`。
  - 只依赖 POSIX sh、curl 和系统 CA。`<dir>` 下放 `role_id` 和 `secret_id` 两个文件。
  - 执行流程：
    1. 登录。
    2. 读取 `kv/data/services/<service_id>/env`。
    3. 校验 `data.data` 整包：必需键都在，键名和值都合规。
    4. 校验全部通过后，一次性把 `KEY=VALUE` 写到 stdout，退出码为 0。
  - 任何失败都让 stdout 为空、退出码非零。stderr 只写阶段和错误类别，不写凭据、token 或响应体。
  - 超时：连接 0.5 秒；登录和读取各自的 `--max-time` 为 1 秒；整次不超过 3 秒。

### AD-11 — 不可用时 fail-closed；吊销与对账

- **Binds:** R4, R7
- **Prevents:** 客户端在磁盘上缓存 secret；取不到值时带着空值启动；“吊销完成”在不同单元里含义不同；恢复快照把已吊销的授权又带回来。
- **Rule:**
  - 客户端不得把 secret 写入磁盘缓存。运行中的服务继续用内存里的值；启动时取不到就不启动，并按服务自己的重启策略重试。
  - 启动适配器必须先检查 fetch 的退出码，再在主进程的同一个环境里加载变量。
  - **业务 secret 轮换**由 `operator` 负责，分三步：
    1. 用 CAS 写入新值；
    2. 重启消费方，并确认它已用上新值；
    3. 在上游让旧值失效。

    做完第 3 步才算吊销完成。
  - **secret_id 吊销**：按 accessor 销毁即可。由它签发的 token 最长 60 秒、只能用 1 次，所以吊销实际上立即生效。
  - 每次轮换和吊销都要记入运维记录（`docs/guides/openbao-operations.md` 规定格式，不记 secret 值）。
  - 恢复快照后，开放访问之前必须重放快照时间点之后的这些记录。

### AD-12 — 快照：pve0 宿主拉取到 rpool，pve2 周期同步

- **Binds:** R10, R12
- **Prevents:** 备份凭据放在 OpenBao VM 上；把不完整的文件当作恢复点；快照把磁盘写满。
- **Rule:**
  - 拉取方：pve0 宿主上的定时器，每小时一次。用 `ops-backup` 身份（策略只允许 `read sys/storage/raft/snapshot`，CIDR 绑定 `192.168.1.50/32`）。
  - 写入方式：
    1. 先写临时文件，在 rpool 的 `rpool/openbao-snapshots` 下。
    2. 校验大小、gzip 完整性，并生成 sha256。
    3. 校验通过后，原子改名为 `openbao-<UTC 时间戳>.snap`，并更新 `latest-verified` 记录。
  - 保留策略：48 份小时快照，加 14 份日快照；永远不删最后一份已验证的快照。
  - pve2 在每次 T7910 周期开机时同步这个目录。生产 VM 加入该周期的 vzdump 作业。

### AD-13 — 告警：按项检查，发邮件 [ADOPTED]

- **Binds:** R12
- **Prevents:** 一个故障掩盖另一个；`/sys/health` 正常但审计已经坏了，却没人发现；证书阈值和续期窗口重叠，造成误报；邮件发送失败后状态丢失。
- **Rule:**
  - pve0 宿主上的 `openbao-probe` 每 5 分钟检查一次，各项分别维护状态：
    - **health / sealed：** 用 `ops-probe` 身份登录后，读一次 `kv/ops/canary`。这一步也能发现审计失败。
    - **证书剩余天数：** 少于 10 天就告警。
    - **快照：** 状态分为未开始、执行中、失败、成功但已过期；超过 75 分钟没有新的已验证快照就告警。
    - **磁盘：** `rpool/openbao-snapshots` 的可用空间。
  - VM 本机的 watcher 检查两项：VM 磁盘用量、lego 续期是否失败。
  - 状态持久化保存。Resend 接受了请求才推进状态；发送失败就重试；故障持续期间每 6 小时重发一次。
  - 已知缺口：pve0 整机故障时没有任何告警（见 Deferred）。PBS 作业失败仍由 T7910 周期已有的通知负责。

### AD-14 — 审计与统一重载入口

- **Binds:** R5
- **Prevents:** 有人通过 API 关掉审计；证书续期和日志轮转各自发 SIGHUP，互相撞车。
- **Rule:**
  - 审计设备只用 `server.hcl` 里的 `audit "file"` stanza 声明，写到 `/var/log/openbao/audit.log`。
  - 所有 SIGHUP 都经过 `openbao-reload.service`，串行执行：lego 部署 hook 和 logrotate 的 postrotate 都调用它。
  - 审计日志保留 90 天。审计全部写失败时 OpenBao 会拒绝请求，必须在演练中证实这一点。
  - 最低版本 2.7.4（文件审计写失败后能自行恢复，是这个版本才修好的）。

### AD-15 — 每类对象只有一个写入方

- **Binds:** all
- **Prevents:** 同一个对象有两个写入方，互相覆盖。
- **Rule:**

| 对象 | 创建者 | 之后的写入者 |
| --- | --- | --- |
| cert auth 挂载、`iac-admin` 证书角色与策略 | self-init（只在 t0） | Ansible（轮换证书时先加新的、验证通过，再删旧的） |
| 其他挂载、策略、AppRole、`ops-*` 身份 | Ansible | Ansible |
| `operator` 账号 | Ansible（只在不存在时创建） | 运维者本人 |
| recovery key | `iac-admin` 运行 `sys/rotate/recovery/init` | 同一流程，按需重新生成 |
| secret 值（`kv/services/*`） | `operator` | `operator` |
| `kv/ops/canary`（非 secret 的探测标记） | Ansible | Ansible |
| 服务的 secret_id | `deploy-openbao.yml --tags openbao_issue_secret_id -e service_id=<id>` | 同一 tag，先装新的再吊销旧的 |
| 交付给服务端的凭据文件 | 服务所有者（Hermes 项目） | 服务所有者 |

### AD-16 — 范围归属与交接

- **Binds:** R1, R8
- **Prevents:** IaC 自身的 bootstrap 凭据被迁进 OpenBao，形成循环依赖；旧的明文没人清理。
- **Rule:**
  - 第一期 OpenBao 只存消费层服务的 secret。IaC 的 bootstrap 凭据继续放在 Ansible Vault（AGENTS.md）。
  - Hermes 的切换由 Hermes 项目执行，包括删除 N100 上 `API_SERVER_KEY` 的明文，并留下证据。
  - 测试床的明文解封文件，在 WILL-29 结束后由用户处置。

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| 命名 | 服务用 `service_id`，运维身份以 `ops-` 开头，Ansible 变量以 `openbao_` 开头，vault 变量以 `vault_openbao_` 开头，tag 以 `openbao_` 开头 |
| 客户端凭据文件 | `role_id`、`secret_id` 两个文件，权限 0400，属主是实际运行 fetch 的 UID；放在哪里由服务所有者决定 |
| 日志与时间 | 写 journald，时间用 UTC 的 ISO 8601，不记任何凭据或 secret 值 |
| 版本 | OpenBao 和 lego 都钉死版本并校验 sha256；升级要单独开 story，并复核 AD-4 的应急路径 |
| 外网依赖 | ACME/Cloudflare（续期）、Resend（告警）、Tailscale 协调服务（tailnet 入口）都只是外围依赖，是 NFR-1 的已接受例外，不进启动路径 |

## Stack

| Name | Version |
| --- | --- |
| OpenBao | 2.7.4（最低版本，2026-12-17 已核实） |
| lego | 5.10.3（2026-12-14 已核实） |
| Guest OS（`ubuntu-24.04-template`） | Ubuntu 24.04，systemd 255（仓库已在用） |
| bpg/proxmox provider | 0.118.1（仓库已锁定，支持 `tpm_state`） |
| Let's Encrypt | ACME v2，DNS-01；2027-02-10 起签发 64 天证书 |

## Structural Seed

```mermaid
flowchart LR
  subgraph pve0
    VM["openbao VM（mainpool）\nOpenBao · lego · watcher · tailscale · vTPM"]
    HOST["pve0 宿主\nopenbao-probe · 快照拉取\nrpool/openbao-snapshots"]
  end
  subgraph pve2["pve2（周三、周六周期开机）"]
    PBS[PBS VM249]
    SYNC[快照同步副本]
  end
  LAN["LAN 客户端 / Hermes\n（.1，迁移后 .121）"] -->|HTTPS 8200| VM
  TS[tailnet 客户端] -->|tailscale0| VM
  HOST -->|snapshot / probe| VM
  PBS -.->|周期整机备份| VM
  SYNC -.->|周期同步| HOST
  VM -->|DNS-01 续期| CF[Cloudflare / LE]
  HOST -->|告警| RS[Resend]
  VM -->|告警| RS
```

```mermaid
sequenceDiagram
  participant S as openbao-env-fetch
  participant B as OpenBao
  S->>B: POST /v1/auth/approle/login（≤1s）
  B-->>S: client_token（60s，1 次）
  S->>B: GET /v1/kv/data/services/<service_id>/env（≤1s）
  B-->>S: data.data
  S->>S: 校验必需键、键名、值
  S-->>S: 一次性 stdout KEY=VALUE；否则空输出 + 非零退出
```

```text
terraform/proxmox/openbao.tf               # 生产 VM + ansible_host；VMID/IP 待定
terraform/modules/proxmox-vm/              # 新增可选 tpm_state 变量，默认关闭
ansible/playbooks/deploy-openbao.yml       # Deploy + Verify；tag openbao_issue_secret_id
ansible/playbooks/deploy-openbao-ops.yml   # pve0 宿主：快照拉取 + probe
ansible/roles/openbao/                     # 服务端：安装、server.hcl、self-init、seal credential、lego、watcher、nftables、tailscale、reload、身份
ansible/roles/openbao-ops/                 # pve0 宿主：openbao-probe、快照拉取与保留
ansible/inventory/group_vars/openbao/      # openbao_services 服务清单
scripts/openbao-env-fetch.sh               # 客户端取值契约（AD-10）
docs/architecture/openbao-secret-service.md # 中文设计文档
docs/guides/openbao-client-onboarding.md   # 接入规范（R6、R7）
docs/guides/openbao-operations.md          # 轮换与吊销记录格式、路径 A/B、应急 generate-root、演练记录
```

## Capability → Architecture Map

| Capability / Area | Lives in | Governed by |
| --- | --- | --- |
| R1 集中存储 | `kv/services/*` | AD-8, AD-15, AD-16 |
| R2 自动读取 | AppRole + `openbao-env-fetch` | AD-9, AD-10 |
| R3 只读自己的 | `svc-<service_id>` 策略 | AD-8, AD-9 |
| R4 新增、轮换、吊销 | `operator`；签发 secret_id 的 tag；运维记录 | AD-11, AD-15 |
| R5 访问可追溯 | 审计日志 | AD-8, AD-14 |
| R6 接入规范 | `docs/guides/openbao-client-onboarding.md` | AD-9, AD-10 |
| R7 不可用时的行为 | 接入规范 + 取值脚本 | AD-10, AD-11 |
| R8 Hermes 取值 | `kv/services/hermes/env` + 取值脚本 | AD-6, AD-7, AD-10, AD-16 |
| R9 物理机故障恢复 | 路径 A | AD-2 |
| R10 从零恢复演练 | 路径 B + 快照 + 托管 | AD-2, AD-5, AD-12 |
| R11 自动启动 | static seal + vTPM | AD-3, AD-5 |
| R12 邮件告警 | `openbao-probe` + watcher；三类告警各实测一次 | AD-13 |

## Deferred

- **生产 VM 的 VMID、IP，以及是否复用测试床**：等 WILL-29 结果。
  - 若复用测试床，必须先由 WILL-29 交接，再把 state 所有权单一迁移过来，不能让两个资源同时管理同一台 VM。
  - 演练用的实例要用独立地址和 inventory。
- **`openbao.willfan.me` 的解析**：
  - LAN 侧：现在用网关 dnsmasq，迁移后用 AdGuard 重写。
  - tailnet 侧：用 split DNS 解析到 VM 的 tailnet 地址。
  - 两边都要改网关或 tailnet 配置，需用户授权，在部署 story 里定。不变量是“所有客户端都用规范 URL”。
- **pve0 整机故障时的告警**：等 Prometheus/Alertmanager 监控栈，或者网关迁移后 N100 能承载探测时再补。
- **多节点 HA、更短的异地 RPO**：要等有第三台常开机器再说。
- **其他 IaC secret 迁入 OpenBao、RemoteCC 的 BWS 凭据迁移、动态 secret 引擎、OIDC、secret_id 自动轮换**：确有需要再做。
- **跨节点恢复后 vTPM 能否解密、PVE 9 备份带 TPM 的 VM 是否稳定**：没有官方文档明说，在第一个演练 story 里实测。
