# Homelab IaC 系统架构文档

**Last Updated**: 2026-10-10
**Status**: ✅ Active  
**Owner**: Homelab IaC Project

## 文档概览

本文档描述 Homelab Infrastructure as Code 项目的完整系统架构，包括基础设施层、编排层、配置管理层、服务层和网络拓扑。

### 文档目的

- 为新成员提供系统全貌的快速理解
- 作为架构决策的权威参考
- 指导新服务的集成和部署
- 记录关键设计决策和技术选型

### 相关文档

- [Ansible Vault 架构设计](ansible-vault-architecture.md) - 密码管理架构
- [Ansible Role 架构设计](ansible-role-architecture.md) - Role 组织模式
- [Proxmox 双节点与 N100 QDevice](proxmox-qdevice-architecture.md) - 当前仲裁、权限、启动与回滚
- [Hindsight 共享记忆服务（pve0 LXC 118）](hindsight-memory-architecture.md) - 部署事实、Codex 登录、网络与认证（含无登录的网页控制台）、资源与重排性能、逻辑导出方法、网络依赖与已知事故、网关旧部署的经验教训
- [快速参考指南](../guides/QUICK-REFERENCE.md) - 常用命令速查

## 架构层次图

```
┌─────────────────────────────────────────────────────────────────────┐
│                        用户交互层 (User Layer)                        │
│  Homepage Dashboard • Tailscale VPN • Caddy Reverse Proxy           │
└─────────────────────────────────────────────────────────────────────┘
                                  │
┌─────────────────────────────────────────────────────────────────────┐
│                      应用服务层 (Application Layer)                   │
│  Netbox • Immich • n8n • Jenkins • RustDesk • Anki Sync             │
└─────────────────────────────────────────────────────────────────────┘
                                  │
┌─────────────────────────────────────────────────────────────────────┐
│                     配置管理层 (Configuration Layer)                  │
│  Ansible Playbooks + Roles + Inventory                              │
│  • Docker Runtime  • Service Deployment  • Health Checks             │
└─────────────────────────────────────────────────────────────────────┘
                                  │
┌─────────────────────────────────────────────────────────────────────┐
│                      编排层 (Orchestration Layer)                     │
│  Terraform + HCP Cloud Backend                                       │
│  • VM/LXC Provisioning  • Resource Management  • State Management    │
└─────────────────────────────────────────────────────────────────────┘
                                  │
┌─────────────────────────────────────────────────────────────────────┐
│                    基础设施层 (Infrastructure Layer)                  │
│  Proxmox VE Cluster + 独立 pve2 • Oracle Cloud Infrastructure       │
│  • Physical Servers  • Network  • Storage                            │
└─────────────────────────────────────────────────────────────────────┘
                                  │
┌─────────────────────────────────────────────────────────────────────┐
│                      数据层 (Data & IPAM Layer)                       │
│  Netbox IPAM/DCIM • Proxmox Backup Server • Cloud Storage            │
└─────────────────────────────────────────────────────────────────────┘
```

## 核心架构原则

### 1. 职责分离 (Separation of Concerns)

| 层次 | 职责 | 工具 | 不负责 |
|------|------|------|--------|
| **Provisioning** | 创建 VM/LXC 资源 (CPU, RAM, Disk, Network) | Terraform | 软件安装、服务配置 |
| **Configuration** | 安装软件、配置服务、部署应用 | Ansible | 创建虚拟机、管理存储 |
| **Verification** | 健康检查、部署验证、端点测试 | Ansible (verify tags) | 实际部署操作 |

**设计决策**:
- ✅ Terraform 管理资源生命周期（create/update/destroy）
- ✅ Ansible 管理配置和应用状态（install/configure/verify）
- ✅ 清晰的边界防止职责混淆（例如：Terraform 不部署 Docker 容器）

### 2. 声明式配置 (Declarative Configuration)

所有基础设施和配置都是代码化、版本化、幂等的：

```hcl
# Terraform: 声明期望状态
module "netbox" {
  source       = "../modules/proxmox-vm"
  vm_name      = "netbox"
  target_node  = "pve0"
  cores        = 2
  memory       = 4096
}
```

```yaml
# Ansible: 声明配置期望
- name: Install Docker
  apt:
    name: docker.io
    state: present
```

### 3. 单一数据源 (Single Source of Truth)

| 数据类型 | 权威来源 | 同步机制 |
|----------|----------|----------|
| **密码凭证** | Ansible Vault (`vault.yml`) | `scripts/get-secrets.sh` → Terraform |
| **基础设施状态** | Terraform State (HCP Cloud) | Dynamic Inventory → Ansible |
| **网络/IPAM** | Netbox | Terraform → Netbox (push), 未来计划 pull |
| **备份业务策略** | PVE / PBS | 操作者管理；Ansible不下发作业和保留/GC/verify计划 |
| **QDevice / HAOS appliance（2026-10-02）** | PVE 与 N100 的现场配置 | 当前由操作者维护；尚未纳入 Terraform/Ansible ownership，见 [QDevice 架构](proxmox-qdevice-architecture.md) |
| **Hindsight 记忆服务（2026-10-27）** | pve0 LXC 118 `/opt/hindsight/` 的现场配置 | 当前由操作者维护；尚未纳入 Terraform/Ansible ownership，见 [Hindsight 架构](hindsight-memory-architecture.md) |

### 4. 自动化验证 (Automated Verification)

每个服务部署都包含内置健康检查：

```yaml
# 验证模式：所有 playbook 的第二个 play
- name: Verify Service Deployment
  hosts: service_name
  tags: [verify]
  tasks:
    - name: Wait for service port
      wait_for: port=8080 timeout=60
    - name: Test HTTP endpoint
      uri: url=http://localhost:8080
    - name: Check Docker health
      command: docker ps --filter health=healthy
```

## 基础设施层架构

### 物理拓扑

```
                      ┌──────────────────┐
                      │  Internet / WAN  │
                      └────────┬─────────┘
                               │
                    ┌──────────┴──────────┐
                    │   Gateway Router    │
                    │   192.168.1.1       │
                    └──────────┬──────────┘
                               │
        ┌──────────────────────┼──────────────────────┐
        │                      │                      │
┌───────┴────────┐   ┌─────────┴────────┐   ┌────────┴────────┐
│   Proxmox VE   │   │ 独立 Proxmox VE │   │  Oracle Cloud   │
│   Cluster      │   │   Host           │   │  Infrastructure │
│   (pve0/pve1)  │   │     (pve2)      │   │  (oci-01)       │
└────────────────┘   └──────────────────┘   └─────────────────┘
      │
      ├── vmbr0: Management Network (192.168.1.0/24)
      └── vmbr1: VM/LXC Network (192.168.1.0/24)
```

### Hypervisor 分布

| 平台 | 用途 | 管理工具 | Terraform Provider |
|------|------|----------|-------------------|
| **Proxmox VE** | 主要虚拟化平台，运行大部分服务 | Web UI (8006), CLI | `bpg/proxmox` 0.118.1 |
| **独立 Proxmox pve2** | T7910，PBS VM100、container-lab VM108 及员工工作区 VM；与 pve0/pve1 集群分离 | Web UI (.52:8006), CLI | `bpg/proxmox` 0.118.1，独立 alias |
| **VMware ESXi（已退役）** | 用户确认宿主退役，T7910 已改为 pve2；仅保留历史代码/state依据 | 无活动部署入口 | 历史 `vmware/vsphere` |
| **Oracle Cloud** | 公有云实例（未来扩展） | OCI Console | `oracle/oci` |

### 双节点集群仲裁（2026-10-02 已实施）

`HomePVECluster` 当前为 pve0/pve1 **各 1 票**，N100/iStoreOS（`192.168.1.1`）上的独立 qnetd Docker 容器 **`192.168.1.53` 提供 1 票**；总票数 3、quorum 2、`config_version 11`。pve2 继续独立，N100 不作为 PVE 成员。该方案取代历史 3/1 投票。

见证通过 `br-lan` macvlan 接入；已覆盖 ingress 路径按源 `.50/.51` 与 TCP 5403 过滤，qnetd 强制 TLS 客户端证书认证。最终容器非 root、只读根文件系统、无额外 capability，临时 SSH 已撤销，NSS 持久保存于 `/mnt/data/qnetd/state/`。启动顺序为 S98 guard → 原 S99 Docker → S99 qnetd；任何网关/Docker 重启、掉电或崩溃恢复后（含非计划），以及任一 PVE 计划停机前，须验收规则、客户端与票数。缺失容器时经 guard 确认后用 `/etc/init.d/qnetd start` 恢复，不能把 restart 策略当作全部异常路径的启动门控保证。

本次确认双方在线、quorate、TLS 客户端证书已验证；没有做节点故障、断网或重启演练。相对旧 3/1，pve0 单独存活且见证不可达时也不 quorate，因此任一 PVE 停机期间不要同时维护 N100。QDevice 不等于配置 VM HA、共享存储或修复磁盘/PBS 问题。详情与安全回滚见 [QDevice 架构](proxmox-qdevice-architecture.md)。

### 虚拟机类型

```
Proxmox VE Cluster
├── QEMU VMs (Ubuntu 22.04/24.04/26.04 + Windows Server)
│   ├── immich (VMID 101)        # 照片管理
│   ├── rustdesk (VMID 102)      # 远程桌面
│   ├── netbox (VMID 104)        # IPAM/DCIM
│   ├── home-assistant (VMID 114) # pve0 HAOS, vmdata, operator-managed
│   └── proxmox-datacenter-manager (VMID 117) # pve0 多节点管理
│
└── LXC Containers (Debian 12；118 为 Ubuntu 24.04)
    ├── anki (VMID 100)          # Anki 同步服务器
    ├── homepage (VMID 103)      # Dashboard
    ├── caddy (VMID 105)         # 反向代理
    ├── n8n (VMID 106)           # 工作流自动化
    ├── jenkins (VMID 107)       # CI/CD
    ├── fileserver (VMID 111)    # 文件与 Time Machine 存储
    └── hindsight (VMID 118)     # pve0 非特权 LXC，Docker host 网络，operator-managed

独立 Proxmox pve2
└── container-lab (VMID 108)     # Ubuntu 26.04；PVE 实机名 containerlab；stopped/onboot0
```

> **pve2 VMID 与 IP 对齐（2026-11-29）**：网关 DHCP 池缩为 `.150–.230`，`.231–.254` 留给 VM，
> pve2 上 VMID 取 IP 最后一段：PBS 100→249（IP 不变）、Cat9800-WLC 101→231、Cisco-ISE 102→232、
> laas-local-controller 103→233、containerlab 108→234（IP `.108`→`.234`）。步骤见
> [pve2 VMID 重编号](../deployment/pve2-vmid-renumber.md)。

> **VM108现行命名（2026-10-26）**：用户可见名称为 `container-lab`，代码入口为
> `terraform/proxmox/container-lab.tf`、`ansible/playbooks/deploy-container-lab.yml`；
> inventory 地址为 `ansible_host.container_lab`，output 为 `container_lab_ip`（2026-11-29 起为 `192.168.1.234/24`，VMID 同步改为 234，见下方）。
> 原 inventory 资源通过显式 `moved` 保留身份；实际 PVE 名称 `containerlab`、guest hostname、Cloud-Init、硬件及停止状态不因本次整理改变。
> 后续旧名 `ubuntu-2604` 的日期记录保留历史含义，迁移进度以[执行计划](https://github.com/blue126/IaC/blob/751f7b6da8c4bf92cfa62c8fc77f7c61626ce146/_bmad-output/plan-proxmox-consolidation-execution.md)为准。

> **退役状态（2026-08-12）**：pve0 的 LXC 109 `claude-agent` 已通过
> Terraform 定向 saved plan 销毁，手工 VM 110 `claude-desktop` 已在优雅关机后
> 通过 Proxmox 原生命令销毁。两者已从活动备份作业移除，对应 PBS 恢复点也已删除。
>
> **实测状态（2026-09-11）**：原 Veeam worker VMID 108 与手工 PNET4.2.4 VMID 110
> 已退役；VMID 108 已由 Terraform 直接重建为 `ubuntu-2604`（4 CPU、32 GiB、100 GiB系统盘），
> 地址 `192.168.1.108`。Ubuntu 26.04、QGA、密钥登录和禁用 SSH 密码认证均已验收；
> VMID 109 保持不变，VMID 110 已释放。

> **实测状态（2026-10-02）**：停用 PaddleSpeech CT114 已完整离线归档后退役；VMID 114
> 现为 pve1 HAOS VM（2 vCPU、4 GiB、64 GiB + EFI、Q35/OVMF、`local-lvm`、`vmbr1`、autostart），
> 静态 `192.168.1.114/24`，网关/DNS `.1`；同日只读查询已确认 onboarding 全部完成，Core 端口观测为 80（后续可变）。当前由操作者维护，未纳入
> Terraform/Ansible ownership，也未加入显式列出 100–109 的 PBS 作业；归档及证据见 [QDevice 架构](proxmox-qdevice-architecture.md)。

### 存储架构

| 存储池 | 类型 | 用途 | 备份策略 |
|--------|------|------|----------|
| `local` | directory | ISO、模板、片段 | 不备份 |
| `vmdata` | ZFS（pve0 `mainpool/vmdata`） | VM 与 LXC 根盘 | PBS 作业已配置，当前禁用 |
| `local:vztmpl` | directory | LXC 模板 | 不备份 |
| `pbs` | Proxmox Backup Server | pve0 → pve2 PBS datastore `backup` | 00:00 作业当前禁用；成员见下方现行拓扑，没有第二副本（D15） |

## 编排层架构 (Terraform)

### 目录组织结构

```
terraform/
├── proxmox/                      # Proxmox 环境
│   ├── versions.tf              # Terraform + Provider 版本
│   ├── provider.tf              # Proxmox provider 配置
│   ├── variables.tf             # 输入变量定义
│   ├── pve-cluster.tf           # PVE宿主inventory（含独立pve2）
│   ├── pbs.tf                   # pve2 VM100 + import声明 + PBS inventory
│   ├── netbox.tf                # Netbox VM + Ansible 主机
│   ├── immich.tf                # Immich VM + Ansible 主机
│   ├── homepage.tf              # Homepage LXC + Ansible 主机
│   ├── anki.tf                  # Anki LXC + Ansible 主机
│   ├── jenkins.tf               # Jenkins VM + Ansible 主机
│   ├── n8n.tf                   # n8n VM + Ansible 主机
│   ├── rustdesk.tf              # RustDesk VM + Ansible 主机
│   ├── caddy.tf                 # Caddy LXC + Ansible 主机
│   └── provisioning.tf          # 共享资源（如 cloud-init 片段）
│
├── esxi/                         # 已退役；保留历史配置/state对账依据
│   ├── versions.tf
│   ├── provider.tf
│   └── variables.tf
│
├── oci/                          # Oracle Cloud 环境
│   ├── versions.tf
│   ├── provider.tf
│   ├── compute.tf               # OCI 计算实例
│   └── variables.tf
│
├── netbox-integration/           # Netbox DCIM 数据管理
│   ├── versions.tf              # Netbox provider
│   ├── provider.tf
│   ├── main.tf                  # Site/Cluster 定义
│   ├── pvecluster.tf            # Proxmox 集群元数据
│   ├── infrastructure.tf        # 物理设备 + 网桥
│   ├── vm.tf                    # QEMU VM 清单
│   ├── containers.tf            # LXC 清单
│   ├── services.tf              # 服务端口映射
│   ├── connections.tf           # Cable 拓扑连接
│   └── resources.tf             # 角色、类型等基础数据
│
└── modules/                      # 可重用模块
    ├── proxmox-vm/              # Proxmox QEMU VM 模块
    │   ├── main.tf              # bpg/proxmox provider 资源
    │   ├── variables.tf         # 模块输入
    │   └── outputs.tf           # 模块输出（IP、VMID）
    │
    ├── proxmox-lxc/             # Proxmox LXC 模块
    │   ├── main.tf
    │   ├── variables.tf
    │   └── outputs.tf
    │
    └── esxi-vm/                 # ESXi VM 模块
        ├── main.tf
        ├── variables.tf
        └── outputs.tf
```

### Per-Service 文件模式

通用 `proxmox-vm` 模块适用于按模板名称克隆、单网卡和标准 Cloud-Init 的 VM。员工网关和个人 VM 是当前例外：多张隔离网卡、vendor-data、启动 hook、受控首次启动及保盘约束写在员工专属 Terraform 资源中。员工资源统一使用已有的 `proxmox.pve2` token provider；它不是 VM 模块，也不创建独立 state。原 `proxmox.employee` 别名使用同一节点的 `root@pam` API 认证，已在六个员工资源的零资源变更计划及 state provider 绑定核验后移除。今后迁移到通用模块仍须审查 state 与计划，不能使已登记 VM 或磁盘重建。实施细节见员工工作区部署指引 `docs/guides/employee-claude-workspace.md`（该文件已移至私有 remotecc 仓库的 `IaC/` 下）。

每个服务一个独立的 `.tf` 文件，包含三个资源：

```hcl
# terraform/proxmox/netbox.tf

# 1. 模块调用 - 创建 VM/LXC
module "netbox" {
  source = "../modules/proxmox-vm"
  
  vm_name      = "netbox"
  target_node  = "pve0"
  vmid         = 104
  ip_address   = "192.168.1.104/24"
  cores        = 2
  memory       = 4096
  disk_size    = "20G"
  storage_pool = var.storage_pool
  sshkeys      = var.sshkeys
}

# 2. Ansible 动态清单 - 桥接到配置管理
resource "ansible_host" "netbox" {
  name   = "netbox"
  groups = ["pve_vms"]
  variables = {
    ansible_user = "ubuntu"
    ansible_host = "192.168.1.104"
  }
}

# 3. 输出 - 便于引用和调试
output "netbox_ip" {
  value = module.netbox.default_ip
}
```

### Backend 配置

```hcl
# HCP Terraform Cloud - 远程状态管理
terraform {
  cloud {
    organization = "homelab-roseville"
    workspaces {
      name = "iac-proxmox-lab"  # 每个环境独立 workspace
    }
  }
}
```

**设计优势**:
- ✅ 状态文件加密存储
- ✅ 团队协作锁定机制
- ✅ 历史版本管理
- ✅ 敏感数据不落本地

### Provider 版本策略

| Provider | Version | 原因 |
|----------|---------|------|
| `bpg/proxmox` | 0.118.1 | 官方推荐，支持 Proxmox VE 8.x/9.x |
| `ansible/ansible` | ~> 1.3.0 | 动态清单集成 |
| `e-breuninger/netbox` | 3.10.0 | Netbox v4.1 兼容 |
| `vmware/vsphere` | latest | ESXi 标准 provider |

### Terraform → Ansible 桥接

```
Terraform State (HCP Cloud)
         │
         │ terraform output -json
         ▼
  Dynamic Inventory
  (terraform.tfstate.d/)
         │
         │ ansible-inventory --list
         ▼
  Ansible Playbooks
```

**刷新命令**:
```bash
./scripts/refresh-terraform-state.sh
```

## 配置管理层架构 (Ansible)

### Inventory 结构

```
ansible/inventory/
├── groups.yml                    # 组层次结构定义
├── terraform.yml                 # Terraform 动态清单配置
│
├── group_vars/                   # 组级别变量
│   ├── all/
│   │   ├── common.yml           # 全局通用变量
│   │   └── vault.yml            # 加密密码（18 个密码）
│   ├── proxmox_cluster.yml      # Proxmox 节点配置
│   ├── pve_vms.yml              # QEMU VM 通用配置
│   ├── pve_lxc.yml              # LXC 通用配置
│   ├── tailscale.yml            # Tailscale VPN 配置
│   └── oci.yml                  # OCI 实例配置
│
└── host_vars/                    # 主机特定变量
    ├── homepage.yml             # Homepage 专属 API keys
    ├── netbox.yml               # Netbox 配置覆盖
    └── ...
```

### 组层次结构

```yaml
# Active groups; see inventory/groups.yml for the full hierarchy.
all:
  children:
    proxmox_cluster:             # Host configuration group, includes standalone pve2
    oci:
    tailscale:
      children:
        proxmox_cluster:
        pve_lxc:
        pve_vms:
        oci:
    lan_only:                    # 不进 tailnet：install-tailscale.yml 用 tailscale:!lan_only，tailscale role 跳过成员
      children:
        gitea:                   # CT119
        jenkins:                 # CT107
        jenkins_agent:           # CT110
    pve_vms:
    pve_lxc:
```

`lan_only` 只能列 Terraform `ansible_host` 给出的服务组，不能直接列主机：`cloud.terraform` inventory 插件遇到已被别的来源声明的主机会整份报错。

### Ansible Playbook 模式

标准的两阶段 playbook 模式：

```yaml
# ansible/playbooks/deploy-netbox.yml

# ======= 第一阶段：部署 =======
- name: Deploy Netbox Service
  hosts: netbox
  become: yes
  roles:
    - docker          # 安装 Docker
    - netbox          # 部署 Netbox

# ======= 第二阶段：验证 =======
- name: Verify Netbox Deployment
  hosts: netbox
  become: yes
  tags: [verify]
  tasks:
    - name: Wait for Netbox web server
      wait_for:
        port: 8080
        timeout: 60
    
    - name: Check Docker service status
      systemd:
        name: docker
      register: docker_status
    
    - name: Assert Docker is running
      assert:
        that:
          - docker_status.status.ActiveState == "active"
    
    - name: Test Netbox web interface
      uri:
        url: "http://localhost:8080"
        status_code: [200, 302]
    
    - name: Display deployment summary
      debug:
        msg: |
          ✅ Netbox Deployment Successful
          Web Interface: http://{{ ansible_host }}:8080
          Superuser: {{ netbox_superuser_name }}
```

### Role 目录结构

```
ansible/roles/
├── common/                      # 基础配置（时区、locale、工具）
│   ├── tasks/main.yml
│   └── defaults/main.yml
│
├── docker/                      # Docker 引擎安装
│   ├── tasks/main.yml
│   ├── handlers/main.yml
│   └── defaults/main.yml
│
├── tailscale/                   # Tailscale VPN 客户端
│   ├── tasks/main.yml
│   └── defaults/main.yml
│
├── netbox/                      # Netbox IPAM/DCIM
│   ├── tasks/main.yml
│   ├── defaults/main.yml
│   └── templates/
│
├── immich/                      # Immich 照片管理
│   ├── tasks/main.yml
│   ├── defaults/main.yml
│   └── templates/
│       └── docker-compose.yml.j2
│
├── pbs/                         # Proxmox Backup Server
│   ├── tasks/
│   │   ├── main.yml
│   │   ├── storage.yml
│   │   └── users.yml
│   └── defaults/main.yml
│
│   ├── tasks/main.yml
│   └── defaults/main.yml
│
├── caddy/                       # Caddy 反向代理
│   ├── tasks/main.yml
│   ├── templates/
│   │   └── Caddyfile.j2
│   └── defaults/main.yml
│
├── homepage/                    # Homepage Dashboard
│   ├── tasks/main.yml
│   ├── templates/
│   │   ├── services.yaml.j2
│   │   └── docker-compose.yml.j2
│   └── defaults/main.yml
│
└── ...
```

### Role 设计原则

| 原则 | 说明 | 示例 |
|------|------|------|
| **单一职责** | 每个 role 只做一件事 | `docker` role 只安装 Docker，不部署容器 |
| **可组合性** | Role 可以被多个 playbook 复用 | `docker` role 被所有容器化服务 playbook 使用 |
| **参数化** | 只变量化**真正会变化**的值 | IP 地址、域名、路径 — 是；标准端口号、协议 — 否 |
| **幂等性** | 重复执行结果一致 | 使用 `creates:`、`when:`、`state: present` |
| **内置验证** | 关键步骤后验证结果 | `wait_for` 端口、`uri` 检查 HTTP |

## 应用服务层架构

### 服务清单

| 服务名 | 类型 | 端口 | 用途 | Docker Compose | Tailscale |
|--------|------|------|------|----------------|-----------|
| **Netbox** | VM | 8080 | IPAM/DCIM 网络管理 | ✅ | ✅ |
| **Immich** | VM | 2283 | 照片管理 + ML | ✅ | ✅ |
| **n8n** | VM | 5678 | 工作流自动化 | ✅ | ✅ |
| **Jenkins** | VM | 8090 | CI/CD 持续集成 | ✅ | ✅ |
| **RustDesk** | VM | 21115-21119 | 远程桌面服务 | ✅ | ✅ |
| **Anki Sync** | LXC | 27701 | Anki 卡片同步 | ❌ Systemd | ✅ |
| **Homepage** | LXC | 3000 | 服务 Dashboard | ✅ | ✅ |
| **Caddy** | LXC | 80/443 | 反向代理 + SSL | ❌ Native | ✅ |
| **PBS** | pve2 VM100 | 8007 | Proxmox 备份服务器；state/inventory已纳管，恢复后完整plan无变更 | ❌ Native | ❌ |
| **Proxmox Datacenter Manager** | pve0 VM117 | 8443 | 多节点管理；192.168.1.117，2核/4GiB/vmdata 40G | ❌ Native | ✅ Terraform 接管 |
| **Home Assistant OS** | pve0 VM114 | 80（2026-10-02 观测，后续可变） | `.114`；HAOS appliance，操作者维护 | ❌ HAOS 内部管理 | 未配置 |
| **Corosync qnetd** | N100 独立容器 | 5403 / TLS | `.53`；PVE 外部见证，仅允许 `.50/.51` | ✅ 操作者维护 | 不使用 |
| **Hindsight** | pve0 LXC 118（非特权，Docker host 网络） | 9077（API + MCP）、19077（网页控制台，**无登录**）/ HTTP，监听 LXC 的所有接口 | AI Agent 共用长期记忆（API + MCP，需 Bearer key），经内置 `openai-codex` 提供方调 LLM（本机自己的 Codex 登录）；Claude Code/Codex/CodeBuddy 已切换；备份由运维方另行规划 | ✅ 操作者维护 | 未配置 |

### 服务依赖图

```
                    ┌──────────────┐
                    │   Caddy      │  反向代理层
                    │  (TLS 终结)  │
                    └──────┬───────┘
                           │
        ┏━━━━━━━━━━━━━━━━━━┻━━━━━━━━━━━━━━━━━━┓
        ┃                                     ┃
   ┌────┴────┐                         ┌─────┴─────┐
   │ Netbox  │                         │  Homepage │
   │         │                         │ Dashboard │
   └────┬────┘                         └─────┬─────┘
        │                                    │
        │ API                           API Polling
        │                                    │
   ┌────┴────────────────────────────────────┴─────┐
   │                                                │
┌──┴───┐  ┌────────┐  ┌──────┐  ┌─────────┐  ┌───┴────┐
│Immich│  │   n8n  │  │Jenkins│ │RustDesk │  │  Anki  │
│      │  │        │  │       │  │         │  │  Sync  │
└──────┘  └────────┘  └───────┘  └─────────┘  └────────┘
   │                      │
   ├─ PostgreSQL         ├─ PostgreSQL
   ├─ Redis              └─ Shared Volumes
   ├─ Machine Learning
   └─ Typesense
```

### 服务部署模式

#### Docker Compose 服务模式

大多数服务使用 Docker Compose 部署：

```yaml
# roles/netbox/tasks/main.yml
- name: Clone Netbox Docker repository
  git:
    repo: "{{ netbox_git_repo }}"
    dest: "{{ netbox_install_dir }}"
    version: "{{ netbox_git_version }}"

- name: Create docker-compose.override.yml
  copy:
    dest: "{{ netbox_install_dir }}/docker-compose.override.yml"
    content: |
      services:
        netbox:
          image: "{{ netbox_image }}"
          ports:
            - "{{ netbox_port }}:8080"

- name: Start Netbox
  command: docker compose up -d
  args:
    chdir: "{{ netbox_install_dir }}"
```

#### Systemd 服务模式

LXC 内的轻量服务使用 systemd：

```yaml
# roles/anki/tasks/main.yml
- name: Deploy Anki Sync Server systemd service
  template:
    src: anki-sync-server.service.j2
    dest: /etc/systemd/system/anki-sync-server.service

- name: Enable and start Anki service
  systemd:
    name: anki-sync-server
    enabled: yes
    state: started
    daemon_reload: yes
```

### 网络架构

#### IP 地址分配

| 网段 | 用途 | DHCP | 管理工具 |
|------|------|------|----------|
| `192.168.1.1-99` | 物理设备、网关、核心服务 | ❌ 静态 | Netbox IPAM |
| `192.168.1.100-199` | Proxmox VM/LXC | ❌ 静态 | Terraform + Netbox |
| `192.168.1.200-254` | 动态设备 | ✅ DHCP | 路由器 |

2026-10-02 的新增例外：qnetd `.53` 以 OpenWrt `dhcp.qnetd_witness` 静态记录维护，HAOS VM114
在客机内使用静态 `.114`；本次未同步 NetBox 或改变 Terraform ownership。不能把上表当成这些新资源已被 IaC 纳管的证据。
2026-10-10 起 Hindsight 运行在 pve1 的 LXC 118，2026-10-26 已整体迁至 pve0，使用静态 `192.168.1.118/24`（沿用“IP 末段 = VMID”的惯例），由操作者手工创建；
本次同样未改变 Terraform ownership，NetBox 实例未核对。

#### Tailscale VPN 拓扑

```
Tailscale Network (100.x.x.x/32)
├── Exit Node: 无（当前仅内网互联）
├── Subnet Router: 无（未来计划暴露 192.168.1.0/24）
└── Nodes:
    ├── netbox.wyrm-wall.ts.net
    ├── immich.wyrm-wall.ts.net
    ├── homepage.wyrm-wall.ts.net
    ├── n8n.wyrm-wall.ts.net
    ├── jenkins.wyrm-wall.ts.net
    └── ...
```

**MagicDNS**: 启用，自动解析 `<hostname>.wyrm-wall.ts.net`

#### 端口映射策略

| 服务 | 内部端口 | Caddy 代理 | Tailscale 直连 | 公网暴露 |
|------|----------|-----------|---------------|----------|
| Netbox | 8080 | ✅ https://netbox.home.lan | ✅ | ❌ |
| Immich | 2283 | ✅ https://immich.home.lan | ✅ | ❌ |
| Homepage | 3000 | ✅ https://home.lan | ✅ | ❌ |
| n8n | 5678 | ❌ | ✅ | ❌ |
| Jenkins | 8090 | ❌ | ✅ | ❌ |

## 数据层架构

### Netbox IPAM/DCIM 集成

#### 数据流向

```
Proxmox 实际基础设施（ESXi 已退役）
         │
         │ Terraform 读取状态
         ▼
  Terraform State (HCP)
         │
         │ Terraform Apply
         ▼
  Netbox Provider (e-breuninger/netbox)
         │
         │ REST API
         ▼
  Netbox Database (真实数据)
```

#### 数据模型层次

```
Site (homelab)
 └── Cluster (pve-cluster-01)
      ├── Devices (物理节点)
      │    ├── pve0
      │    │    ├── vmbr0 (interface)
      │    │    │    └── 192.168.1.10/24 (IP)
      │    │    └── vmbr1 (interface)
      │    │         └── 192.168.1.11/24 (IP)
      │    └── pve1
      │         └── vmbr1
      │              └── 192.168.1.51/24
      │
      └── Virtual Machines
           ├── netbox (role: vm)
           │    └── eth0
           │         └── 192.168.1.104/24
           ├── immich (role: vm)
           │    └── eth0
           │         └── 192.168.1.105/24
           └── LXC Containers
                ├── homepage (role: lxc)
                └── anki (role: lxc)
```

#### Netbox 集成文件结构

```
terraform/netbox-integration/
├── pvecluster.tf           # Site/Cluster 元数据
├── infrastructure.tf       # 物理设备 + 网桥接口
├── vm.tf                   # QEMU VM + 网络接口 + IP
├── containers.tf           # LXC + 网络接口 + IP
├── services.tf             # 应用服务 + 端口映射
└── connections.tf          # Cable 连接（vmbr ↔ VM eth0）
```

**设计原则**:
- ✅ Terraform 是**推送方** (push) — 基础设施变更后同步到 Netbox
- ⚠️ Netbox 不是数据源 (pull) — Terraform 不从 Netbox 读取配置（未来计划）
- ✅ 字段所有权清晰 — Terraform 管理规格，Netbox 补充标签/备注

### Proxmox Backup Server 架构

> 备份架构正处于分阶段整合中，权威文档是
> [备份架构整合规范](../architecture/backup-architecture-consolidation-spec.md)（含关键决策记录）。
> 本节区分现行拓扑与带日期的历史快照，细节与理由以该规范及最新执行记录为准。

#### 迁移后的现行拓扑（2026-10-27）

pve1 已无 VM/LXC，源业务卷已按用户授权删除。Fileserver CT111、OpenBao VM112/113、HAOS VM114、FunASR VM115、PDM VM117、Hindsight CT118 均位于 pve0；container-lab VM108 位于独立 pve2，保持 stopped/onboot0。Windows VM116 按用户授权删除。

CT111 根盘为 pve0 `vmdata:subvol-111-disk-0`（8GiB），数据盘为 `local-zfs:subvol-111-disk-0`（800GiB，挂载 `/srv/timemachine`，quota/refquota/reservation 均为800GiB），SMB 报告容量760GiB。旧 pve1 8GiB/900GiB 两卷已删除。PBS 仍在独立 pve2 的 VM100（`192.168.1.249`），现用备份存储不依赖 pve1。

2026-10-27 读取 `/etc/pve/jobs.cfg`：pve0 snapshot 作业成员为 `100,101,102,103,104,105,106,107,109,112,113,114,115,117,118`，00:00，**enabled=0**；pve1 的 all 作业也为 **enabled=0**。108 按用户决定免备份；111 的迁后 T1/verify 已取消，不列入该 snapshot 作业。这里记录当前配置，不代表周期备份正在执行；此次仅恢复 Jenkins，未启用备份作业。

**2026-11-17 只读现场核对**（补充上文，未做任何变更）：

- **pve0 硬件**：Lenovo ThinkStation P330 Tiny（机型号 30CE），业务口为 ConnectX-3 万兆 `enp1s0`（`mlx4_core`，承载 `vmbr1` `.50`）。板载千兆 `eno1`（`e1000e`）未接线，所以挂在其上的 `vmbr0` `.20` 当前没有链路，与[备份规范 5.4 节](backup-architecture-consolidation-spec.md)记录的"电口未接线"一致。
- **pve0 存储**：`mainpool` 为 990 PRO 2TB ×2 镜像；`rpool`（`local-zfs`）是**单块** WD Blue SA510 1TB，没有冗余。Time Machine 数据卷的 800GiB reservation 落在这块盘上：池实际写入约 458G / 928G，但 PVE 按预留计算，`local-zfs` 显示已占约 91%。
- **PBS `tank`**（pve2 VM100 客机内）：共 13.0T，已用 1.01T，含三组镜像——`mirror-0` HITACHI 8TB ×2、`mirror-2` WD Red Plus 6TB ×2（原 pve1 `tank` 的两块盘）、`special mirror-1` SM963 256G ×2。v1.14 记录的"仅 8TB 镜像、无 special vdev"已过时；`roles/pbs/defaults` 已与现场一致。
- **备份作业**：pve0 与 pve1 的作业仍为 `enabled=0`，目前没有周期备份。

**2026-12-18 只读核对 `/etc/pve/jobs.cfg`**（补充上一条，未做任何变更）：pve0 主 snapshot 作业（00:00，存储 `pbs`）仍为 `enabled 0`，成员已变为 `100,101,102,103,104,105,106,107,109,110,112,113,114,115,116,117,118`；pve1 的 all 作业也仍为 `enabled 0`。另有一个启用中的作业 `686d6cc6`：每天 03:30 以 snapshot 模式对 CT107（Jenkins，含 Terraform state）和 VM116（remotecc-ops）做 vzdump，存到 pve0 本地存储 `local`（`/var/lib/vz/dump`），`keep-last=3`；`/var/lib/vz/dump` 中有该作业 12-16 至 12-18 的产物（CT107 每份约 3.8 GB）。作业注释称 PBS 副本来自 T7910 一侧，来源说对了，但不是同步：2026-12-19 核实（见 [Gitea 搬迁设计](../planning/2026-12-19-gitea-off-ct107.md) §2、§6.1），PBS 上没有 sync 作业和 remote，`686d6cc6` 的产物只留在 pve0 本地；PBS 上的 CT107、VM116 副本是 Home Assistant 的 T7910 引擎每个周期（间隔 3～7 天）用 `ha@pve!homeassistant` 按作业 `69f0f583`（`enabled 0`，存储 `pbs`）的 VMID 列表另做的一次 vzdump。所以“没有周期备份”只对其他来宾成立：CT107 和 VM116 有每日本地整机备份，外加 3～7 天一份的 PBS 副本。Gitea 已于 2026-12-19 从 CT107 搬到 LXC 119；119 已加进 `686d6cc6` 和 `69f0f583`，2026-12-21 用本地备份和 PBS 副本各做过一次隔离恢复演练（该设计 §8 第 6 步）。

Jenkins `IaC-Homelab-Pipeline` 已恢复启用，跟踪 `main`，未主动触发构建；HCP state serial104，完整 live refresh plan 全部 PVE 资源 NoOp。全部迁移收尾和用户豁免见[执行记录](https://github.com/blue126/IaC/blob/751f7b6da8c4bf92cfa62c8fc77f7c61626ce146/_bmad-output/plan-proxmox-consolidation-execution.md)。pve1 关机前后检查见[关机说明](../guides/proxmox-pve1-shutdown.md)。

#### 历史备份拓扑（2026-09-21 配置快照）

pve1承载Fileserver；原T7910 ESXi已退役，现为独立pve2并承载PBS。旧ESXi备份路径不再列为活动来源。业务计划在PVE/PBS管理，本次不更改。

```
┌──── M920Q / pve1（常开，PVE，10GbE）────────────────────────┐
│  VM 117 Proxmox Datacenter Manager（保留）                  │
│  原 Windows Server VM112 已于2026-09-21退役                 │
│  LXC 111 TurnKey Fileserver  192.168.1.111                  │
│   └─ mp0: nvme-lvm:vm-111-disk-0 → /srv/timemachine        │
│      900G / ext4；VG nvme-vg / thin pool data              │
│      rootfs: local-lvm:vm-111-disk-0（8G）                  │
└─────────────────────────────────────────────────────────────┘
      ▲ SMB              ▲ SMB (Agent)
   MacBook           Windows 物理机
   （旧 ESXi 备份来源已退役，历史恢复点不在本次清理范围）

┌──── pve2（原 T7910，Proxmox VE，独立节点，非集群成员）───────┐
│  vmbr0 192.168.1.52                                         │
│  VM 100 proxmox-backup-server  192.168.1.249:8007            │
│   └─ 两块 HITACHI 8TB SAS 直通给客机                          │
│      └─ 客机内 ZFS 池 tank（mirror，无 special vdev）        │
│         └─ datastore「backup」→ /mnt/datastore/tank          │
│  VM 101/102/103 网络实验虚机（手工管理，不在 IaC 内）        │
│  VM 250 pnetlab（计划：Terraform/Ansible 专用 appliance）    │
│  存储：mainpool 899G / local / local-lvm                     │
│  VMID250及IP .250已由操作者确认可用                         │
│        ▲                                                     │
└────────┼─────────────────────────────────────────────────────┘
         │ PBS Client（每日 00:00，snapshot + zstd）
   pve0 实测活动备份目标（2026-09-21）：100–109
```

> pve2 的 VMID 空间独立于集群：它的 VM 100 是 PBS，与 pve0 的 LXC 100
> `anki-sync-server` 无关。2026-08-07 的 pve2 退役记录是历史事件，
> 不能作为当前 T7910/pve2 的在线状态或集群成员证据。

此次读取的备份作业只覆盖 pve0 的100–109；不据此推断 pve1 是否另有任务。ESXi 已退役，不再用旧循环备份理由替代当前业务决策；pve1 的备份范围由操作者决定。

#### 备份职责划分（现行）

| 备份对象 | 机制 | 落点 | 频率 |
|---|---|---|---|
| pve0 的 VM/LXC | PBS 原生 | pve2 datastore `backup` | 00:00 作业当前禁用，成员见现行拓扑 |
| Mac | Time Machine over SMB | pve0 LXC111 的 `local-zfs:subvol-111-disk-0`（800GiB） | 按客户端计划 |
| Windows 物理机 | Veeam Agent 免费版 → SMB | Fileserver 已迁至 pve0；本次未验收该客户端计划 | 按 Agent 计划 |
| ESXi 虚机（已退役） | 历史 Veeam VBR CE（NBD） | 历史恢复点保留，不在本次清理范围 | 不再列为活动备份来源 |
| Linux 主机 | `proxmox-backup-client` | pve2 datastore `backup` | 按主机计划 |

保留策略：last 3 / daily 7 / weekly 4 / monthly 3。

> ⚠️ `verify-all` 仍指向旧 datastore `backup-storage`，schedule 为空，
> `ignore-verified=0`。需单独修正引用并决定周期计划；本次没有任务历史证据，
> 不能断言没有手动校验，也不把备份作业配置存在当成成功备份。

2026-09-21 现场作业成员为 **100–109**，模板9000未入列；109现为 `mcp-gateway`，不是2026-08-12退役的 `claude-agent`。过去曾因漏加VMID而没有备份的事故记录仍保留；今后由操作者在PVE/PBS维护备份范围，不再维护Ansible白名单。

#### 遗留限制与下一阶段

- **没有第二份副本**，3-2-1 未建立。这已由
  [D15](../architecture/backup-architecture-consolidation-spec.md) 转为**永久性设计选择**，不再是待办。
- **校验配置有残留**：`verify-all` 的 store 为旧名，且没有 schedule；运行历史、GC计划和恢复证据待核实。PBS端prune/verify目前不由role纳管。
- **PBS 的 ZFS 池重新住回客机内**（[D18](../architecture/backup-architecture-consolidation-spec.md)），宿主机 pve2 看不到这两块盘的 SMART 与池健康，统一存储监控需为其单列路径。

#### PBS 管理边界

2026-09-21 用户决定：备份作业、VMID选择、时间、保留策略以及 GC/verify 等计划属于业务配置，由 PVE/PBS 管理，不再由 Ansible 下发。`setup-pbs-backup.yml` 及其唯一使用的 `pbs-client` role 已退役，相关变量和配置入口已删除；不在别的 role 重建同一套自动化。

保留的 `pbs` role 负责服务配置、已有 ZFS 存储检查和 datastore 基础配置；`deploy-pbs.yml` 的 verify 仅核对服务/API/存储健康，不管理业务任务。现场 PVE 存储 `pbs` 使用 `root@pam`，本次不改变认证。

前文的任务时间、成员及保留值只是此次现场快照，不是 Ansible 期望状态。后续由操作者在 PVE/PBS 调整，并按需记录关键决策；文档记录不等于生产执行成功。

## 密码管理架构

详见 [Ansible Vault 架构设计文档](ansible-vault-architecture.md)。

### 快速概览

```
Ansible Vault (vault.yml) — 18 个加密密码
         │
         ├── Pattern A: Inventory 层间接引用
         │    ├── group_vars/tailscale.yml
         │    │    └── tailscale_auth_key: "{{ vault_tailscale_auth_key }}"
         │    └── host_vars/homepage.yml
         │         └── proxmox_api_password: "{{ vault_proxmox_api_password_homepage }}"
         │
         ├── Pattern B: Role Defaults 层间接引用
         │    ├── roles/caddy/defaults/main.yml
         │    │    └── cloudflare_api_token: "{{ vault_cloudflare_api_token }}"
         │    └── roles/pbs/defaults/main.yml
         │         └── pbs_root_password: "{{ vault_pbs_root_password }}"
         │
         └── Terraform 桥接 (scripts/get-secrets.sh)
              └── proxmox/secrets.auto.tfvars
                   ├── pm_password = "..."
                   ├── pm_api_token_id = "..."
                   └── pm_api_token_secret = "..."
```

## 部署工作流

### 新服务部署流程

```mermaid
graph TD
    A[定义需求] --> B[设计架构]
    B --> C[创建 Terraform 配置]
    C --> D[terraform plan]
    D --> E{检查计划}
    E -->|有问题| C
    E -->|正确| F[terraform apply]
    F --> G[创建 Ansible Role]
    G --> H[编写 Playbook + Verify]
    H --> I[ansible-playbook --check]
    I --> J{语法检查}
    J -->|失败| G
    J -->|通过| K[ansible-playbook deploy]
    K --> L[自动运行 verify tasks]
    L --> M{验证通过?}
    M -->|失败| N[调试 + 修复]
    N --> K
    M -->|成功| O[同步到 Netbox]
    O --> P[更新文档]
    P --> Q[提交代码]
```

### 典型部署命令序列

```bash
# 1. 准备环境
source .venv/bin/activate
./scripts/get-secrets.sh              # 同步 Vault 密码到 Terraform

# 2. 创建基础设施 (Terraform)
cd terraform/proxmox
terraform init
terraform validate
terraform plan                        # 预览变更
terraform apply                       # 执行变更
terraform output                      # 查看输出（IP 地址等）

# 3. 刷新 Ansible 动态清单
cd ../../ansible
../scripts/refresh-terraform-state.sh
ansible-inventory --list              # 验证主机清单

# 4. 部署服务 (Ansible)
ansible-playbook playbooks/deploy-netbox.yml --syntax-check
ansible-playbook playbooks/deploy-netbox.yml --check --diff
ansible-playbook playbooks/deploy-netbox.yml

# 5. 单独运行验证
ansible-playbook playbooks/deploy-netbox.yml --tags verify

# 6. 更新 Netbox (可选)
cd ../terraform/netbox-integration
terraform plan
terraform apply
```

### 故障排查流程

```bash
# Terraform 问题
terraform validate                    # 配置语法检查
terraform plan -detailed-exitcode     # 检查计划差异
terraform state list                  # 查看当前状态
terraform state show <resource>       # 查看资源详情

# Ansible 问题
ansible <host> -m ping                # 连接测试
ansible <host> -m setup               # 收集 facts
ansible-playbook <playbook> --check --diff  # 干跑
ansible-playbook <playbook> -vvv      # 调试输出
ansible <host> -m debug -a "var=<variable>"  # 变量解析

# 服务问题
ssh <host>
sudo systemctl status <service>       # systemd 服务
sudo journalctl -u <service> -n 50    # 查看日志
docker compose logs -f                # Docker 容器日志
docker ps --filter health=healthy     # 健康检查
ss -tlnp | grep <port>                # 端口监听
```

## 技术栈总览

### 核心技术

| 分类 | 技术 | 版本 | 用途 |
|------|------|------|------|
| **IaC 编排** | Terraform | 1.14+ | 基础设施即代码 |
| **配置管理** | Ansible | 2.16+ | 自动化配置 |
| **虚拟化** | Proxmox VE | 8.x | 主要虚拟化平台 |
| **历史虚拟化（已退役）** | VMware ESXi | 8.0.3 | T7910 已改为独立 pve2 |
| **容器化** | Docker + Compose | 27.x | 应用容器化 |
| **VPN** | Tailscale | latest | 安全远程访问 |
| **反向代理** | Caddy | 2.x | HTTPS + 自动 SSL |
| **备份** | Proxmox Backup Server | 3.x | VM/LXC 备份 |
| **IPAM/DCIM** | Netbox | 4.1.x | 网络管理 |

### 开发环境

```
macOS 宿主（每个 checkout / 任务 worktree 独立）
├── scripts/setup-dev-env.sh → uv 构建 .venv（requirements.txt）
├── ansible/collections（ansible/requirements.yml 固定版本）
├── Terraform（宿主安装）
└── SSH agent（私钥不进入仓库工作区）
```

**启动入口**：完整的宿主工具链、worktree 与 OCI 预检规则见
[README 宿主开发环境](../../README.md#1-宿主开发环境)。

```bash
./scripts/setup-dev-env.sh && source .venv/bin/activate
```

### Terraform Providers

| Provider | Source | Version | 用途 |
|----------|--------|---------|------|
| **Proxmox** | `bpg/proxmox` | 0.118.1 | Proxmox VE 资源管理 |
| **Ansible** | `ansible/ansible` | ~> 1.3.0 | 动态清单集成 |
| **Netbox** | `e-breuninger/netbox` | 3.10.0 | IPAM/DCIM 数据推送 |
| **vSphere** | `vmware/vsphere` | latest | ESXi 管理 |
| **OCI** | `oracle/oci` | latest | Oracle Cloud |

### Ansible Collections

```yaml
# ansible/requirements.yml
collections:
  - name: community.general
    version: ">=3.0.0"
  - name: ansible.posix
    version: ">=1.0.0"
```

## 安全架构

### 访问控制

| 层次 | 认证方式 | 授权机制 |
|------|----------|----------|
| **Proxmox VE** | API Token (root@pam!terraform) | Role-based ACL |
| **ESXi（历史／已退役）** | 历史 Username/Password | 本次未修改旧凭据 |
| **Ansible** | SSH Key | sudo / become |
| **Tailscale** | Auth Key | ACL Tags |
| **Netbox** | API Token | Object Permissions |

### 密码存储策略

```
生产密码
    ↓
Ansible Vault (AES256 加密)
    ↓
版本控制 (Git)
    ↓
自动解密 (.vault_pass - gitignored)
    ↓
Terraform/Ansible 消费
```

**永不提交**:
- `.vault_pass` — Vault 解密密码
- `*.auto.tfvars` — Terraform 密码文件
- `*.tfstate` — Terraform 状态文件（包含敏感数据）

### 网络隔离

| 网络 | 访问控制 | 用途 |
|------|----------|------|
| **Management (vmbr0)** | 物理隔离 | Proxmox 管理接口 |
| **VM/LXC (vmbr1)** | 防火墙规则 | 虚拟机互联 |
| **Tailscale VPN** | ACL 策略 | 安全远程访问 |

## 监控与可观测性（规划中）

### 未来计划

```
Prometheus (metrics)
    ↑
    ├── Node Exporter (主机指标)
    ├── cAdvisor (容器指标)
    ├── Proxmox Exporter (虚拟化指标)
    └── Blackbox Exporter (端点健康)
    
Grafana (可视化)
    ├── Infrastructure Dashboard
    ├── Service Health Dashboard
    └── Backup Status Dashboard

Loki (日志聚合)
    ├── systemd-journal
    ├── Docker logs
    └── Proxmox logs
```

### 当前验证机制

所有服务包含内置健康检查：

```yaml
- wait_for: port={{ service_port }}    # 端口监听
- uri: url=http://localhost:{{ port }} # HTTP 响应
- systemd: name={{ service }}          # 服务状态
- docker ps --filter health=healthy   # 容器健康
```

## 性能与扩展性

### 当前容量

| 资源类型 | 当前使用 | 最大容量 | 利用率 |
|----------|----------|----------|--------|
| **VMs** | ~8 | ~50 | 16% |
| **LXCs** | ~3 | ~100 | 3% |
| **vCPU** | ~20 | ~64 | 31% |
| **RAM** | ~32GB | ~128GB | 25% |
| **Storage** | ~200GB | ~2TB | 10% |

### 扩展策略

**水平扩展**:
- ✅ 添加新 Proxmox 节点到集群
- ✅ 在新节点上部署 VM/LXC
- ✅ Ansible 组自动包含新主机

**垂直扩展**:
- ✅ 增加单个 VM 的 CPU/RAM（需 Terraform 变更）
- ✅ 扩展磁盘空间（Proxmox Web UI）

**服务扩展**:
- 新服务遵循 per-service `.tf` 文件模式
- Role-based 设计支持快速复制和定制

## 灾难恢复计划

### 备份策略

| 数据类型 | 备份频率 | 保留策略 | 存储位置 |
|----------|----------|----------|----------|
| **VM/LXC** | 每日 | 7 daily, 4 weekly, 6 monthly | PBS (ZFS) |
| **IaC 代码** | 实时 | Git 历史 | GitHub |
| **Terraform 状态** | 实时 | 版本化 | HCP Cloud |
| **Ansible Vault** | 实时 | Git 历史 | GitHub (加密) |
| **应用数据** | 每日 | 服务相关 | PBS 或应用内置 |

### 恢复流程

**完全重建**:
```bash
# 1. 恢复代码
git clone <repo>
cd IaC

# 2. 恢复 Vault 密码
echo "<password>" > ansible/.vault_pass

# 3. 重建基础设施
cd terraform/proxmox
terraform init
terraform plan    # 检查差异
terraform apply   # 重建所有 VM/LXC

# 4. 恢复配置
cd ../../ansible
ansible-playbook playbooks/site.yml

# 5. 从 PBS 恢复数据
# 通过 Proxmox Web UI 或 CLI 恢复备份
```

**单服务恢复**:
```bash
# 1. 从 PBS 恢复 VM
pct restore <vmid> /path/to/backup

# 2. 重新运行配置
ansible-playbook playbooks/deploy-<service>.yml
```

## 已知限制与技术债

### 当前限制

| 限制 | 影响 | 计划 |
|------|------|------|
| **Netbox 单向推送** | 无法从 Netbox 拉取配置 | 未来支持受控读取 |
| **手动清单刷新** | 需手动运行 refresh-terraform-state.sh | 自动化 webhook |
| **无集中日志** | 日志分散在各服务 | 部署 Loki |
| **无集中监控** | 依赖内置健康检查 | 部署 Prometheus |
| **LXC 模板手动更新** | 需手动下载新模板 | Packer 自动化 |

### 技术债

1. **Terraform 模块版本化** — 模块使用本地路径，未发布到 Registry
2. **Ansible Role 测试** — 缺少 Molecule 测试框架
3. **文档一致性** — 部分文档滞后于代码更新
4. **变量命名一致性** — 部分旧代码未遵循新命名规范

## 未来路线图

### 短期（1-3 个月）

- [ ] 完善 Netbox 双向同步（受控 pull）
- [ ] 部署 Prometheus + Grafana 监控
- [ ] 自动化 LXC 模板构建（Packer）
- [ ] CI/CD 流水线集成（GitHub Actions）

### 中期（3-6 个月）

- [ ] 多节点 Proxmox 集群部署
- [ ] PBS 异地复制配置
- [ ] Cloudflared Tunnel 公网暴露
- [ ] 基于 Ansible AWX 的 Web UI

### 长期（6-12 个月）

- [ ] Kubernetes 集群部署（替换部分 Docker Compose）
- [ ] GitOps 工作流（ArgoCD）
- [ ] 自动化容量规划
- [ ] 完整的灾难恢复演练自动化

## 参考文档

### 内部文档

- [README.md](../../README.md) — 项目概览
- [AGENTS.md](../../AGENTS.md) — AI Agent 指令
- [Ansible Vault 架构](ansible-vault-architecture.md)
- [Ansible 模式和最佳实践](../guides/ansible-patterns-and-best-practices.md)
- [Terraform Proxmox 完整指南](../guides/terraform-proxmox-complete-guide.md)
- [快速参考](../guides/QUICK-REFERENCE.md)

### 外部资源

- [Proxmox VE 文档](https://pve.proxmox.com/wiki/Main_Page)
- [Terraform Proxmox Provider (bpg)](https://registry.terraform.io/providers/bpg/proxmox/latest/docs)
- [Ansible 官方文档](https://docs.ansible.com/)
- [Netbox 文档](https://docs.netbox.dev/)
- [Tailscale 文档](https://tailscale.com/kb/)

## 变更历史

| 日期 | 版本 | 变更内容 | 作者 |
|------|------|----------|------|
| 2026-02-05 | 1.0 | 初始版本 - 完整系统架构文档 | AI Agent |
| 2026-10-02 | 1.1 | 增补 N100 QDevice 的 1/1 + 1 仲裁、启动/权限和验证边界；对账 HAOS VM114 与 CT114 退役，保留备份与 IaC 管理边界 | AI Agent |
| 2026-10-09 | 1.2 | 增补 N100 网关上 Hindsight 共享记忆服务（服务清单、管理边界）；Mac 上两个记忆库已复制到网关，Claude Code/Codex/CodeBuddy 已切换到网关，Mac 旧 daemon 与控制中心已停用，重排模型已针对 N100 调优；网页控制台（19077）已在局域网开放且无登录；Hermes 插件接入仍未完成，备份由运维方另行规划，详见 [Hindsight 架构](hindsight-memory-architecture.md) | AI Agent |
| 2026-10-10 | 1.3 | Hindsight 由网关搬到 pve1 的 LXC 118（`192.168.1.118`，非特权、Docker host 网络）；LLM 改用本机自己的 Codex 登录，重排恢复默认模型；客户端已切换到新地址，网关上的旧部署已停止、保留作回退；网页控制台无登录且目前后端 502；Hermes 插件接入仍未完成，备份由运维方另行规划，详见 [Hindsight 架构](hindsight-memory-architecture.md) | AI Agent |
| 2026-10-10 | 1.4 | Hindsight 旧部署已由用户在网关上删除；控制台后端地址修好（`/api/banks` 返回 200，仍无登录）；加日志轮转、`HF_HUB_OFFLINE=1` 和持久模型缓存；记录下午万兆交换机故障及网关 `eth2` 链路观察，详见 [Hindsight 架构](hindsight-memory-architecture.md) | AI Agent |
| 2026-10-10 | 1.5 | Hermes 接入 Hindsight：Mac 开发类 profile 只读当前项目库（插件本地补丁），default 两机共用 `hermes-agent::default`，advisor、网关 homelab-admin 读写；LXC 118 调到 6 核，详见 [Hindsight 架构](hindsight-memory-architecture.md) | AI Agent |
| 2026-10-14 | 1.6 | Hindsight：网关 Hermes 的 homelab-admin 改为写自己的运维库 `hermes-agent::homelab-admin`、IaC 项目库只读；新 profile telos 用自己的库 `hermes-agent::telos`；llm-ops 加入试用项目，并补充“给新项目启用”的步骤，详见 [Hindsight 架构](hindsight-memory-architecture.md) | AI Agent |

---

**维护说明**: 本文档应随架构演进持续更新。重大变更需更新变更历史和相关章节。
