---
title: 'ESP32-S3-Touch-LCD-4 Homelab 单屏总览看板（MVP）'
type: 'feature'
ticket: ''
created: '2026-11-29'
status: 'built'
baseline_revision: 'c07fd9e9a2e97a8a5f54ea590ba7572c4d69ba66'
route: 'full'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** 浏览器 `Homepage` 适合主动打开查详情，但桌面缺少一块“余光瞥一眼”即可掌握三台 PVE 水位、RemoteCC 在线状态与 OCI 跨云连通性的低噪物理副屏。

**Approach:** 基于 Waveshare `ESP32-S3-Touch-LCD-4`（480×480）实现 `ESPHome + LVGL` 单屏总览（上三 PVE 卡片 + 下二 RemoteCC / OCI 卡片）；由现有 `n8n`（`192.168.1.106`）通过只读 PVE API 与 Tailscale HTTP 探针输出精简 JSON，ESP32 每 15 秒携带共享令牌只读拉取并按阈值自动变色告警。

## Boundaries & Constraints

**Always:**
- 所有敏感信息（Wi-Fi、OTA/API 密钥、`X-NOC-Token`、PVE `PVEAuditor` Token）仅通过 Git 忽略的 `esphome/secrets.yaml` 或 `n8n` 内部凭据注入，版本库只保留占位示例。
- RemoteCC 指标仅从 `pve2` 的只读 QEMU 列表中统计 `oci-hub-*` 运行数/总数及 `vmid == 500`（`employee-access`）运行状态，不访问 BWS/D1，不输出任何员工标识或隐私字段。
- `n8n` 工作流仅使用原生节点（Webhook、If、HTTP Request、纯数据计算 Code），不依赖 `NODE_FUNCTION_ALLOW_BUILTIN`，也不改动现有 `ansible/roles/n8n` 部署配置。
- 板级硬件层拆分为 `v4`（`CH32V003` `0x24`，默认）与 `v3`（`TCA9554` `0x20`）两个 `packages` 文件，支持一行切换硬件批次。

**Never:**
- 不修改现有 Terraform、Ansible 角色/Playbook、Vault 或线上运行服务；不在未获用户额外授权前刷写设备、提交或推送分支。
- 本次 MVP 仅交付单屏总览，不包含多页滑动、触控远控写操作或 Immich 待机相框。
- 不在 macOS 宿主机全局安装新软件包；固件编译统一说明使用本机现有 Docker 运行 `ghcr.io/esphome/esphome`。

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| 全绿正常态 | `pve0/1/2` 均返回 200 且 CPU/RAM < 85%，`vmid=500` 为 `running`，OCI 探针响应 | 输出完整 JSON；顶栏显示绿灯 `ALL OK`，CPU 圆环天蓝、内存条靛蓝 | 无 |
| 单节点离线/超时 | 任一 PVE 节点请求超时或非 200（如 `pve2` 维护） | 其余节点正常输出；故障节点 `ok: false, cpu: 0, ram: 0`，该卡与顶栏变红 `ALERT` | `continueRegularOutput` 捕获错误不中断整条流水线 |
| 宿主机高负载 | 任一在线节点 `cpu >= 85` 或 `ram >= 85` | 对应节点圆环或内存条变红，顶栏切换红色 `ALERT` | 无 |
| 零员工或 VM500 异常 | `pve2` 无 `oci-hub-*` VM，或 `vmid=500` 缺失/非 `running` | 零员工输出 `ws_on: 0, ws_total: 0`；`vm500: "down"` 时 RemoteCC 卡显示 `DOWN` 并触发顶栏 `ALERT` | 缺失字段默认降级为 `down` |
| OCI 隧道断连/超时 | `http://100.114.121.121:80` 连接失败或超时 | `oci: { ok: false, rtt_ms: -1 }`；OCI 卡显示 `TIMEOUT` / `LOST` 红态，顶栏切 `ALERT` | 探针 `timeout: 2500ms` 并忽略 HTTP 状态码（仅判定网络可达） |
| 未授权请求 | 请求头缺失或错传 `X-NOC-Token` | Webhook 立即返回 `401 {"error":"unauthorized"}`，不触发后端 PVE/OCI 请求 | 常量时间或精确相等比对非空令牌 |
| ESP32 拉取失败/脏数据 | `n8n` 不可达、非 200 或 JSON 解析失败 | 保留上一帧数值，顶栏状态切为琥珀色 `STALE` 提示数据陈旧，设备不重启 | `http_request` 超时 4s + `json::parse_json` 返回值守卫 |

</frozen-after-approval>

## Code Map

本计划所属独立工作树根目录为 `/Users/weierfu/Projects/IaC/.worktrees/esp32-lcd4-dashboard`（分支 `feat/esp32-lcd4-dashboard`）；所有文件读写与校验命令均在此工作树根目录下进行，不改动主检出 `/Users/weierfu/Projects/IaC`。

只读复用的仓库事实（不修改下列文件）：
- `terraform/proxmox/pve-cluster.tf` -- 三台宿主机地址：`pve0` (`192.168.1.50:8006`)、`pve1` (`192.168.1.51:8006`)、独立节点 `pve2` (`192.168.1.52:8006`)
- `terraform/remotecc/employee-access.tf`、`terraform/remotecc/oci-hub-workspace.tf` -- `pve2` 上 `vm_id = 500` 为 `employee-access`，员工桌面统一命名为 `oci-hub-<id>`
- `ansible/roles/homepage/templates/services.yaml.j2`、`ansible/playbooks/deploy-n8n.yml`、`ansible/roles/n8n/templates/docker-compose.override.yml.j2` -- `n8n` 位于 `192.168.1.106:5678`（`network_mode: host`，已装 `tailscale` 角色，直通 OCI Tailscale `100.114.121.121`；未开启 `NODE_FUNCTION_ALLOW_BUILTIN`）
- `scripts/ci/classify-pr.sh`、`scripts/ci/validate-documentation.sh` -- 新增 `*/README.md` 会触发离线文档校验，`*.py` 会触发 CI Python 回归套件

本次新增与修改路径：
- `.gitignore` -- 追加 ESPHome 本地凭据与编译产物忽略项
- `esphome/boards/waveshare-lcd4-v4.yaml`、`esphome/boards/waveshare-lcd4-v3.yaml` -- 板级驱动拆包（`mipi_rgb` `WAVESHARE-4-480x480` + `gt911` + I2C 扩展芯片）
- `esphome/secrets.yaml.example`、`esphome/homelab-noc-lcd4.yaml` -- 主固件配置、LVGL 480×480 界面与 JSON 轮询解析逻辑
- `esphome/n8n/homelab-noc-esp32-workflow.json` -- 可直接导入 `n8n` v2.39.5 的只读聚合工作流
- `esphome/README.md` -- 中文编译、首刷、OTA 与 `n8n` 接入指南
- `tests/esphome-dashboard/test-noc-dashboard.py` -- 覆盖 I/O 矩阵与配置一致性的离线自动化测试

## Tasks & Acceptance

**Execution:**
- [x] `.gitignore` -- 追加 `esphome/secrets.yaml`、`esphome/.esphome/` 与 `esphome/*.bin` -- 防止本地 Wi-Fi/API 密钥和固件构建缓存误提交
- [x] `esphome/boards/waveshare-lcd4-v4.yaml`、`esphome/boards/waveshare-lcd4-v3.yaml` -- 声明 ESP32-S3 16MB Flash + Octal 80MHz PSRAM、`mipi_rgb` (`WAVESHARE-4-480x480`)、`gt911` 触摸及 V4 (`waveshare_io_ch32v003` `0x24`) / V3 (`pca9554` `0x20`) 复位引脚 -- 隔离硬件批次差异，实现一行切换
- [x] `esphome/secrets.yaml.example`、`esphome/homelab-noc-lcd4.yaml` -- 实现 480×480 单屏 LVGL 布局（顶栏 + `pve0/1/2` 圆环与内存条三卡 + RemoteCC 与 OCI 双卡）及 15 秒 `http_request` JSON 更新与告警/陈旧变色 -- 完成桌面端核心展示与断连保护
- [x] `esphome/n8n/homelab-noc-esp32-workflow.json` -- 构建 `GET /webhook/esp32-noc` 工作流：校验 `X-NOC-Token`，通过原生 `httpRequest` 拉取三节点 `/status`、`pve2` `/qemu` 与 OCI Tailscale HTTP 探针 RTT，在纯 JS Code 节点汇总为精简 JSON -- 零凭据下沉、兼容 `n8n` 2.39.5 默认沙箱
- [x] `tests/esphome-dashboard/test-noc-dashboard.py` -- 用 Python + `node` 执行工作流内嵌聚合脚本覆盖 I/O 矩阵全部异常分支，并校验 YAML `!secret` 映射、LVGL 控件 ID 引用及无明文密钥 -- 离线可重复证明后端聚合与固件配置契约一致
- [x] `esphome/README.md` -- 编写中文落地步骤（PVE 只读 Token 最小权限创建、`n8n` 导入、出厂固件备份、Docker 编译 + `web.esphome.io` 首刷及无线 OTA、V4/V3 切换） -- 支撑按文档一步跑通实机

**Acceptance Criteria:**
- Given 任意配置的测试输入，when 运行离线验证套件，then `esphome/` 与 `esphome/n8n/` 中不存在明文密码/Token，且 `homelab-noc-lcd4.yaml` 引用的全部 `!secret` 键均在 `secrets.yaml.example` 中有定义。
- Given `homelab-noc-lcd4.yaml` 中的 C++ 刷新逻辑，when 静态校验其引用的所有 `id(...)` 句柄，then 每个 LVGL `arc`、`bar`、`label`、`obj` 句柄均在同一配置的 `lvgl:` 树中精确定义，且 JSON 字段路径与 `n8n` 输出完全一致。
- Given 仓库新增 `esphome/README.md` 与 Python 测试脚本，when 运行仓库文档与 CI 回归检查，then 所有检查零错误通过且不触发任何外部网络写入。

## Implementation Notes

- 板级硬件层拆分为 `esphome/boards/waveshare-lcd4-v4.yaml`（`waveshare_io_ch32v003` @ `0x24`）与 `esphome/boards/waveshare-lcd4-v3.yaml`（`pca9554` @ `0x20`），统一暴露 `lcd_display`、`touch_panel`、`display_backlight` 句柄，`homelab-noc-lcd4.yaml` 仅需一行切换 `packages.board`。
- `homelab-noc-lcd4.yaml` 设置 `api.reboot_timeout: 0s` 与 `wifi.reboot_timeout: 0s`，避免在未接入 Home Assistant 的独立桌面看板场景下周期重启；`json::parse_json` 在校验完整字段与类型前不修改任何控件，遇到 HTTP 异常、网络超时或脏数据时保留上一帧数值并将顶栏切换为琥珀色 `STALE`。
- `esphome/n8n/homelab-noc-esp32-workflow.json` 对 PVE 节点请求设置 `600ms` 局域网超时、OCI 探针设置 `2500ms` 超时（合计低于 ESP32 端 `4s` 请求超时），且开启 `saveDataSuccessExecution: "none"` 避免每 15 秒轮询膨胀 `n8n` 执行记录库；`Verify X-NOC-Token` 在占位符未替换时默认拒绝（fail-closed）。
- 本机 Docker 守护进程当前未启动，未在宿主执行 `ghcr.io/esphome/esphome config` 容器命令，已通过 `tests/esphome-dashboard/test-noc-dashboard.py`（10 项测试）与 `scripts/ci/validate-documentation.sh false` 完成全部离线契约、I/O 矩阵与文档回归验证。
- 经 `step-04` 评审补丁：为 `OCI Tailscale Probe` 显式关闭重定向跟随（`followRedirects: false`），将 4 个串行局域网 PVE 请求超时收紧至 `250ms`（总预算 `3500ms < 4000ms`），为 V4 `waveshare_io_ch32v003` 背光补齐 `waveshare_io_ch32v003_id: io_expander` 与 `inverted: true`，并将 `esphome/README.md` 出厂备份流程统一为 `esptool-js` 浏览器 WebSerial 方案。
- 用户 2026-11-29 明确批准架构简化：移除 `esphome/n8n/` 中转工作流以消除 `pve0` 单点故障，改为 ESP32-S3 零后端直连三台 PVE（`verify_ssl: false`，显式设置 `max_response_buffer_size` 为 `4096`/`16384`）与 OCI 公网 IP（`http://159.13.46.201:80`，`follow_redirects: false`，本地 `millis()` 测量 RTT）；只读 `PVEAuditor` Token 存于 Git 忽略的 `esphome/secrets.yaml`。同步更新了 `homelab-noc-lcd4.yaml`、`secrets.yaml.example`、`esphome/README.md` 与 `tests/esphome-dashboard/test-noc-dashboard.py`。

## Plan Change Log

## Review Triage Log

### Pass 1 (`quick`, native subagent; cross-model PAL: not executed — opt-in not requested)

Verdict counts: `high: 2`, `medium: 3`, `low: 0`, `false: 0`, `maybe-false: 0`

| # | Location | Verdict | Route | Evidence & Action |
|---|----------|---------|-------|-------------------|
| 1 | `esphome/n8n/homelab-noc-esp32-workflow.json` (`OCI Tailscale Probe`), `tests/esphome-dashboard/test-noc-dashboard.py` | `high` | `patch` | `httpRequest` v4.2 默认开启重定向跟随，OCI `:80` 上的 Caddy 返回 `308` 跳转 `https://100.114.121.121/` 后因无裸 IP 证书导致 TLS 握手报错，使健康隧道误报 `LOST`。在 `OCI Tailscale Probe` 的 `options` 中显式设置 `redirect.redirect.followRedirects: false` 并在单测中断言该配置。 |
| 2 | `esphome/boards/waveshare-lcd4-v4.yaml` (`output`), `tests/esphome-dashboard/test-noc-dashboard.py` | `high` | `patch` | `waveshare_io_ch32v003` 输出平台遗漏关联父级芯片的 `waveshare_io_ch32v003_id: io_expander`（导致 `esphome config` 校验失败）及低电平背光所需的 `inverted: true`（导致 100% 亮度反向黑屏）。补齐 `waveshare_io_ch32v003_id: io_expander`、`inverted: true`、`zero_means_zero: true` 与 `max_value: 247` 并加入板级单测断言。 |
| 3 | `esphome/n8n/homelab-noc-esp32-workflow.json` (PVE `timeout`), `tests/esphome-dashboard/test-noc-dashboard.py` | `medium` | `patch` | 4 个串行局域网 PVE 请求（各 `600ms`）加 OCI 探针（`2500ms`）最坏耗时 `4900ms`，超出 ESP32 `http_request.timeout: 4s`，多故障并发时会被 `STALE` 掩盖 `ALERT`。将 4 个局域网 PVE 节点 `timeout` 收紧为 `250ms`（总预算 `3500ms < 4000ms`）并在单测中断言总超时预算。 |
| 4 | `tests/esphome-dashboard/test-noc-dashboard.py` (`test_secret_references_and_no_plaintext_credentials`) | `medium` | `patch` | 原测试仅检查 `!secret` 非空与子集关系及单一 UUID Token 正则，未逐字段断言敏感键必须为 `SecretRef` 实例及 `n8n` 节点无内联明文认证头。补齐全部敏感字段 `SecretRef` 精确集合断言与工作流节点无内联凭据扫描。 |
| 5 | `esphome/README.md` (第 5.1 节) | `medium` | `patch` | 第 5.1 节的 `docker run` 示例仅打印 `esptool.__version__` 且与第 5.2 节“macOS Docker Desktop 无法直接透传 USB 串口”自相矛盾。改为使用官方浏览器 `esptool-js` WebSerial 读取 `0x0` 起始 `0x1000000`（16MB）保存至本地忽略文件 `esphome/factory-backup.bin` 的完整可执行步骤。 |

## Design Notes

聚合 JSON 契约（控制在 ~210 字节，降低 ESP32 JSON 堆开销）：

```json
{
  "pve": [
    {"name": "pve0", "cpu": 24, "ram": 62, "ok": true},
    {"name": "pve1", "cpu": 18, "ram": 49, "ok": true},
    {"name": "pve2", "cpu": 31, "ram": 58, "ok": true}
  ],
  "rcc": {"ws_on": 4, "ws_total": 6, "vm500": "ok"},
  "oci": {"ok": true, "rtt_ms": 38}
}
```

OCI Tailscale RTT 测量方式：在 `n8n` 中用前置时间戳节点记录 `t0 = Date.now()`，随后经原生 `HTTP Request` 访问 `http://100.114.121.121:80`（开启 `neverError` + `ignoreResponseCode`，仅当 TCP/HTTP 收到任意响应头时视为隧道可达，连接拒绝不计在线、超时判离线），后置聚合节点计算 `Date.now() - t0` 作为 `rtt_ms`。

## Verification

**Commands:**
- `/Users/weierfu/Projects/IaC/.venv/bin/python tests/esphome-dashboard/test-noc-dashboard.py` -- expected: exit 0，I/O 矩阵全部场景、YAML `!secret` 完整性与 LVGL ID 映射断言全部通过
- `PYTHON_BIN=/Users/weierfu/Projects/IaC/.venv/bin/python scripts/ci/validate-documentation.sh false` -- expected: 输出 `documentation_status=passed`

**Manual checks (if no CLI):**
- 启动本机 Docker Desktop 后运行 `docker run --rm -v "$PWD/esphome:/config" ghcr.io/esphome/esphome config homelab-noc-lcd4.yaml`（先复制 `secrets.yaml.example` 为 `secrets.yaml`），确认 V4 与 V3 板级包均通过 ESPHome 官方语法校验。
