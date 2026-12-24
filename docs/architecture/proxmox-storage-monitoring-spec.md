# Homelab 统一监控与安全告警设计（修订稿）

> **版本**：0.7.1（v11.1，v11 复审 APPROVE 后按 6 条 P3 注记定稿；仅设计，未实施）
> **日期**：2026-12-18
> **状态**：设计草案；阶段 0 五项待决（P2-a～e）已由 Will 于 2026-12-17/18 定案，v9 审查后的补充决定于 2026-12-18 确认（评论 #153），v10 复审后的 scrub 调度决定同日确认（评论 #155、#156），v11 复审 APPROVE（评论 #157），见 §6“阶段 0 决策”。监控栈仍未实施、未部署；§1.3 所列为已实际执行的少量运维改动，不代表监控已上线
> **基线**：原 v0.1 固定于 `blue126/IaC` commit `0ce557369dba02d26aa24c82e97ec3d2b7df4d3a`。主会话于 2026-12-14 通过公开 GitHub API 核对，查询时 main 同 SHA，非 GitHub MCP 结果。2026-12-18 复核：main@`e7df2d615ca36934bfb97410a9020e8260e5d639` 中该文件 SHA256 仍为 `4fd744c5…cc8d`，与固定原文一致。
> **范围**：在同一文件扩展原 Proxmox 存储监控规范；若采纳，本稿取代 v0.1，附录 A 是保留的实施与验收约束。旧稿的部署位置、通道现状与统一月度 timer 等历史假设如有冲突，以新版正文为准。不授权任何运行时变更。

## 1. 现状、目标与边界

### 1.1 已知现状（仓库声明，不代表本次现场核验）

- README 描述基础设施包括 pve0/pve1 Proxmox 集群、独立 pve2、OCI；PBS 是 pve2 上的 Proxmox VM。备份作业及保留策略由 PVE/PBS 管理。
- README 的 HAOS 位于 pve1 VM114 是旧信息。按 `docs/guides/proxmox-pve1-shutdown.md` L5–9 与 `docs/architecture/homelab-iac-architecture.md` L753，迁移后为 **pve0 VM114**；pve1 仍是集群成员，当前开关状态未知。
- 仓库路径 `homeassistant/packages/t7910-coordinator.yaml` 定义每分钟一次 state-machine tick 和 HA 启动恢复；`t7910-power.yaml` 定义持久 helper 与入口脚本；`homeassistant/scripts/t7910_engine.py` 是无自身持久状态、每次推进一个幂等步骤的 Python 引擎，读取 HA helper 作为输入。包注释记载每周三/六 23:45 定时请求；README/事故记录说明 pve2 上 PBS 按需运行。上述是仓库代码/文档声明，不是本次对 HA 实际加载版本或现场状态的核验。
- 固定提交的 `docs/architecture/backup-architecture-consolidation-spec.md` D18 L468–479 是历史直通要求；较新的 v1.16 L13（上下文 L11–17）记载 `tank` 包含 HITACHI 8TB SAS 镜像、WD Red Plus 6TB 镜像和 SM963 NVMe special mirror，不能按旧两盘描述限定范围。此为核查线索，不是现场拓扑；按受审 inventory 核对 PBS 身份、直通关系及池成员，不硬编码旧 PBS VMID。
- 原 v0.1 是延期实施草案：pve0/pve1 的 SMART、ZED、逐池 scrub timer 与 journald 为本地基础；Prometheus/Grafana/exporter/Alertmanager 是集中监控阶段的设想。原文没有证明这些配置已经部署。
- `docs/planning/PLANNING.md` 将 Observability 列为待开始，提出 Prometheus+Grafana 与日志方案评估；其中“硬件足以支撑重型日志栈”属于规划判断，不是容量实测。
- `docs/troubleshooting/2026-08-05-backup-outage.md` 记载 T7910/PBS 备份调度与电源计划未闭环、无备份新鲜度告警和恢复演练；报告明确区分证实与推断，状态草案且历史证据有缺口。另以 `docs/learningnotes/2026-12-05-t7910-backup-engine-vmid-drift.md` 的近期学习记录作为 HA/T7910 协调流程参考；两份材料均是仓库文档声明，不等同当前现场运行状态。本设计不以 8 月事故草案替代 12 月学习笔记，也不把历史配置当成现状。
- 本次未读取服务运行状态、现有告警配置或个人日志，也未访问凭证。不得把下文建议当作已部署事实。

### 1.2 目标与非目标

目标是以可解释、低噪声、可人工处置为先，逐步覆盖存储/主机/服务可用性、集中日志及安全事件。保留 `smartd`、ZED、错峰 scrub、journald、稳定设备标识及停止上报告警。所有检测规则应确定性、可测试；AI 不参与是否触发告警的判定。

非目标：自动封禁、隔离、修复、重启或变更防火墙；替代 PBS/PVE 备份；把代码合并、CI 通过或部署成功推断为服务健康；读取凭证、采集无关个人内容；通知渠道与去重按 §6 D-e；具体维护窗口仍随各次变更单独确定。

### 1.3 现场核验与已实施改动（2026-12-17/18，homelab-admin 只读核查；改动均经 Will 在会话中直接授权）

以下为现场观察，时间点之后可能变化；与 §1.1 仓库声明冲突时以本节为准，并需回写仓库文档。

- **节点角色**：pve0 是唯一常在线主机。pve1 定为人工接管的冷备，2026-12-17 升级到 PVE 9.3.1 / 内核 7.0.14-34 后关机；此后集群为 pve0 1 票 + N100 QDevice 1 票 = 2/3，**QDevice 失联即失去 quorum**。pve2 按需开关，有时会连续开机一段时间，不是常在线主机（Will 2026-12-17 确认）。
- **HAOS** 为 pve0 VM114；PBS 为 pve2 VM249（192.168.1.249）。
- **备份调度**：HA 引擎在每周三、周六 23:45 发起备份，参数读自 pve0 上 `enabled=0` 的 PVE 作业 `69f0f583-9878-40b2-bd3a-ee6253ef0842`，作业中写死了 VMID 列表。2026-12-18 15:58 在列表中加入 CT110；CT111（Time Machine fileserver）经 Will 决定明确排除，其 `mp0` 仍为 `backup=1`，与该决定不一致，待清单入 IaC 时统一处理。pve2 上的 guest 不备份。
- **PBS smartd**：原因 `ConditionVirtualization=no` 不启动，6 块直通盘此前没有 SMART 监控。2026-12-18 15:07 增加 drop-in `smartmontools.service.d/10-allow-vm.conf` 后启用，已监控 2 SATA + 2 SAS + 2 NVMe。IaC 回写卡已申请。
- **PBS `tank`**：13T，已用 1.3T，ONLINE；最近一次 scrub 耗时 1h22m，0 错误，由 Debian zfsutils 每月 cron 触发（每月第二个周日 00:24；其前一晚必为周六，此时 pve2/PBS 正为 23:45 的备份开机，因此该 cron 实际总与备份重叠）。按 §6 D-c，pve2 与 PBS 将停用该 cron，改由备份流程调度。2×WD 6TB 从未做过自检，2×HGST 8TB 只做过短测。已排定一次性长测基线（2026-12-18 23:00，transient `smart-long-baseline.timer`/`.service`），结果待查；该单元为一次性，读取结果后删除，不回写 IaC，在删除前计为已知漂移。
- **通知现状**：pve0/pve1 使用 PVE 通知 → Gmail SMTP 587 + Bark。pve2 与 PBS 原本只有 `mail-to-root`，无中继且 25 端口被 ISP 封锁，实际发不出；2026-12-18 16:09 已比照 pve0 补配 Gmail + Bark，测试返回成功，Will 已于当日确认实际收到 Gmail 与 Bark。PBS 卡住的 4 封邮件已按 Will 指示清除，未查看内容。三处的通知配置——pve0 集群（与 pve1 共用 `/etc/pve`）、pve2、PBS——均不在 IaC 中。
- 上述手工改动属于已知漂移，按 §6 D-d 的回写项处理；一次性长测单元按上条在读取结果后删除。

## 2. 最小可行架构（建议）

先做 metrics、基本服务探测与告警；集中日志在下一阶段加入。建议由独立监控 VM 承载，避免把监控栈与应用容器/日志访问权限混为一体。初步资源估算：4 vCPU、8 GiB RAM、32 GiB 系统盘、100–200 GiB 独立日志盘，日志保留 14 天；这是按小型家庭环境的规划起点，不是测量结果或容量承诺，须以实际样本量、索引/压缩开销和磁盘增长验证。指标先保留 30 天为建议值，须经 Will 确认。

```text
Logs (two paths; Loki on the monitoring VM):
PVE/PBS/OCI: journald -> source-host local Alloy (filter/redact) -> monitoring VM: Loki
OpenWrt: controlled syslog -> monitoring VM syslog receiver/forwarder (e.g. Alloy) -> monitoring VM: Loki

Metrics and alerts (monitoring VM, proposed host: pve0):
node / PVE / ZFS-SMART exporters -> Prometheus -> rules -> Alertmanager -> Bark + Gmail (see §6 D-e)
Grafana -> Prometheus / Loki (queries)
HTTP / TCP / DNS targets <-> blackbox exporter (monitoring VM or probe node) -> Prometheus

Independent failure domain: heartbeat and deadline checks -> independent notification path
```

数据流约束：Prometheus 主动 scrape 只读 exporter；blackbox exporter 执行受限的 HTTP/TCP/DNS/ICMP 探测；Grafana 查询，不承载唯一告警逻辑；Prometheus 规则经 Alertmanager 分组、去重、抑制和路由。日志代理按 §3.2 的多路径并集筛选，只发送允许的脱敏字段，Loki 用于检索与规则告警，不作为长期合规审计库。

备份事件与实时抓取分离：pve2 默认离线，不能依赖 PBS exporter 在线才能判断备份新鲜度。常在线侧（HA 协调器或经确认的常在线监控源）应持久记录每个预期备份对象的最近成功完成时间、任务结果及覆盖清单；另以预期截止时间检测“从未启动/无数据”和“有数据但已过期”两类情况。`pve2/PBS` 主机/服务可达告警仅可在协调信号有效且明确无运行需求时抑制；固定日历或备份截止状态不能单独决定正常离线。备份缺失、失败和截止逾期告警不得被主机 down inhibition 或 maintenance silence 抑制。没有独立于 pve2 的证据接收与期限评估，就不能声称具备冷机备份 dead-man。

### 部署与故障域

- **建议位置**：独立 VM 暂放 pve0（需独立确认资源/VMID/IP/备份）；不放 PBS 或 pve1。pve0 发生故障时，监控服务及由它产生的通知也会失效，单 VM 不构成 HA。
- HA/备份触发与拟设监控 VM 同在 pve0，整机故障可能同时切断触发、观测和通知。**异故障域 dead-man 必需**：不依赖 pve0、HA 或按需 pve2 的常在线探测器独立检查 HA tick、监控链 heartbeat 和**备份轮次**截止，能独立通知。按 §6 D-b，由 N100 承担心跳接收与主动探测，直接经 Bark（静默级别）和 Gmail 通知。备份心跳只在本轮清单内**全部对象**成功时发送，因此任一对象持续失败最迟在 5 天期限后由 N100 发现；**逐对象**截止检查由 pve0 上的监控 VM 承担（§6 D-d）。已接受的盲区见 §6 D-b：全家断电或断网、N100 自身故障、pve0 故障期间无逐对象截止检查、Bark/Gmail 服务方故障；dead-man 服务自身故障由监控 VM 反向探测覆盖。除上述已接受项外，缺任一环节须标盲区，阶段 2 不通过。仅把消息发往外网不构成独立探测。
- `pve0/pve1` 按集群节点分别标记，不能将集群 quorum/节点失联等同服务故障；`pve2` 标作 standalone，不假设加入集群或受同一维护状态管理。PBS 是 pve2 上的 VM 与独立被监控服务，不将其与 PVE 节点混为一类。仓库 README 和 QDevice 架构记载 pve0/pve1 各 1 票、N100 qnetd 1 票、总票数 3/quorum 2；见证不可用但两节点均在线时仍有 quorum（2/3），应发 QDevice/冗余退化告警（Warning）；单台 PVE 存活且见证不可达仅 1/3 票、失去 quorum，应发 quorum 丧失告警（Critical）。由于 pve1 常态关机，QDevice 离线的级别按 pve1 状态区分：pve1 关机时 Critical（再失一票即无 quorum），pve1 开机时 Warning；quorum 丧失触发时抑制同时触发的 QDevice 告警（§6 D-b）。两者用合成票数状态分别验收，且与服务健康、VM HA 或共享存储分别建模；不从“集群有 quorum”推断 guest/service 健康。票数为仓库声明，现场状态及故障演练未验证。
- **pve1 长期停机**按 §6 D-b 以 host_vars `expected_online=false` 静态声明（对象、原因与责任人写在 IaC），取代原“起止与复核期限”的到期声明：复核改由每月一次的开机就绪检查承担，上次检查超过 40 天报 Warning；月度检查期间 pve1 在线不算异常。只免相应可达性噪声，不改投票或掩盖冗余风险。pve1 有意离线、pve0 与见证有效时也有 2/3，但应显示计划性单节点运行、依赖见证，不报见证故障；与双节点在线失去见证、失去 quorum 分开判断。
- **pve2/PBS 默认离线与按需启动**：仓库事故记录、HA 包/引擎及 2026-12-05 T7910 备份引擎 VMID 漂移学习笔记说明其由 HA 协调流程按需运行备份循环，并非持续在线；本结论不以备份是否临近截止或固定日历停机窗为前提。只有协调器信号可读、有效且明确无运行需求、无未完成转换时，才将离线的 `pve2` 视为正常 `expected_offline`；信号缺失、过期、冲突或 HA/采集源不可用均为 `unknown`，不可按正常离线抑制告警。真实启动请求进入 `starting_grace`，宽限结束仍无 host 正向在线证据为 `startup_timeout`。若此前处于运行/就绪态而 host 突然失联，应告警可达性；若 host 已就绪但 PBS VM/API 尚未就绪，应分别告警 PBS ready 超时。正常离线但任一对象备份缺失或已逾期时只报相应备份异常，不报 host-down。主机可达性 silence/inhibition 只匹配 `alert_class=reachability`，不得匹配备份、协调器或数据新鲜度告警。
- **受控关机**：仅新鲜、明确且匹配本轮的关机意图登记（`planned_off`；迁移前即 HA 关机声明）进入 `stopping`，映射见下文 D-a 条。在有限宽限内，预期的 PBS、host 依次退出不算运行期掉线；获协调完成、独立离线证据且无运行需求后才转 `expected_offline`。明确拒绝立即报 `stop_rejected`，有效声明下逾期未完成报 `stop_timeout`；不得自动重试关机。声明失效、冲突或观测中断转 `unknown`，同实例同周期合并一次协调异常并保留各项证据，不因各层探测失败重复通知，不按正常离线静默。任何转换均不暂停备份截止检查。
- 监控信号应分别记录 pve2 的授权开机请求、host 正向在线证据及 PBS API/VM ready 证据；`ping`/端口/HA socket 单项只证明相应层可达。仓库引擎代码将启动 deadline 设为 600 秒（注释引用 WILL-61 的约 230 秒 host boot 观测，另设 120 秒 PBS VM start grace）；这仅是代码/历史注释，不等于当前现场启动时间保证。复用前须重新校验，不能把该常量当成已验证监控阈值。HA 引擎自身需独立存活监测：每分钟 tick 连续失败应告警；监控 VM、HA 或链路异常时，经独立故障域检查 heartbeat/协调器状态，若没有外部通知路径明确标为盲区。对相同实例/失败阶段/周期告警分组去重，恢复后关闭该组；升级状态可通知一次，不按 tick 重复轰炸。
- **D-a 定案与上文状态模型的映射（2026-12-18；v10 补全）**：pve2 的计划内开关机统一经同一入口执行，入口在动作前向常在线的监控登记意图：`on`，或 `planned_off`（可附带下次唤醒时间）。监控以最后一条意图为准，判定表见 §6 D-a。**D-a 取代上文 `expected_offline` 的判定条件**，映射如下：
  - 上文“协调信号有效且明确无运行需求” = 最后一条有效意图为 `planned_off` 且已过关机宽限。`planned_off` 不随时间过期（无唤醒时间者无限期有效），因此上文“信号过期 → `unknown`”不再适用于 pve2 开关机。上文其余 `unknown` 条件的对应：“信号缺失” = 从未登记 → 意外离线（不是 `unknown`）；“声明失效”不再适用；“观测中断 / HA 或采集源不可用” = 意图源不可读 → `unknown`。
  - **有效意图**：到达已登记的唤醒时间，即视同登记 `on`（无需另行登记），因此 rtcwake 正常唤醒后的在线不会命中 `planned_off`。“意图冲突”指同一时刻存在两条不一致的登记，例如 HA 与 pve2 入口在交接期各自登记了相反意图；冲突 → `unknown`。
  - `unknown` 仅用于：意图存储或登记源不可读；意图冲突；本轮 `planned_off` 之后**已确认离线**、有效意图仍为 `planned_off` 时又上线（例如手工开机未登记）。`unknown` 不抑制任何告警，同一轮去重后只提醒一次。
  - 过渡态保留：登记 `planned_off` 后进入 `stopping`（关机宽限，暂定 10 分钟，演练实测后调整），期间在线不算 `unknown`；宽限到期仍**从未出现离线证据** → `stop_timeout`（与 `unknown` 互斥：`stop_timeout` 指没关下去，`unknown` 指关了又起来）；入口明确拒绝 → `stop_rejected`。登记 `on`（或到达已登记的唤醒时间）后进入 `starting_grace`（开机宽限 10 分钟），期间离线不算意外离线；到期仍无 host 在线证据 → `startup_timeout`，即 D-a 的“唤醒失败”。
  - 登记方：备份协调迁到 pve2 之前，由现有 HA 协调器在发起开机或关机时登记，上文“HA 声明”即此登记。迁移后，关机由 pve2 入口脚本登记；用 rtcwake 关机时同一次登记附带唤醒时间；由外部发起的开机（HA 或 WOL）由发起方登记 `on`。
  - 不经入口的关机一律按意外离线告警，由 Will 人工确认。
- 常在线侧应为预期备份对象保留每次作业的成功/失败、结束时间、任务标识和覆盖对象摘要，保持独立于 PBS 实时 scrape。基线须由受审阅的备份对象清单提供；“无任务结果/无成功时间”与“最近成功早于 deadline”各自告警。deadline 是常在线检查，不因 pve2 离线、host down inhibition、临时维护 silence 而抑制；其通知渠道若跟 HA 同故障域则明确无法覆盖 HA 全失。

- **临时维护停机**：维护前经人工在 Alertmanager 对准确实例/告警组设有到期时间的 silence，并记录变更/结束时间；节点预期停机不可简单关闭 dead-man 规则。silence 到期后告警自动恢复，不允许无期限静默。备份截止告警与 HA 自身告警不纳入该主机 silence。
- **周期性计划停机**：如实施已批准的周期计划，只将其用于主机/服务可达性告警的有限 silence；正常离线分类仍须以当时有效的协调器信号和“无运行需求”为依据，不能由固定日历、备份截止状态或可达性 silence 单独推出。时区与责任人待定。备份 deadline、证据缺失与 HA/协调器故障始终独立运行。具体日历尚未从现场验证。

## 3. 指标、日志与探测范围

### 3.1 Metrics：第一期优先

1. 磁盘按协议采集 SMART overall、可用性、温度及自测状态。**ATA**：Reallocated Sector Count、Current Pending Sector、Offline Uncorrectable、UDMA CRC error count 及其增量。**SAS**：恢复原规范 L82 的 SAS grown defect list（增长缺陷数），并对 read/write/verify uncorrected errors 分别取值；四项均保留累计计数和同盘跨样本增量，不套用 ATA 属性或以 ZFS 错误替代。换盘、计数回退或基线缺失须标记并重建基线，不算正常零增长。**NVMe**：Critical Warning、Available Spare/阈值、Percentage Used、Media and Data Integrity Errors、Error Information Log Entries、温度及自测状态。ZFS 保留 pool/vdev state、read/write/checksum error 计数及增量、容量、fragmentation、scrub/resilver 状态和最近成功时间、ARC、dataset quota。设备标识优先 WWN/serial/`/dev/disk/by-id/`，绝不以易变 `sdX` 为告警主键。数值可用性依设备/控制器而异，实施前核对支持；不支持的字段记录 unsupported，不伪造为 0。
2. 主机：node exporter 提供 CPU、内存、文件系统/inode、I/O、网络与 systemd 可用指标；PVE exporter 采用经测试的只读 API 权限。PBS 指标/任务状态优先用 PBS 支持的只读接口/exporter；其具体选择须验证接口覆盖和维护状态。
3. 服务探测：blackbox exporter 探测用户实际入口的 DNS、HTTP(S)、TCP 和证书有效期；探测成功只证明被测路径/响应可用，不证明完整功能。对备份仅看服务端口不够，须由 PVE/PBS 任务结果/最近成功时间及恢复演练分别验收。
- **按存储所有者分链路**：pve2 的 smartd、ZED、scrub 和 exporter 只覆盖宿主直接可见的设备及本地池。PBS 客机另建直通盘 → 客机 smartd、客机内 ZFS 池（含 special vdev）→ 客机 ZED 与逐池 scrub 两条链路，分别留存客机 journald 事件，经客机只读 SMART/ZFS 指标源 → Prometheus → 规则 → Alertmanager。按客机、池、vdev 与 WWN/serial 映射，独立核验采集和最后成功时间；宿主健康或 PBS API 可用均不能替代客机证据。
- **阶段 1 只读核验（未执行）**：在各所属系统逐盘以 `smartctl -x <device>` 核对协议、身份、字段可见性与指标映射。对直通、控制器或权限导致的盲区逐项记明原因、影响、责任人与复核期；优先核对能映射到同一物理盘的只读 HBA/控制器遥测。无等价来源时，列出 ZED、池错误趋势、scrub 及人工复核等有限补偿，明确仍不可见的固件信号，不计完整覆盖。
- 设备与池清单、各节点支持情况、池排除项、SMART short/long 自测周期及 scrub 周期/错峰时点都需实施前以 inventory/现场状态核实。现稿不臆造池名或硬件映射。
- **scrub/SMART 时间预算**：前轮许可的 PLANNING、备份架构规范、存储规范、QDevice 文档及 T7910 事故记录未提供当前每次宿主机在线窗口长度、pve0/pve1/PBS 客机各池 scrub 实耗、SMART long test 实耗或中断恢复统计。以上均标记为未知；没有依据断言任何测试“跑不完”。实施前分别记录 pve0、pve1（先核实运行模式）、按需运行的 pve2，以及 PBS VM 客机内 ZFS 池的池容量/数据量、完整运行开始/结束时间和任务 I/O；从 SMART extended self-test 日志获取设备模型、预计时间和实测完成时间。其中已定案（§6 D-c）：scrub 逾期阈值 40 天、HDD 长测每半年一次，均按上次完成时间判断；已实测：PBS `tank` scrub 1h22m（§1.3）。仍未知：pve0/pve1 各池 scrub 实耗、SSD/HDD long test 实耗、pve2 在线窗口长度。这些缺项不阻止按 D-c 启用逾期阈值，但阶段 1 须补测，并据实测复核阈值与窗口。
- 根据测量结果，为常在线节点安排彼此错峰的专用/延长 scrub 与 SMART 窗口；pve2 与 PBS 客机池的 scrub 按 §6 D-c 作为**备份流程的最后一步**：备份完成后，若某池上次 scrub 完成已满 28 天，协调器即发起 scrub，**等全部完成后再关机，不设时间上限**；pve2/PBS 上的 Debian scrub cron 停用。HDD 长测仍只在 `keep_on` 长开机窗口内进行（`keep_on` 即 `input_boolean.t7910_keep_on`，迁到 pve2 后由协调器的等价开关承担）。若关机时任务仍在运行，先记录为 interrupted/unknown，不把中断计为成功；任务状态需能跨开机恢复并记录跨窗口的起始、续跑/完成和最终结果。过截止时间无成功完成证据才报 stale/overdue。唯一已定案的关机延迟是 §6 D-c 的“备份后 scrub 完成前不关机”；其余关机安全策略和是否延迟关机仍由另行批准流程决定，设计不擅自阻止或延迟 HA 关机。
- 保留原有边界：role 不创建、导入、销毁 ZFS 池，不自动执行破坏性 SMART 测试；周期健康自测只可在经批准的设备/窗口执行。

### 3.2 Logs：Alloy + Loki 的评估结论

Alloy + Loki 是建议候选而非已选型：Alloy 负责采集/过滤/转发，Loki 存储检索，Grafana 可统一查询；相对全文搜索型重型平台，预期运维成本较低，但实际磁盘、CPU、标签基数和检索体验必须用本环境日志量验证。采用时限制为少量主机安全/系统/备份事件，先不全量收集业务容器日志。

日志初始范围候选：pve0、pve2/PBS、OpenWrt、OCI；是否纳入 pve1、Jenkins 与其他主机需明确数据量、日志可访问性和责任边界。PVE/PBS/OCI 的 journald 在各自源主机由 Alloy 本机读取并过滤后发送；OpenWrt 不采 journald，使用受控 syslog 转发（来源 ACL、传输保护与缓冲能力需 PoC 验证）。

**安全事件采集与低基数要求（设计补充）**：不能把所有事件强制限制在 `auth` facility，也不能只依赖 `unit` 白名单。以多路径并集筛选：`auth`/`authpriv` facility、允许的 `SYSLOG_IDENTIFIER`（包括 sshd、sudo、su 及目标版本实际使用的 PAM/登录代理）、经核实的服务单元，以及 PVE/PBS Web/API 与任务相关日志源；逐项确认其实际 facility/identifier/unit 组合，避免重复事件或漏收。PAM 事件可能在动态 `session-*.scope`，须纳入内容筛选并归一 scope 标签。接收端按认证身份绑定 `sender_host` 与 `sender_trust`，强制将 `host` 标签设为 `sender_host`；源端在脱敏前仅按登录客户端来源清单计算 `client_trust={approved,unlisted,unknown}`，无法确认真实客户端时为 unknown。`sender_trust` 与 `client_trust` 仅保留为受控非索引字段，两者不得互相授信；不得把任意客户端 IP 或自报 host 变成标签。将 `session-*.scope` 归一为固定 `session_scope`，移除或归一 PID、UID、动态 scope 名称、完整命令行和路径等高基数字段。用合成 sshd 失败/成功、sudo、su、PAM session、PVE/PBS 登录与任务事件逐类验收可检索性；同时断言索引标签只含低基数 host/source/unit/severity，不含账号、地址、PID、session ID、UPID、任意 URL。

按版本核实 PVE/PBS 的 `access.log` 等非 journal 来源，不能仅凭 HTTP 状态判定认证结果；Tailscale SSH 不假定经过系统 sshd。对应审计源、脱敏能力与合成覆盖未经确认前列为盲区，不扩大采集范围。

**日志写入安全（最小要求）**：每个推送来源须能鉴别；可信来源由接收端根据已验证身份强制绑定 host，不接受来源自报 host 覆盖身份。传输须受保护，监听仅允许明确的来源地址/端口；不能实现端到端设备身份验证的传统 OpenWrt syslog 来源标记为低可信，不可据此单独触发“可信主机行为”结论。区分四条边界：源主机 Alloy → Loki 日志推送、Prometheus → exporter 指标拉取、OpenWrt → syslog 接收端、OCI → 私网/受保护入口；不把推送端口对不可信网段开放。员工工作区、RemoteCC 及其他不可信网段不得访问日志接收端或 exporter；exporter 仅允许 Prometheus 从受控网段拉取。具体协议/身份绑定和防火墙范围是实施前验证门槛；单靠来源 IP/查询侧 RBAC 不构成写入身份验证。每来源限流/配额可作为容量保护选项，不强制 mTLS，也不引入新平台。

脱敏前先确定来源可信等级，避免伪造事件继承可信标签。账号/IP 以带密钥 HMAC 产生稳定伪名，保留事件关联性；信任判断使用原始受控来源身份并在伪名化前完成。伪名密钥不得进入 Loki 标签或普通日志，只对获授权调查者提供受控映射/关联能力。查询侧继续要求 Grafana 认证与角色隔离、Loki 直连拒绝；这些不替代写入侧的认证、host 绑定和传输保护。

所有日志在源端过滤密钥、授权头、环境变量、个人标识及请求正文；避免将完整命令参数、登录用户名/IP 等扩散到低权限看板。规则所需的关联字段（例如事件时间、账号/IP 的稳定化伪名、会话/审计事件 ID）在源端脱敏后以受控字段保留，密钥仅限授权调查者访问；不得将其作为 Loki 索引标签。低基数索引标签仅限 host/source/unit/severity，`host` 由接收端强制取 `sender_host`；`sender_trust` 和 `client_trust` 仅保留为受控非索引字段。

权限变更/登录审计范围：包括 PVE 与 PBS Web/API 登录及失败事件，明确审计接口、保留期限和覆盖盲区；本次仓库资料未能证明所有 PVE/PBS 版本均有可依赖的 audit log 字段/事件，不把未经核实的 PVE audit log 作为必备或唯一依赖。权限变更应交叉核对经批准的 Terraform/Jenkins/Ansible 变更记录（包括实际 Jenkins build 使用的 commit）与目标 API/服务事件。若无机器可读批准窗口或审批源，先告警并由人工对照批准记录，不自动把变化判为已授权；无可靠来源的行为标为“不可可靠检测”，不能以周期文件扫描冒充实时审计。合成 Web/API 登录和角色/ACL 变更样例须验收可检索性与身份关联。

采集边界排除 RemoteCC 员工工作区、员工会话/桌面与密钥；HAPI 用户个人数据、请求正文、业务内容不进入本监控日志。宿主机只采支撑可用性/安全判断的必要系统指标，不抓进程完整参数、用户目录内容、环境变量、命令历史或个人文件。此类来源默认不纳入，若未来确需覆盖须另行定案。

安全日志规则的执行路径建议为：Loki ruler/日志规则组件将已脱敏的确定性事件规则作为告警送入 Alertmanager；若所选实现不能可靠地向 Alertmanager 发告警，则改由受控规则评估器调用 Alertmanager API，必须明确其组件、鉴权和重试/去重行为后再实施。不得假定 Grafana 查询告警自动等同于 Alertmanager 路由。

访问控制边界（设计要求，具体产品待确认）：用户访问 Grafana 必须先经认证，并按角色限制仪表板、数据源及安全日志查询权限；高敏安全日志仅授权管理员/调查者可查。Grafana 到 Loki 使用独立服务身份；普通用户不得直接访问 Loki HTTP API、存储或宿主机文件系统。Loki 本身不视为提供经验证的逐用户 RBAC；应通过经验证的认证/授权代理或等效边界限制 Grafana 以外的访问，并测试绕过 Grafana 的请求被拒绝。身份提供方、代理产品、角色映射、直连网络策略尚待选定；受控管理网络只能作为网络层防护，不能替代用户认证与授权。

## 4. 告警路由、安全与保留

- 级别：Critical（pool 非健康、设备/目标失联、关键备份连续失败等，需人工及时确认）；Warning（容量、SMART 退化、scrub 逾期、单次备份失败需核实）；Info（scrub 完成等仅记录）。级别对应的通知方式已定案（§6 D-e）；处置时限未定。
- 冷机按 §2 区分启动、运行、受控关机、正常离线与未知。主机可达性 silence/inhibition 只匹配 `alert_class=reachability` 的同实例派生症状，不作用于存储错误、备份、协调器、quorum 或新鲜度。正常离线不产生 host-down，也不能让已知错误因失去样本而自动恢复。
- 备份截止按对象清单独立于 PBS 实时 scrape：保存每个预期对象最近成功、任务结果和覆盖证明；无任何成功证据视为 missing evidence，最近成功超过 deadline 视为 overdue。deadline 从常在线侧计算，在 pve2 未开机的整周也须触发。通知去重按对象、备份周期和异常阶段分组；首次、升级、恢复分别记录，重试期间不按每分钟 tick 重复通知。
- 合成验收（未执行）：(a) 协调信号有效且无运行需求，pve2/PBS 正常离线 → 不发 host-down；(b) 整周未启动、对象成功证据缺失或已过 deadline → 发 backup missing/overdue，即使 host-down silence 生效；(c) start request 后超过经测 grace 仍无 host online → startup timeout；host 在线但 PBS VM/API 未 ready → PBS ready timeout；(d) 运行期间 host 掉线 → reachability 告警；备份任务失败 → backup failure，二者独立去重，不能被正常离线抑制；(e) HA tick 错误/协调状态未知持续超过门槛 → 单一 engine failure，在线状态置 unknown；恢复后仅发一次恢复事件。另验证具有 `alert_class=reachability` 的 silence 不匹配备份/协调器告警；QDevice 告警按 §6 D-b 的场景与级别验收（见下文集群合成项）。
- 追加合成验收（未执行）：登记 `planned_off`（迁移前由 HA 登记）进入 `stopping` 后按序正常退出 → 不报掉线；超时未停、明确拒绝 → 分别报关机超时、拒绝；协调信号中断并出现多个关联探测失败 → 单一 `unknown` 协调异常，恢复一次。各例叠加备份逾期仍须独立告警。模拟 pve0 全失 → N100 能独立报心跳丢失、按期检查备份轮次心跳且通知可达；停掉 N100 上的 dead-man 服务（N100 与 qnetd 正常）→ 监控 VM 报 dead-man 服务失联。
- **D-a 合成验收（未执行，逐行对应 §6 D-a）**：① `planned_off` 无唤醒时间、离线 30 天 → 不告警，周汇总列出离线天数；② `planned_off` 带唤醒时间 T：T+9 分钟上线并持续在线 1 小时 → 无告警（含不出现 `unknown`），T+10 分钟仍离线 → 唤醒失败；③ 从未登记即离线 → 意外离线；④ 意图为 `on` 时不经入口关机 → 意外离线；⑤ 登记 `planned_off` 后关机宽限内仍在线 → 无告警，超过宽限且从未离线 → 仅 `stop_timeout`；确认离线后未登记 `on` 又上线 → 仅 `unknown`，去重后只提醒一次；⑥ 登记 `on` 后 10 分钟内离线 → 无告警，超时 → `startup_timeout`；⑦ 意图源不可读 → `unknown`，不抑制任何告警；⑧ `planned_off` 期间 PBS 等 guest 的可达性告警被抑制，同时制造备份逾期 → 备份告警照发。
- **D-d 合成验收（未执行）**：清单内某对象从未成功 → missing evidence；某对象最近成功超过 5 天 → overdue；一轮失败后上次成功时间不被覆盖，同时产生单次失败 Warning；从清单移除的对象清理后不再告警；Pushgateway 重启后数据仍在；模拟 pve0 宕机期间一轮推送失败，PBS 在线后经快照对账补录 → 对应对象不报 overdue；pve0 上运行中但不在清单内的 guest → Warning。
- **D-c 备份后 scrub 合成验收（未执行）**：某池上次 scrub 满 28 天 → 本轮备份完成后发起 scrub，scrub 完成前不关机，完成时间写入 Pushgateway；未满 28 天 → 不发起，正常关机；备份轮次心跳在全部对象备份成功后、scrub 开始前即发出，不因 scrub 推迟（HA tick 存活心跳照常）；scrub 阶段引擎不判超时；模拟 scrub 超过 24 小时 → 只报一次 Warning、不重复、不中断，完成后正常关机；pve2/PBS 上已无 zfsutils scrub cron；最近完成时间超过 40 天 → Warning。
- 集群分别合成并核对票源而非只看票数（级别按 §6 D-b）：① pve1 按 `expected_online=false` 离线、pve0 与见证在线（2/3）→ 不报可达性，显示计划性单节点运行；上次月度检查超过 40 天 → Warning；② 两节点在线（含 pve1 月度检查期间）、见证失联（2/3）→ QDevice Warning；③ pve1 关机且见证失联（1/3）→ quorum 丧失 Critical，抑制同时触发的 QDevice Critical。③ 另分两种情况：③a 只停 qnetd 容器（N100 正常）→ 监控 VM 发出 QDevice 或 quorum 告警，经 N100 网关送达；③b N100 整机故障 → N100 作为网关断开外网，监控 VM 的 Critical 无法送出，属已接受盲区，只验证恢复后补发。均未执行。
- scrub 与 SMART long test 先核实各节点在线窗口和实耗。确认常在线的节点分别错峰；pve2 与 PBS 客机内池按 §6 D-c 在备份后执行 scrub。未完成任务跨窗口记录 interrupted/unknown、续跑与最终完成；不将中断当成功。仅在成功证据过期时 stale/overdue。截止值已定案（scrub 40 天、HDD 长测半年，按完成时间）；窗口长度、池清单与耗时仍待实测，不宣称任务必然无法完成。逾期规则一律对 Pushgateway 中的完成时间戳评估、不按主机在线状态门控（避免主机一离线告警就恢复）；pve2 与 PBS 的 scrub 和长测完成时间由协调器在开机期间写入 Pushgateway，离线时仍可读取。pve1 不设单独的 scrub/自测逾期告警，由月度就绪检查报告上次 scrub 与自测时间，超过 40 天的在检查报告中标出，是否补跑随该次检查人工决定。关机前等待 scrub 完成已由 §6 D-c 定案（不设上限）；其余关机前行为仍由另行授权策略决定。
- 保留指标及告警：SMART Pending/Offline Uncorrectable/Reallocated 变化、CRC 增量、NVMe 上述细项；ZFS 错误计数增量与稳定设备身份；阶段 2 合成验收 `scrub stale` 和错误计数增长，标签必须含稳定 device ID，不能仅靠 `sdX`。同时测试采集缺失与 deadline 缺失两类告警。
- **阶段 2 SAS 合成验收（未执行）**：以 PBS 客机直通盘为例，分别注入 grown defect list 增长和 read、write、verify 各类不可纠正错误增长。核对累计值、增量及触发规则，告警含客机、WWN/serial、错误类型和增量；缺陷增长至少 Warning，不可纠正错误持续增长 Critical。叠加宿主离线、预期离线及主机可达性静默，已采集的增长告警仍须可达；缺字段或无样本另报覆盖缺口，不冒充实测增长或恢复。
- Alertmanager 按 `alertname, cluster, instance, pool/device` 分组并去重；主机失联只抑制同实例下游 exporter/service 的重复可达性告警，短暂抖动设置 `for`。渠道、接收人与夜间静默已按 §6 D-e 定案；未配置真实通知前只在演练环境验证，不声称“已通知”。
- 告警正文最少包含来源、对象/稳定标识、首次发生时间、当前值/阈值、证据查询链接、建议只读核验步骤；不得嵌入 secret、完整日志行或未经脱敏的任意请求内容。
- 权限：exporter/PVE/PBS API 凭据分服务独立、只读、最小 ACL；禁止复用 root/API 管理 token。采集端只允许到指定服务端点出站，Prometheus/Grafana/Loki UI 不对公网开放。Grafana 强制认证并实施角色授权；Loki API 仅允许监控栈内部/经授权代理访问，拒绝普通用户直连；代理/身份提供方/角色映射待选型和验证，网络隔离不替代用户级授权。凭证进 Vault，不进配置库明文、标签或日志。具体端口、ACL 与网络 ACL 属后续变更，未经审批不实施。
- 保留：Prometheus 指标本地 TSDB 30 天、Loki 结构化日志 14 天为建议值，均待 Will 批准并验证容量/删除策略。Alertmanager 负责当前告警状态、silence、分组/去重和通知，不是持久化历史归档；本设计没有指定告警事件归档 sink，故告警历史目前标为**未提供持久化/查询保留**，不能承诺可检索历史。通知渠道可能自行保留其消息，但位置/周期未核实且不视为本系统告警历史。容量估算先以每主机日志 MB/日、平均样本数/秒、series 数及实际压缩率测量，保留 20–30% 空间水位；达到 75% 提醒、85% 严重为待试运行阈值，不是已批准告警。
- 监控自身：Prometheus 监控 scrape/规则评估/磁盘，Alertmanager 监控通知失败，独立探测器检查监控 VM、Grafana/告警入口；用 synthetic heartbeat 验证整条通知链。监控 VM 故障时通知依赖独立故障域；若没有外部路径，须明示此盲区，不能自称具备全链路 dead-man。

## 5. 典型安全/备份用例（规则建议，需用合成事件验收）

| 用例 | 检测信号与示例条件 | 人工验证（不自动处置） |
|---|---|---|
| 异常登录 | SSH/PAM 认证日志中短窗口内多次失败后成功，或成功登录来自不在批准维护/管理源清单内的地址（`client_trust=unlisted`）；阈值及来源清单待定。用例：同一账号 10 分钟内连续失败后成功，产生 Warning。 | 对照原始 auth/journal 时间、来源 IP、账号及 SSH key 指纹（脱敏），核对操作者/维护记录；检查该会话后续 sudo 事件。网络位置异常只是待查信号，不直接认定入侵。 |
| 权限变更 | sudoers/SSH authorized_keys/PVE ACL/角色变化信号；与经批准的 Terraform/Jenkins/Ansible 变更记录、实际 build/commit 和目标 API/服务事件交叉核对。未证实支持的 PVE audit log 不作为必备或唯一证据。若没有机器可读的批准窗口/审批源，先产生待核查告警，再由人工对照审批记录；没有可靠来源的行为明确标为“不可可靠检测”，不以文件轮询冒充实时审计。 | 对照批准记录、IaC diff/commit、Jenkins 实际 build 所用 commit 与目标事件；无机器可读窗口时保留告警并人工判定，不自动认定为已授权。 |
| 备份异常 | PVE/PBS task 失败/超时、最近成功时间超过对象预期 deadline、任务量或数据量偏离基线；单次失败发 Warning，连续失败或关键对象缺少恢复点升级。 | 读取 PVE/PBS 作业与任务记录，确认对象覆盖、保留/空间状态及失败原因；对照常在线侧独立保存的每对象证据。抽样检查恢复点可读并安排受控恢复演练。存在 snapshot 不等于备份成功或可恢复。正常离线状态不免除缺失/逾期告警。 |

所有例子应使用测试日志/合成事件触发并验证通知内容、分组、抑制和恢复条件。规则误报/漏报的阈值需从真实基线校准；不读取用户个人日志完成本设计。

## 6. 分期路线与验收

| 阶段 | 建议范围 | 可核验验收（全部在获准实施后执行） |
|---|---|---|
| 0 设计定案 | 确认部署故障域、采集对象/权限、池与 scrub 清单、通知渠道、保留/容量与维护流程 | 已定案：D-a～e、v9 审查后的补充决定及备份后 scrub 调度（见下表）。仍待定：指标/日志保留期、处置时限、exporter 选型、dead-man 工具选型。Will 对仍待定项逐项决策；取得只读 ACL/数据源设计；审阅端口/网络与备份计划。 |
| 1 本地存储基线 | smartd、ZED、journald、每池错峰 scrub、稳定设备映射 | 按 §3.1 与附录 A 分别验收各宿主和 PBS 客机：逐盘只读 `smartctl -x` 可见性、盲区与替代/补偿，池与排除清单正确；重启服务自启，日志可检索，Ansible 幂等且不创建/导入/销毁池、不自动执行破坏性测试。常在线池核验已启用 timer 与下次时间（月度错峰候选）；按需主机和客机分别核验启动就绪、按 §6 D-c 的备份后 scrub（含“完成前不关机”与 cron 已停用）、过期识别，不强求日历 timer。未纳管的池或设备记为盲区并阻断本阶段验收；耗时等测量缺项不阻断阈值启用（§3.1），但须在本阶段补测。 |
| 2 指标与基本告警 | Prometheus、Alertmanager、Grafana；node/PVE/ZFS/SMART/PBS 指标及用户入口探测 | exporter/API 只读；Dashboard 目标完整；按 §4 和附录 A 逐项合成验收 pool、exporter、服务失联、scrub stale、SAS 等错误增长与稳定身份；Alertmanager 分组、抑制、去重、恢复及限时 silence 到期恢复；异域通知链 synthetic heartbeat 到达指定接收方。覆盖正常离线、整周未启动且备份逾期、启动超时、host 就绪但 PBS 未就绪、运行期掉线、备份结果与缺失、HA tick/unknown、关机路径、三类票源及 pve0 全失；验证主机离线抑制边界，无生产误报。 |
| 3 集中日志与安全规则 | Alloy + Loki 小范围采集；异常登录/权限变更/备份异常规则 | 测试日志中 secret/个人字段被过滤且脱敏关联字段可跨事件追踪；Grafana 认证/角色授权、Loki 直连拒绝和代理边界绕过测试通过（具体认证/代理产品先由设计定案）；auth/authpriv、identifier、经核实 unit 与其他相关 journald 路径的并集覆盖 sshd/sudo/su/PAM/PVE/PBS 合成事件，不强制限定单一 facility；session scope/PID 等标签归一并通过低基数断言；源端脱敏前按批准清单计算有限来源可信等级，区分日志发送者身份和登录客户端地址；PVE/PBS Web/API 登录事件覆盖及盲区已记录；来源身份绑定 host、传输保护、最小入站范围分别验收；员工/RemoteCC 不可信网段访问日志接收端与 exporter 被拒；每个规则合成事件触发、正常基线不触发；保留过期删除验证；采集断连与 Loki 满盘均发出独立告警。 |
| 4 可选增强 | CVE/漏洞情报、异常出站、CrowdSec、Tetragon；本地模型仅生成事件摘要候选 | 单独评估权限、噪声、资源与维护负担；逐项人工批准后测试。模型输出可追溯原始证据且标为辅助摘要；规则与告警不依赖模型。此阶段不自动封禁/修复。 |

### 阶段 0 决策（已定案，Will 于 2026-12-17/18 在会话中确认；详见 `t_8c731c55` 评论 #142–#148，v9 审查后的补充决定见 #153，scrub 调度见 #155、#156）

以下为设计决定，不代表已实施或已验收。各项实施仍须按阶段拆卡、出变更说明并单独授权。

| 项目 | 决定 | 验收与遗留 |
|---|---|---|
| D-a pve2 开关机（原 P2-a） | 以开关机“意图”判断，不以可达性判断。规则：离线 + `planned_off` 且无唤醒时间 → 不告警，无限期有效，仅在周汇总中列出离线天数；离线且已过“唤醒时间 + 开机宽限” → 唤醒失败；离线 + 意图为 `on` 或从未登记 → 意外离线；在线 + `planned_off` → `unknown`（仅指已确认离线后又上线；关机宽限到期仍从未离线者为 `stop_timeout`，两者互斥），去重后提醒一次。不经入口的关机按意外处理。开机宽限暂定 10 分钟，演练实测后调整；另设关机宽限（`stopping`，暂定 10 分钟），宽限内的在线 + `planned_off` 不算 `unknown`。本表取代 §2 原 `expected_offline` 判定，映射、过渡态与登记方见 §2“D-a 定案与上文状态模型的映射”。pve2 计划离线期间，抑制其上 guest（含 PBS）的可达性告警，**不抑制**备份截止。 | 按 §4“D-a 合成验收”①–⑧验收。员工工作区位于 pve2，计划关机即不可用，属业务安排，不在监控范围内。 |
| D-b 故障域与 dead-man（原 P2-b） | 异故障域接收方放在 **N100**：监控 VM 与备份协调器定期向 N100 报到。备份心跳**只在本轮清单内全部对象成功时发送**，期限 5 天；协调迁到 pve2 之前由 HA 协调器发送。N100 同时主动探测 pve0、监控 VM 和 HA；监控 VM 反过来探测 N100 的 qnetd **和 dead-man 服务端点**。QDevice 级别：pve1 关机时离线为 Critical，pve1 开机时为 Warning；quorum 丧失为 Critical，并抑制同时触发的 QDevice 告警。dead-man 通道的 Bark 统一使用静默级别（`level=passive`），Gmail 照常。pve1 在 host_vars 中声明 `expected_online=false`，**每月开机一次**，运行就绪检查、更新系统后关机；就绪检查结束时把检查时间写入 Pushgateway，上次检查超过 40 天报 Warning，检查期间在线不算异常；周汇总列出其关机天数和上次检查日期。 | **已接受的盲区**：全家断电或断网；N100 故障（N100 是网关，此时监控 VM 的告警也发不出）；pve0 故障期间没有逐对象截止检查（只剩轮次心跳）；Bark、Gmail 服务方故障；pve0 整机故障时 dead-man 通知全为静默级别，没有声音提醒。N100 上的服务须容器化并纳入 Ansible，因为 iStoreOS 手工安装的内容会在重启或升级后丢失。工具选型（如 Healthchecks、Uptime Kuma）及其是否支持 passive 级别均待验证。 |
| D-c 调度（原 P2-c） | scrub 按“上次完成时间”判断逾期（**40 天**；Debian cron 在每月第二个周日运行，相邻间隔为 28 或 35 天，35 天阈值每年约误报 4 次），不为 scrub 专门开机；pve0 沿用 Debian cron。**pve2 与 PBS 的 scrub 改为备份流程的最后一步**：备份完成后，若池上次 scrub 完成已满 **28 天**，协调器（迁移前为 HA 引擎）发起 scrub 并**等其完成后再关机，不设时间上限**（数据增长后耗时会变长；PBS `tank` 现实测 1h22m）；与 `keep_on` 无关；scrub 持续运行超过 24 小时只报**一次** Warning 提醒（不中断、不关机）。pve2/PBS 的 Debian scrub cron 停用（否则每月第二个周日 00:24 必与周六备份重叠），停用列为实施项，随回写卡经 Ansible 实施并另行授权。HDD SMART 长测**每半年一次**，在 pve2 长开机窗口内进行；逾期也按完成时间判断。pve0 SSD 每周短测、每月长测为建议值。pve1 每次开机时由就绪检查做一次短测，并报告上次 scrub 与自测时间；pve1 不设单独的逾期告警。逾期规则对 Pushgateway 时间戳评估，不按在线门控。 | 引擎改动（备份后 scrub 步骤、关机前等待 scrub）属 HA 生产组件变更，随第三批或单独小卡实施。**实施时须写明**：“备份完成”对应引擎哪个阶段（现有流程为备份 → `pbs_draining`（prune、GC、每月 verify）→ idle → 判断 keep_on → guest_shutdown）；scrub 作为不设 deadline 的独立阶段插在哪里；备份失败时是否仍发起 scrub；scrub 由谁、以何权限发起。**已知后果（已接受）**：按现有引擎逻辑，上一轮未结束时会跳过下一次定时备份并通知，因此 scrub 若持续约 4 天（周六晚至周三 23:45）会跳过一次备份，随后触发 D-d 的 5 天 overdue；24 小时 Warning 会先行提醒。PBS 客机 smartd 已修复（§1.3），告警送达依赖 D-e。首次长测基线结果待查。 |
| D-d 规范、状态与证据（原 P2-d） | 期望备份清单写入 IaC，逐对象标明“备份”或“排除 + 原因”。协调器每轮结束后（迁到 pve2 之前由 HA 协调器负责），将每个对象的最近成功时间、本轮结果（成功/失败）、任务标识、校验结果和大小推送到监控 VM 上的 **Pushgateway**（启用持久化），使 pve2 离线时记录仍然保留；PBS 在线时，监控直接读快照列表交叉核对，并补录 pve0 宕机期间推送失败的记录。判定方式：Pushgateway 中的序列不会自动 stale，因此“已过期”用时间戳值判断（`time() - last_success_ts > 5d`）；“缺数据”由 IaC 期望清单渲染出的规则或静态序列与推送数据比对（`absent` 或 join），从未成功过的对象同样告警。推送语义：按对象分组，用 POST（只替换同名指标，不像 PUT 那样替换整个分组），或每次推送都带上 `last_success_ts`；最近成功时间只在成功时更新，一轮失败不得覆盖上次成功时间；从清单移除的对象，由协调器删除其分组。告警：单个对象超过 **5 天**无成功备份（备份频率仍为每周三、周六两次，最长间隔 4 天 + 1 天宽限）；单次失败 Warning；pve0 上有运行中的 guest 不在清单内 → Warning。本文取代 v0.1，附录 A 保留。 | Pushgateway 持久化与重启恢复按 §4“D-d 合成验收”验收。手工漂移回写项：备份作业 VMID 列表、CT111 `mp0` 标记、PBS smartd drop-in、pve0 集群/pve2/PBS 三处的通知配置（凭据走 vault）。一次性 `smart-long-baseline` 单元读取结果后删除，不回写。 |
| D-e 通知（原 P2-e） | 监控类告警统一经 Alertmanager 发出，按“告警名 + 对象 + 周期 + 阶段”分组去重；恢复时再发一条。主机掉线时抑制其下游告警，但不抑制备份类告警。**Critical** → Bark + Gmail，每 4 小时重复一次，直到恢复；**Warning 和恢复** → 仅 Gmail（或每日汇总）。**夜间（暂定 23:00–07:00）不推 Bark**，Gmail 照常。Alertmanager 上线后，PVE、PBS、smartd 等原生通知源改为只发 Gmail；夜间静音也在那时统一实施，在此之前原生通知夜间照常推送。dead-man 按 D-b 独立直接推送。**07:00 静默结束时，尚未恢复的 Critical 立即补推一次 Bark**，不等 4 小时一次的重复。**已接受风险**：夜间发生的 QDevice 失联等 Critical（例如 pve1 关机时将导致失去 quorum）在 07:00 前只有 Gmail。 | 合成重复事件、主路径故障和夜间时段分别验收；07:00 补推为上线验收项，须实测 Alertmanager 静默结束后的实际行为。pve2 与 PBS 的过渡通知已配置并经 Will 确认送达（§1.3）。 |

### 设计取舍

- 先 Prometheus/规则告警而不是一次性上全套 SIEM：降低运维成本，安全行为覆盖起步较窄，日志阶段再补审计。
- 单 VM 起步而非 HA：维护简单但监控点本身可能随 pve0 一起失效，外部 dead-man 是必须明确的盲区补偿。
- Alloy/Loki 小范围日志而非全量日志：成本/隐私面较小，但搜索上下文与长期审计能力有限。
- 指标与日志分开保留：指标适合趋势，日志易含敏感内容且增长快；14/30 天仅为建议，必须根据容量和调查需要决定。
- 确定性告警优先于 AI：可测试、可解释、无需本地模型可用；AI 摘要可能遗漏/误读，只能可选辅助。

## 7. 对原第九章未决项的逐项回应

| 原未决项 | 本稿建议 | 状态/决策责任 |
|---|---|---|
| Prometheus/Alertmanager/Grafana 部署位置与 HA | 独立监控 VM 暂选 pve0；单实例、明确 pve0 同故障域风险；由外部探测补 dead-man | 单实例与 pve0 同故障域风险已接受；dead-man 按 §6 D-b 放在 N100。资源、VMID 和 IP 待实施卡确认 |
| exporter 选择/维护状态 | node_exporter；PVE exporter 与 SMART/ZFS exporter 按 API 只读、支持度、更新来源和真实映射做 PoC | 待实施前技术核验，不预先指定不明维护状态项目 |
| 外部通知通道 | Alertmanager 路由；Critical → Bark + Gmail，Warning 和恢复 → Gmail，夜间不推 Bark | 已定案（§6 D-e）；送达待验收 |
| 各节点池清单、scrub 错峰与排除 | 从每节点当前池和 inventory 核实；按 IO 负载错峰，区分 pve0/pve1、standalone pve2 及 PBS 客机内池 | 现场值与时间待确认，不照搬旧文档的 `tank` 假设 |
| SMART short/long 周期 | pve0 SSD 每周短测、每月长测（建议）；PBS HDD 长测每半年一次，在 pve2 长开机窗口内进行 | HDD 周期已定案（§6 D-c）；pve0 周期与监控角色是否下发自测待实施时确认 |
| 指标/日志/告警历史保留 | metrics 30 天、logs 14 天为建议值；Alertmanager 不提供本稿所需的持久化告警历史归档，archive sink/周期尚未提供 | 待数据样本、归档目的地设计和 Will 批准 |

## 8. 现状、建议与待确认事项清单

**仓库声明**：PLANNING.md Observability 待开始；原 v0.1 为延期草案且第一阶段只写本地 journald；README 声明 PVE 集群/独立 pve2/PBS 部署关系。

**设计建议**：独立 VM、Prometheus/Alertmanager/Grafana、有限 exporter、blackbox 探测、分期 Alloy/Loki、固定规则、synthetic heartbeat、上述初始资源及保留估算。

**待确认/未验证**：现有服务部署状态、OpenWrt/OCI/Jenkins 日志可访问性、PVE/PBS exporter 及 ACL、网络隔离与端口、实际采样/日志量、恢复演练要求、dead-man 工具选型、Pushgateway 持久化验证、Alertmanager 夜间静默结束后的补推行为。已定案：通知渠道、单点故障接受度和盲区（§6）；节点与池的现场情况见 §1.3。未经验证不写入“现状已运行”。

**流程与检索限制**：仓库 `AGENTS.md` 规定 BMad skills 负责规划、任务分解、检查点、验证策略及完成条件；BMAD/Multica 还要求按工作类型先读相应 contract/team/reviewer-routing 文档。前轮记录当前 profile 未提供可用的 BMAD runtime skill/工具链；原生 BMAD 计划、票据与评审路由未执行，未获豁免。本卡不另建任务、不改仓库、不部署。指定 Reddit thread 的初始提取返回 403；仅通过已有缓存核实指定评论摘录，完整讨论与其他评论未核实。前轮 MCP 的 branches 与 AGENTS.md 查询实际走 Gitea `/api/v1/` 并返回 404，不证明仓库不存在。固定提交与原文经公开 GitHub raw/API 只读回退核对；主会话于 2026-12-14 经公开 GitHub REST `/git/ref/heads/main` 确认当时指向上述 SHA。v9 新增 §1.3，来自 homelab-admin 2026-12-17/18 的只读现场核查；v10、v11 与 v11.1 仅按各轮审查意见与 Will 的决定离线编辑，未另行核查现场。

## 9. 参考与来源

- [仓库 README](https://github.com/blue126/IaC/blob/0ce557369dba02d26aa24c82e97ec3d2b7df4d3a/README.md)
- [仓库 AGENTS.md](https://github.com/blue126/IaC/blob/0ce557369dba02d26aa24c82e97ec3d2b7df4d3a/AGENTS.md)
- [项目规划：PLANNING.md](https://github.com/blue126/IaC/blob/0ce557369dba02d26aa24c82e97ec3d2b7df4d3a/docs/planning/PLANNING.md)
- [原 Proxmox 存储监控规范（v0.1）](https://github.com/blue126/IaC/blob/0ce557369dba02d26aa24c82e97ec3d2b7df4d3a/docs/architecture/proxmox-storage-monitoring-spec.md)
- [备份架构整合规范](https://github.com/blue126/IaC/blob/0ce557369dba02d26aa24c82e97ec3d2b7df4d3a/docs/architecture/backup-architecture-consolidation-spec.md)
- [pve1 停机指南 L5–9](https://github.com/blue126/IaC/blob/0ce557369dba02d26aa24c82e97ec3d2b7df4d3a/docs/guides/proxmox-pve1-shutdown.md#L5-L9)；[迁移后架构 L753](https://github.com/blue126/IaC/blob/0ce557369dba02d26aa24c82e97ec3d2b7df4d3a/docs/architecture/homelab-iac-architecture.md#L753)
- [Grafana Loki 文档](https://grafana.com/docs/loki/latest/)
- [Grafana Alloy 文档](https://grafana.com/docs/alloy/latest/)
- [Prometheus 文档](https://prometheus.io/docs/introduction/overview/)
- [Alertmanager 文档](https://prometheus.io/docs/alerting/latest/alertmanager/)
- [Blackbox exporter](https://github.com/prometheus/blackbox_exporter)
- [指定 Reddit 讨论](https://www.reddit.com/r/homelab/comments/1yjsicl/how_do_you_monitor_your_homelab_for_potential/)：thread 初次网页提取返回 403；仅核实了[指定评论摘录](https://www.reddit.com/r/homelab/comments/1yjsicl/comment/19u23pl36jjsy/)，其作者分享集中日志、确定性规则优先和本地模型可选摘要的个人做法。该评论只作社区经验/设计参考，不代表本环境已部署；完整讨论及其他评论未核实。

---

## 附录 A. 保留的本地存储规范（承接 v0.1）

### A.1 角色、inventory 与边界

存储监控独立实施，不阻塞 Fileserver、Time Machine 和 Veeam 迁移。通用 Ansible role 管理 `proxmox_cluster` 全部节点的 `smartmontools`/`smartd`、ZED、journald 事件与适用的 `zfs-scrub-*@.timer`；节点差异用 inventory 表达。standalone pve2 和 PBS 客机分别声明目标及变量，不假设继承集群组。按本机已导入池自动发现时必须设排除列表（如临时导入池），或在主机变量中显式声明目标；不得全局硬编码 `tank`。

预期 IaC 路径（非已创建）：`ansible/roles/pve-storage-monitoring/`、`ansible/playbooks/deploy-pve-storage-monitoring.yml`、`ansible/inventory/group_vars/proxmox_cluster.yml` 与节点特例 `host_vars/`；集中阶段另管理 Prometheus scrape、告警规则及 Grafana dashboard。role 仅管理服务、配置与调度，遵守 §3.1 的池和自测边界；配置不变重跑时 play recap 不应有非必要变更。

阶段 1 只写本地 journald，按服务、节点、池或设备定位；不配虚假地址、未部署 webhook，不把人工查日志当外部告警。保留标准服务、日志、命令接口，不引入自定义状态文件。smartd 看固件，ZED 监听池降级、设备故障、校验错误及 scrub/resilver 事件；二者均不能代替逐池 scrub 对长期未读数据的校验与有冗余时的修复。

### A.2 发现与核验命令（未来获准后使用，未执行）

分别在宿主与客机核对本地可见设备和池；配合 §3.1 的只读逐盘检查。

```bash
zpool list -H -o name
lsblk --json -o NAME,TYPE,MODEL,SERIAL,TRAN
smartctl --scan-open
```

先确认目标 PVE/PBS/Debian 包实际提供的 unit 和别名，再按下例核验启用、活动状态与事件。timer 项只用于常在线 timer 模式；按需模式按 §6 核验事件调度记录。

```bash
systemctl is-enabled smartmontools
systemctl is-active smartmontools
systemctl is-enabled zfs-zed
systemctl is-active zfs-zed
systemctl list-timers 'zfs-scrub-*'
zpool status
journalctl -u smartmontools -u zfs-zed --since today
```

### A.3 集中指标与告警验收细项（与 §3.1、§4 合并适用）

- 磁盘：各协议指标、持续超温及最近一次 short/long self-test 状态和时间。池：usable、allocated、capacity、fragmentation；最近 scrub 完成时间、结果、持续时间；scrub/resilver 运行状态、进度及预计完成时间；ARC 命中率、大小与受限情况；dataset quota/refquota 使用率。
- 主机：节点在线、文件系统与 inode 使用率、I/O latency、吞吐、队列深度、内存、swap、OOM；exporter 与 Prometheus 自身存活。应在线的节点或 exporter 停止上报超过窗口即触发 dead-man，不以无错误上报推断健康。
- pool 非 ONLINE（含 DEGRADED/FAULTED）在下一次有效采集后触发 Critical，列节点、池名与状态；设备离线或不可纠正错误持续增长亦须立即通知。SMART 恶化、持续超温、容量超阈、scrub 失败或逾期无成功记录（`scrub stale`）至少 Warning；scrub/resilver 完成和短暂温度峰值为 Info，仅记录。告警附 §4 要求的对象、稳定标识、首次时间、当前值及建议只读检查命令。
