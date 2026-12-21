# Gitea 主库迁移 P0-2：Gitea 与 Jenkins 安全公告核查

**日期**：2026-12-21
**上位设计**：[`2026-12-18-iac-gitea-primary-migration.md`](./2026-12-18-iac-gitea-primary-migration.md) §7 P0 第 2 步
**性质**：只读核查记录。本文不授权任何现场改动；Jenkins controller、插件和 Gitea 的升级都要按 `AGENTS.md` 单独授权。

## 1. 结论

- **Gitea 28.5.0（LXC 119）**：28.5.0 是当前最新版本。上游公开的安全公告里，只有一条影响 28.5.0、且没有修复版本（GHSA-66m4-5jjr-2rg5，中危）。它的前提是撤销协作者权限，本实例没有其他协作者，影响很小，记为已知风险。另有一条（GHSA-rqhx-647v-wx32）的元数据不完整，见 §3。
- **Jenkins 不干净**：controller 核心 2.568.3 受 2026-10-28 公告影响，CT107 上有 10 个已装插件存在已有修复版本的公告（§4）。这些都要靠升级 controller 和插件解决，不能只改代码。建议把“controller 安全升级”列为 P1 演练前的前提，作为单独的 controller 变更走 AD-11 流程并单独授权。
- **新插件 pin**：PR-A 要用的 Gitea、Generic Webhook Trigger、Remote Jenkinsfile Provider（`remote-file`）、Copy Artifact 四个插件已 pin 进 `ci/toolchain-bom.yml` 的 `jenkins.pipeline_plugins`（§5）。其中 Generic Webhook Trigger 在 CT107 上装的 2.4.1 有公告，所以 pin 的是修复后的 2.5.2，现场要升级才能与 BOM 一致。

## 2. 核查方法和来源

| 对象 | 来源 | 时间 |
| --- | --- | --- |
| Gitea 现网版本 | `GET http://192.168.1.119:3000/api/v1/version` 返回 `28.5.0` | 2026-12-21 |
| Gitea 最新版本 | `gh release list -R go-gitea/gitea`：`v28.5.0`（2026-12-17）是 Latest | 2026-12-21 |
| Gitea 安全公告 | GitHub `go-gitea/gitea` 仓库的 security advisories（`gh api repos/go-gitea/gitea/security-advisories`，共 218 条），逐条按受影响版本范围判断是否包含 28.5.0 | 2026-12-21 |
| Jenkins 公告 | Jenkins 更新中心 `https://updates.jenkins.io/update-center.actual.json?version=2.568.3` 的 `warnings` 字段（生成时间 2026-12-21T12:28:45Z）。每条 warning 对应 `https://www.jenkins.io/security/advisory/` 下的官方公告，下表给出链接 | 2026-12-21 |
| CT107 上装的插件 | 在 CT107 上只读读取 `/var/lib/jenkins/plugins/*.jpi` 的 `MANIFEST.MF`（108 个插件），`dpkg-query -W jenkins` 返回 `2.568.3` | 2026-12-21 |
| BOM 里的插件 | `ci/toolchain-bom.yml` 的 `managed_plugins`、`plugin_upgrade.core_managed_detached`、`plugin_upgrade.lock`、`pipeline_plugins` | 本分支 |
| 新插件的 sha256 | 更新中心 `https://updates.jenkins.io/current/plugin-versions.json`；Gitea 插件 273 另与 CT107 上已装文件的 `sha256sum` 核对一致 | 2026-12-21 |

## 3. Gitea 28.5.0

28.5.0 修复了 2026-12-18 公布的一批公告（包括 GHSA-8g5w-8wjf-8gmg：push mirror 的 LFS hook 被覆盖导致 RCE，P2 要用 push mirror，这一条已修复）。受影响范围包含 28.5.0 的只有下面两条；其余写着 `>= 1.x` 却没有上限的条目，都已在 1.26.3～1.27.3 修复，早于 28.x。

| 公告 | 等级 | 内容 | 受影响 / 修复 | 对本迁移的影响 |
| --- | --- | --- | --- | --- |
| [GHSA-66m4-5jjr-2rg5](https://github.com/go-gitea/gitea/security/advisories/GHSA-66m4-5jjr-2rg5) | 中 | 协作者被移除后，他建的 webhook 仍会继续触发 | `<= 28.5.0`，无修复版本 | 本实例只有管理员和机器人账号，没有要撤销的协作者。将来若撤销 `jenkins-ci` 或 `oink-bot` 的权限，要顺手检查并删除它们建的 webhook |
| [GHSA-rqhx-647v-wx32](https://github.com/go-gitea/gitea/security/advisories/GHSA-rqhx-647v-wx32) | 中 | 仓库迁移跟随 HTTP 重定向导致 SSRF | `code.gitea.io/gitea <= 1.26.2` 修复于 1.26.3；同一公告里 `gitea.dev >= 1.27.1` 一项没有填修复版本 | 元数据不完整，无法确认 28.5.0 是否受影响。P1/P2 只由管理员从 `github.com` 导入，来源可信；P2 完成后不再用迁移功能 |

## 4. Jenkins

### 4.1 核心

| 版本 | 公告 | 修复 |
| --- | --- | --- |
| 2.568.3（CT107 和 BOM） | [2026-10-28](https://www.jenkins.io/security/advisory/2026-10-28/)：多个漏洞，影响 2.587 及更早、LTS 2.580.1 及更早 | LTS 2.580.2 起；更新中心当前 LTS 是 2.580.3 |

### 4.2 CT107 上已装、有公告的插件

| 插件 | 已装版本 | 公告 | 修复版本起点 / 当前最新 |
| --- | --- | --- | --- |
| `email-ext` | 2038.v7b_8817a_499d9 | [SECURITY-3817、3818、3819、4142、4149](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3817)（2026-12-09） | 最新 2096.vb_ed60b_4f19a_5 不受影响 |
| `generic-webhook-trigger` | 2.4.1 | [SECURITY-4067](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-4067) 拒绝服务 | 2.4.3 之后；最新 2.5.2 |
| `git` | 5.10.1 | [SECURITY-3675](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3675)、[SECURITY-3680](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3680)：可以从 controller 文件系统 checkout | 5.11.0；最新 5.11.1 |
| `git-client` | 6.6.1 | [SECURITY-3807](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3807)（凭据泄给 LFS 服务器）、[SECURITY-4266](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-4266)（OS 命令注入） | 6.7.1 之后；最新 6.7.3 |
| `github-branch-source` | 1983.vfa_27ed961853 | [SECURITY-3876](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3876) fork PR 信任策略错误 | 1988 之后；最新 1989.v8b_98b_d4859b_7。P2 后卸载 |
| `gradle` | 2.20.1253.vc116f0763a_eb_ | [SECURITY-4075](https://www.jenkins.io/security/advisory/2026-11-25/#SECURITY-4075) XXE | 最新 2.22.1283.v53b_41fe4cb_d9。不在 BOM 里，没有流水线使用，可以考虑卸载 |
| `mcp-server` | 0.188.v42d9a_0194886 | [SECURITY-3906](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3906) 缺少权限检查 | 最新 0.245.v64e23a_245de3。不在 BOM 里 |
| `pipeline-input-step` | 540.v14b_100d754dd | [SECURITY-3715](https://www.jenkins.io/security/advisory/2026-12-09/#SECURITY-3715) 缺少权限检查 | 568 之后；最新 569.v0f8e151653c2。主线的两次人工审批就用这个插件 |
| `script-security` | 1429.v0810f1b_530f5 | [SECURITY-4278](https://www.jenkins.io/security/advisory/2026-11-25/#SECURITY-4278) 沙箱绕过 | 1436 之后；最新 1436.1438.v3dc5ef7d16f2 |
| `workflow-cps` | 4370.v49a_6937566b_6 | [SECURITY-4152](https://www.jenkins.io/security/advisory/2026-11-25/#SECURITY-4152) 沙箱绕过 | 4403 之后；最新 4408.vea_33348fc2a_f |

`gitea` 273.vb_78d13f6d9a_d 和其余 97 个已装插件没有命中任何 warning。

### 4.3 BOM 与现场不一致的地方

`plugin_upgrade.lock` 记录的是 2.541.1 升级时的版本，BOM 里已有注释说明之后升级过的插件不回填，所以它比现场旧：`script-security` 1412、`pipeline-groovy-lib` 798、`ldap` 807 在 lock 里命中更早的公告，但现场分别已是 1429、806、825（`ldap` 825 和 `pipeline-groovy-lib` 806 不受影响）。`managed_plugins` 里的 `configuration-as-code` 2117 命中 [SECURITY-4429](https://www.jenkins.io/security/advisory/2026-11-25/#SECURITY-4429)（任意文件读取），修复从 2147 起，最新 2158.v19094c26f825。

`pipeline_plugins` 里 `git` 5.10.1、`pipeline-input-step` 540 与现场一致，二者都在 §4.2 里。

本 PR 不改这些已有 pin：`managed_plugins` 由 `deploy-jenkins.yml` 安装，改 pin 就是改 controller；其余 pin 与现场一致才有意义。它们和 §4.1、§4.2 一起，在 controller 安全升级时一次改好。

## 5. 新插件 pin

| 插件 | pin 的版本 | 现场 | sha256 来源 | 说明 |
| --- | --- | --- | --- | --- |
| `gitea` | 273.vb_78d13f6d9a_d | 已装同一版本 | 更新中心，与 CT107 上文件的 `sha256sum` 一致 | 无公告。最新是 288，要求核心 2.528.3，可以随 controller 升级一起升 |
| `generic-webhook-trigger` | 2.5.2 | 装的是 2.4.1（有公告） | 更新中心 | n8n-rental 和 NetBox 路由现在就在用它，升级时要回归这两条触发 |
| `remote-file`（Remote Jenkinsfile Provider） | 1.24 | 未装 | 更新中心 | 无公告、未弃用；最后一次发布是 2023-09，要求核心 2.361.4 |
| `copyartifact` | 805.v9d1393350780 | 未装 | 更新中心 | 无公告；带 `adopt-this-plugin` 标签（在找维护者），要求核心 2.541.3 |

这些 pin 只是记录，`jenkins.pipeline_plugins` 不由任何 playbook 安装；`tests/ci/jenkins-peer-pipeline-test.py` 用它检查流水线用到的插件都有 pin。依赖插件（`branch-api`、`workflow-multibranch` 等）已在现场，不另外 pin。

## 6. 后续

1. controller 安全升级（核心到 LTS 2.580.3，§4.2 的插件和 `configuration-as-code` 升到最新，`generic-webhook-trigger` 升到 2.5.2）：单独设计、单独授权，按 AD-11 先 quiet-down、做经过验证的备份。建议在 P1 演练前完成。设计和步骤见 [`2026-12-22-jenkins-controller-security-upgrade.md`](./2026-12-22-jenkins-controller-security-upgrade.md)。
2. Gitea：跟进 GHSA-66m4-5jjr-2rg5 的修复版本；有新版本时按 `deploy-gitea.yml` 升级。
3. P1 演练前再按同样方法核查一次，因为公告会继续发布。
