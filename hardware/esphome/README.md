# Homelab NOC 物理副屏（Waveshare ESP32-S3-Touch-LCD-4）

本目录提供 Waveshare `ESP32-S3-Touch-LCD-4`（4 寸 480×480 方形屏）的 **零后端直连版 `ESPHome + LVGL`** 单屏总览固件配置。设备直接通过局域网 Wi-Fi 每 15 秒串行查询三台 PVE 与 OCI 公网 IP，直接复用 Ansible Vault 中现有的 Homepage 监控 Proxmox API Token，无需新建账号或中转服务：

- **上排三卡**：直连 `pve0`（`192.168.1.50:8006`）、`pve1`（`192.168.1.51:8006`）、`pve2`（`192.168.1.52:8006`）实时 CPU 圆环（天蓝）与内存条（靛蓝），单项 ≥ 85% 或节点离线自动切红告警。
- **下左卡片（RemoteCC）**：直连 `pve2` 只读 QEMU 列表，仅统计非模板 `oci-hub-*` 工作空间运行数/总数与 `VM500`（`employee-access`）运行状态，不访问 BWS/D1，不输出员工标识。
- **下右卡片（OCI PUBLIC）**：直连公网 `http://159.13.46.201:80`（关闭重定向跟随），利用板载 `millis()` 测量真实往返时延（RTT），断连或超时自动标红 `TIMEOUT / LOST`。
- **顶栏全局状态灯**：全绿正常显示 `ALL OK`；任一卡片告警切换红色 `ALERT`；Wi-Fi 断线时保留上一帧数值并切换琥珀色 `STALE`（设备不重启）。

## 目录结构

```text
hardware/esphome/
  homelab-noc-lcd4.yaml          # 主固件配置（480x480 LVGL 单屏布局 + 15s 直连轮询）
  render-secrets.sh              # 从 Ansible Vault 注入现有 Homepage PVE Token 生成 secrets.yaml
  secrets.yaml.example           # 本地凭据模板（已被 Git 忽略的 secrets.yaml 的结构示例）
  boards/
    waveshare-lcd4-v4.yaml       # V4 板级驱动包（默认，CH32V003 I2C 扩展芯片 0x24）
    waveshare-lcd4-v3.yaml       # V3 板级驱动包（旧批次，TCA9554/PCA9554 扩展芯片 0x20）
```

---

## 1. 一键导入现有 Proxmox API Token（复用 Ansible Vault）

无需在 PVE 上手动建新账号。直接运行桥接脚本，从 `ansible/inventory/group_vars/all/vault.yml` 读取现有的 Homepage 监控凭据（`root@pam!homepage` + `vault_proxmox_api_password_homepage` 以及 `vault_homepage_pve2_api_token_id` / `secret`），自动生成权限 `0600`、已被 Git 忽略的 `hardware/esphome/secrets.yaml`，并自动随机生成 `api_encryption_key`、`ota_password` 与 `ap_fallback_password`：

```bash
./hardware/esphome/render-secrets.sh
```

随后只需编辑 `hardware/esphome/secrets.yaml`，把 `wifi_ssid` 与 `wifi_password` 改为你家局域网 Wi-Fi 即可（再次运行 `./hardware/esphome/render-secrets.sh` 会保留已填的 Wi-Fi 与随机密钥，仅刷新 Vault 中的 PVE Token）。

---

## 2. 硬件批次确认（V4 与 V3 一行切换）

Waveshare `ESP32-S3-Touch-LCD-4` 存在两个常见硬件批次，仅板载 I2C I/O 扩展芯片不同：

| 批次 | 板载 I/O 扩展芯片 | I2C 地址 | 对应包文件 |
|------|------------------|----------|-----------|
| **V4（默认）** | `CH32V003` 协处理器 | `0x24` | `boards/waveshare-lcd4-v4.yaml` |
| **V3（早期批次）** | `TCA9554` / `PCA9554` | `0x20` | `boards/waveshare-lcd4-v3.yaml` |

- 默认已指向 `boards/waveshare-lcd4-v4.yaml`。
- 若丝印标注为 `V3.0`（或首刷后串口 I2C 扫描显示 `Found i2c device at address 0x20` 而无 `0x24`），只需修改 `hardware/esphome/homelab-noc-lcd4.yaml` 顶部一行：
  ```yaml
  packages:
    board: !include boards/waveshare-lcd4-v3.yaml
  ```

---

## 3. 使用 Docker 本地编译固件

不在 macOS 宿主机全局安装 ESPHome，统一复用本机 Docker Desktop 运行官方镜像 `ghcr.io/esphome/esphome`：

```bash
# 语法与组件静态校验
docker run --rm -v "$PWD/hardware/esphome:/config" ghcr.io/esphome/esphome config homelab-noc-lcd4.yaml

# 编译完整固件（首次编译会自动拉取 ESP-IDF 工具链并缓存在 hardware/esphome/.esphome/）
docker run --rm -v "$PWD/hardware/esphome:/config" ghcr.io/esphome/esphome compile homelab-noc-lcd4.yaml
```

编译完成后，首刷完整镜像位于：
`hardware/esphome/.esphome/build/homelab-noc-lcd4/build/firmware.factory.bin`

---

## 4. 出厂固件备份、USB 首刷与无线 OTA 更新

### 4.1 首刷前备份出厂 16MB Flash（可选但推荐）

由于 macOS Docker Desktop 无法直接透传宿主 USB 串口，且不在宿主机全局安装新包，统一使用官方浏览器 WebSerial 工具完成备份：

1. 用 USB-C 数据线连接开发板（若未自动进入下载模式，按住背面 `BOOT` 键短按 `RESET` 后松开 `BOOT`）。
2. 使用 Chrome / Edge 打开 [ESP Tool Web (`esptool-js`)](https://espressif.github.io/esptool-js/)，点击 **Connect** 选择对应的 `USB JTAG/serial debug unit`（`/dev/cu.usbmodem*`）。
3. 切到 **Read Flash**，起始地址填 `0x0`，长度填 `0x1000000`（16MB），读取并下载保存为本地 Git 忽略文件 `hardware/esphome/factory-backup.bin`。
4. 完成后点击 **Disconnect** 释放串口，再进入下一步首刷。

### 4.2 通过 `web.esphome.io` 完成首次 USB 刷写

1. 使用 Chrome / Edge 打开 `https://web.esphome.io`。
2. 点击 **Connect**，选择对应的 `USB JTAG/serial debug unit`（`/dev/cu.usbmodem*`）。
3. 点击 **Install**，选择本地编译产出的 **`firmware.factory.bin`**（首次必须刷写包含引导分区的 `.factory.bin`，不要选 `.ota.bin`）。
4. 刷写完成后按一下板载 `RESET` 键，屏幕将在数秒内点亮并连接 Wi-Fi，约 15 秒内完成首次直连拉取并切换至 `ALL OK`。

### 4.3 后续无线局域网 OTA 一键更新

首次刷入后不再需要插拔 USB 线。修改界面或阈值后，直接通过局域网无线推送 OTA 固件：

```bash
docker run --rm -v "$PWD/hardware/esphome:/config" ghcr.io/esphome/esphome upload \
  --device homelab-noc-lcd4.local homelab-noc-lcd4.yaml
```
（若局域网未解析 `.local` mDNS，将 `homelab-noc-lcd4.local` 替换为路由器分配给设备的固定局域网 IP 即可。）

---

## 5. 离线自动化校验

修改固件 YAML 或脚本后，可在仓库根目录执行离线契约测试：

```bash
./.venv/bin/python tests/esphome-dashboard/test-noc-dashboard.py
```
