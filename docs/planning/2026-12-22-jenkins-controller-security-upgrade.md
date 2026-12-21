# Jenkins controller（CT107）安全升级

**日期**：2026-12-22
**依据**：[`2026-12-21-gitea-migration-p0-advisories.md`](./2026-12-21-gitea-migration-p0-advisories.md) §4、§6 第 1 项
**流程**：[`ci-only-execution-architecture.md`](../architecture/ci-only-execution-architecture.md) AD-11（quiet-down → 已验证的备份 → 修改 → 验证 → 恢复）
**性质**：本 PR 只改代码。合并不授权现场升级；现场执行要用户另行明确同意，执行后按 AD-9 格式在 `docs/deployment/` 记录。

## 1. 升级内容

核心和插件的 pin 都在 `ci/toolchain-bom.yml` 的 `jenkins.security_upgrade`。源版本是 2026-12-22 在 CT107 上只读读到的（`dpkg-query`、各插件 `MANIFEST.MF`）；目标版本是 2.580.3 更新中心（生成时间 2026-12-21T13:16:00Z）里的最新版。

| 组件 | 现场 | 目标 | 公告 |
| --- | --- | --- | --- |
| Jenkins 核心 | 2.568.3 | **2.580.3**（当前最新 LTS，2.580.2 起修复） | [2026-10-28](https://www.jenkins.io/security/advisory/2026-10-28/) |
| `email-ext` | 2038.v7b_8817a_499d9 | 2096.vb_ed60b_4f19a_5 | [2026-12-09](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3817) SECURITY-3817、3818、3819、4142、4149 |
| `generic-webhook-trigger` | 2.4.1 | 2.5.2 | [2026-12-09](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-4067) SECURITY-4067 |
| `git` | 5.10.1 | 5.11.1 | [2026-12-09](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3675) SECURITY-3675、3680 |
| `git-client` | 6.6.1 | 6.7.3 | [2026-12-09](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3807) SECURITY-3807、4266 |
| `github-branch-source` | 1983.vfa_27ed961853 | 1989.v8b_98b_d4859b_7 | [2026-12-09](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3876) SECURITY-3876 |
| `gradle` | 2.20.1253.vc116f0763a_eb_ | 2.22.1283.v53b_41fe4cb_d9 | [2026-11-25](https://www.jenkins.io/security/advisory/2026-11-25/#SECURITY-4075) SECURITY-4075 |
| `mcp-server` | 0.188.v42d9a_0194886 | 0.245.v64e23a_245de3 | [2026-12-09](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3906) SECURITY-3906 |
| `pipeline-input-step` | 540.v14b_100d754dd | 569.v0f8e151653c2 | [2026-12-09](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3715) SECURITY-3715 |
| `script-security` | 1429.v0810f1b_530f5 | 1436.1438.v3dc5ef7d16f2 | [2026-11-25](https://www.jenkins.io/security/advisory/2026-11-25/#SECURITY-4278) SECURITY-4278 |
| `workflow-cps` | 4370.v49a_6937566b_6 | 4408.vea_33348fc2a_f | [2026-11-25](https://www.jenkins.io/security/advisory/2026-11-25/#SECURITY-4152) SECURITY-4152 |
| `workflow-scm-step` | 466.va_d69e602552b_ | 487.v41313a_96b_65d | 无公告；`workflow-cps` 4408 要求 ≥ 487 |
| `configuration-as-code`（只改 BOM） | 未安装 | 2158.v19094c26f825 | [2026-11-25](https://www.jenkins.io/security/advisory/2026-11-25/#SECURITY-4429) SECURITY-4429（受影响到 2147） |

依赖和兼容性（用更新中心的 `plugin-versions.json` 逐个核对）：

- 升级后 CT107 上 108 个插件的依赖全部满足；除上表外没有别的插件要跟着升。10 个修复插件里只有 `workflow-cps` 4408 抬高了一个依赖（`workflow-scm-step`）。
- 表中所有目标版本要求的核心都不高于 2.568.3，所以插件和核心先后换都能加载。
- 2.580.1 起 WAR 不再内置 9 个 detached 插件（bouncycastle-api、command-launcher、jdk-tool、jaxb、trilead-api、sshd、javax-activation-api、javax-mail-api、instance-identity）。CT107 上它们都已单独安装，不受影响（[升级指南](https://www.jenkins.io/doc/upgrade-guide/2.580/)；2.580.2、2.580.3 无升级说明）。
- 用 2.580.3 更新中心的 `warnings` 核对：升级后核心和 108 个插件都不在任何公告范围内。
- 其余 97 个插件保持原版本。`gitea` 273 没有公告，按 P0-2 §5 留到以后再升。

`configuration-as-code`：CT107 上**没有安装**，JCasC 也没有在用。`managed_plugins` 只在打开 `jenkins_manage_casc` 门禁后才由 `config-write.yml` 安装，现场从未执行过（CT107 上没有 `/var/lib/jenkins-recovery`、`/var/lib/jenkins/casc`）。所以这里只把 BOM 的 pin 从受影响的 2117 换成 2158，现场升级不装它。选 2158 而不是最新的 2160，是因为 2159 起要求核心 2.580.1，而且要同时抬高 `managed_plugins` 里 6 个依赖的 pin；2158 用现有 pin 就够。

## 2. 制品校验

| 制品 | 校验 |
| --- | --- |
| 12 个插件（含 `configuration-as-code`） | 2026-12-22 从 `updates.jenkins.io` 重新下载，`sha256` 与更新中心 `plugin-versions.json` 的值一致 |
| `jenkins_2.580.3_all.deb` | 从 `pkg.jenkins.io/debian-stable` 下载，`sha256` 为 `069e18c6…578a`，与 apt `Packages` 索引一致；`Packages` 的哈希与 `Release` 一致；`Release.gpg` 用 CT107 上 apt 信任的 `/usr/share/keyrings/jenkins-keyring.gpg` 验证通过（key `5E386EAD…14ABFC68`） |
| `jenkins_2.568.3_all.deb`（回滚用） | 重新下载，`sha256` 与 BOM `core.upgrade_path` 里已有的值和同一 `Packages` 索引一致 |

## 3. 代码

- `ansible/playbooks/upgrade-jenkins-security.yml`：只能从 Mac 运行。文件名不是 `deploy-*`，Jenkins 主线的改动匹配不会选中它。
- `ansible/roles/jenkins/tasks/security-upgrade.yml` 的顺序：
  1. 只读检查：平台是 Debian bookworm x86_64；核心是源版本或目标版本；每个插件是源版本或目标版本，否则按漂移拒绝。打印升级计划。
  2. `--check` 到此结束；现场已经是目标版本时也到此结束（可重复运行）。
  3. 门禁：`jenkins_security_upgrade_authorized=true`、授权编号、`JENKINS_HOME` 归档的路径和 SHA-256；Jenkins 必须已停止，归档的修改时间必须晚于停止时间，SHA-256 必须一致。同一授权编号不能用第二次。
  4. 下载并按 BOM 校验 sha256，备份要替换的 11 个插件文件到 `/var/lib/jenkins-security-upgrade/<授权编号>/plugin-backup`。
  5. 换插件（先拷到临时名再 `mv`），装 2.580.3 deb，启动，验证。
  6. 第 5 步任何一步失败：停 Jenkins，放回原插件，装回 2.568.3，启动，然后报错退出。
- `security-upgrade-verify.yml`（也是 playbook 的 Verify play）：核心版本、`X-Jenkins` 响应头、服务状态、本次启动以来日志里没有 `Failed Loading plugin`、11 个插件的文件哈希等于目标且没被禁用、`iac-deploy`/`iac-apps` 节点定义还在。
- `deploy-jenkins.yml` 的 Verify 新增“核心版本与 BOM 一致”。合并后、现场升级前，这一项会失败，这是预期的：它说明现场还没升级。
- 测试：`tests/ci/jenkins-role-fixture-test.py` 新增 `SecurityUpgradeTests`，检查 BOM 契约（核心和插件 pin、公告链接、与 `pipeline_plugins` 的同名 pin 一致、`configuration-as-code` 不在 SECURITY-4429 范围内），并用假的 `dpkg-query`/`systemctl` 离线运行真实任务文件，覆盖 dry run、已升级、未授权、插件或核心漂移、缺插件、归档哈希错误、Jenkins 未停、归档早于停止这些情况，确认被拒时没有任何写入。

## 4. Dry run（2026-12-22，CT107）

- `upgrade-jenkins-security.yml --check --diff --skip-tags verify`：rc=0，`changed=0`。计划为核心 2.568.3 → 2.580.3，上表 11 个插件全部从源版本换到目标版本，没有漂移。
- `deploy-jenkins.yml --check --diff`：Deploy play `changed=0`；Verify 在新加的核心断言处失败（现场 2.568.3，BOM 2.580.3），符合预期。

## 5. 现场步骤（需用户另行同意）

时间约 20 分钟，Jenkins 停机约 5～10 分钟。命令都从 Mac 发出，CT107 上的命令经 `ssh root@192.168.1.107`。

| # | 动作 | 通过标准 |
| --- | --- | --- |
| 0 | PR 合并；在 Mac 上用含合并结果的 checkout 运行；`refresh-terraform-state.sh proxmox`；记录 CT110 两个 agent 在线 | `upgrade-jenkins-security.yml --check` 计划与 §4 相同 |
| 1 | Jenkins quiet-down（网页 Manage Jenkins → Prepare for Shutdown）。等所有执行器空闲；停在审批 `input` 的构建按 2026-12-19 的做法中止 | 网页显示没有正在运行的构建；CT110 上两个 agent 没有子进程在跑构建 |
| 2 | （建议）在 pve0 上对 CT107 做一次整机 vzdump，作为第二层回退 | vzdump 任务 OK |
| 3 | CT107：`systemctl stop jenkins`；`tar -C / -czf /root/jenkins-backup-20261222-security-upgrade/jenkins-home.tar.gz var/lib/jenkins etc/systemd/system/jenkins.service.d`；`sha256sum` 写入同目录 `.sha256` | `systemctl is-active jenkins` 为 `inactive` |
| 4 | 验证备份：`sha256sum -c`；`tar -C / --compare -zf …`（Jenkins 停着，应无差异）；`tar -tzf` 能完整列出 | 三项都通过 |
| 5 | Mac：`ansible-playbook playbooks/upgrade-jenkins-security.yml --vault-password-file <主 checkout>/ansible/.vault_pass -e jenkins_security_upgrade_authorized=true -e jenkins_security_upgrade_authorization_id=<编号> -e jenkins_security_upgrade_backup_path=<归档路径> -e jenkins_security_upgrade_backup_sha256=<哈希>` | rc=0；Verify play 通过 |
| 6 | 验证：Manage Jenkins 没有插件加载失败或安全警告；`/manage/pluginManager/installed` 里 11 个插件是目标版本；`jenkins-agent@iac-deploy`、`jenkins-agent@iac-apps` 重新连上（CT110 `journalctl -u jenkins-agent@*` 有 `Connected`，网页节点在线）；`IaC-Homelab-Pipeline`、`n8n-rental`、`Webhook-Router` 页面能打开、配置能读、没有 “old data” 警告；`deploy-jenkins.yml --tags verify` 通过 | 全部通过 |
| 7 | 恢复：确认不在 quiet-down（重启后 quiet-down 不保留）；重建一次 `main`，看到它跑到 Terraform 审批前 | 构建正常 |
| 8 | 按 AD-9 写 `docs/deployment/2026-12-22-jenkins-security-upgrade.md` | — |

插件升级对现有作业的影响：`pipeline-input-step` 是主线两次审批用的；`generic-webhook-trigger` 是 `n8n-rental` 和 NetBox 路由的触发器。第 7 步覆盖审批，GWT 的触发在下一次正常的 n8n-rental 推送时确认（Webhook-Router 不变更任何东西，也可以用 `scripts/jenkins/test-webhook-router.sh` 发一次测试负载）。

## 6. 回滚

1. playbook 自己失败：它已自动放回原插件、装回 2.568.3 并启动。确认 `X-Jenkins: 2.568.3`、作业能打开即可。
2. 升级完成但第 6 步发现问题：停 Jenkins；`rm -rf /var/lib/jenkins`，从第 3 步的归档解开（`tar -C / -xzf …`）；`apt install --allow-downgrades` 装回 2.568.3（CT107 上 `/var/lib/jenkins-security-upgrade/<编号>/downloads` 已被清理，重新按 BOM 的 url 下载并核对 sha256）；启动，确认 `X-Jenkins: 2.568.3`。这个归档满足 AD-11：版本组合与回退目标一致，且拍下后生产没有写入（升级窗口内的构建记录会丢，AD-11 已接受）。
3. 以上都不行：用第 2 步的 vzdump 整机恢复 CT107（AD-11 允许）。该备份不含 Gitea（Gitea 已在 2026-12-19 迁出），无需额外清理。

## 7. 与其他工作的关系

- iac-validate 接入 controller 的会话要改 jenkins role 和 `jenkins_casc_nodes`，它的现场部署排在本次升级之后。它若走 `jenkins_manage_casc` 路径，`config.yml` 要求核心与 BOM 一致，也就是要先完成本次升级。
- P1 演练前按 P0-2 §6 第 3 项再核查一次公告。
