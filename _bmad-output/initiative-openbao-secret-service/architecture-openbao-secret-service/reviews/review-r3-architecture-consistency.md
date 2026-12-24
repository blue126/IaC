# 第三轮评审：一致性对抗评审

> 目标版本：`main` 的 `b3582cb8`，spine SHA-256 `86e970c8…`。日期：2026-12-24。
> 评审者：CodeBuddy（经 PAL clink，由用户指定），配置模型和返回的用量记录均为 `deepseek-v4-pro`，退出码 0，无权限拒绝。
> 分隔线以下是评审原文，逐字保存。各条是否成立见 [review-r3-triage.md](review-r3-triage.md)。

---

## Gate verdict

**Reject** — 脊柱的恢复与可用性不变量（AD-1/AD-2 的核心目的）在 AD 内部与 AD 之间不一致，存在 2 个 critical、2 个 high 漏洞，必须先补/收紧 AD 才能往下拆 epic。

---

## 漏洞（按严重度排序）

### F1 — critical — AD-3 / AD-5 / AD-12 / AD-2

**两个单元**：`server`（seal 轮换）vs `backup-alerting`（快照保留）+ `recovery-drills`（用旧快照恢复）。

**各自如何"字面合规"却相撞**：
- `server` 照 AD-3 轮换：用 `previous_key*`，AD-5 的 Vault 与离线托管只给"保留期内的上一对"留了位置（恰好一对 previous）。
- `backup-alerting` 照 AD-12：14 份日快照（约 14 天）+ 48 份小时快照，pve2 同步副本最多滞后一个 T7910 周期（约 4 天，AD-2 表 A2 行）。
- `recovery-drills` 照 AD-2/AD-3：恢复快照时"节点的 current 或 previous 必须包含它用的 key id"（AD-3）。

**相撞点**：AD-3 自己要求"旧的一对保留到用它生成的快照在 pve0 和 pve2 上都已过期"，但只要 seal key 轮换比 14 天快照窗口（或 pve2 的 4 天滞后）更频繁，就会需要保留 2 对以上旧 key；而 AD-3 的机制（`previous_key*`）和 AD-5 的布局（只留"上一对"）都装不下。

**后果**：A2（pve0 整机损失，用 pve2 滞后副本）或任何回滚到稍旧快照的恢复，得到的是一个 key id 既非 current 也非 previous 的实例 → 无法解封 → RTO ≤1h 保证直接失效。

**最小 AD 修改**：AD-12（或 AD-3）把"可恢复快照集"绑定到实际持有的 key pair——"只保留/只允许恢复 key id 仍为 current 或 previous 的快照；否则先补回对应 key pair 再恢复"，或 AD-5 把 key 保留份数放宽到覆盖整个快照窗口。

---

### F2 — critical — AD-9 / AD-11 / AD-15 / AD-2

**两个单元**：`service-access`（签发服务 secret_id）vs `recovery-drills`（快照恢复后的对账）。

**各自如何"字面合规"却相撞**：
- `service-access` 照 AD-9/AD-15：服务 secret_id 由 tag `openbao_issue_secret_id` 签发，"只签发，不写服务端文件"；不进 Vault；AD-11 的运维记录只记"轮换和吊销"且"不记 secret 值"。
- `recovery-drills` 照 AD-2 step 5 与 AD-11："重跑 Ansible 收敛" + "重放快照时间点之后的这些记录"后开放访问。

**相撞点**：`ops-*` 身份能恢复，是因为它们的 secret_id 存在 Vault（AD-9 明说"恢复快照后重跑这两个角色，身份就恢复一致"）；但 `svc-*` 的 secret_id 只存在于 Raft 存储和消费方宿主上的凭据文件里——不在 Vault、不被 Ansible 落盘、也不进运维日志。快照恢复使 Raft 回退，所有快照之后签发的服务 secret_id 消失；收敛重建 AppRole/策略但重建不了 secret_id，重放日志里也没有值可重放。

**后果**：任何 A1/A2/B 恢复后，Hermes 持有的 secret_id 与服务端对不上 → fail-closed（AD-11）→ Hermes 起不来；文档承诺的"重跑 Ansible + 重放记录"恢复不了访问，只能靠 AD 之外的临时重签。

**最小 AD 修改**：在 AD-11 的重放要求里加一条强制步骤——"快照之后签发的每个服务 secret_id，用同一 tag 重新签发并由服务所有者刷新凭据文件，之后才开放访问"（签发记录进运维日志但不记值）。

---

### F3 — high — AD-5 / AD-6 / AD-12 / AD-2

**两个单元**：`server`（iac-admin 证书轮换）vs `backup-alerting`（快照永不删）+ `recovery-drills`（旧快照登录）。

**各自如何"字面合规"却相撞**：
- `server` 照 AD-5/AD-6：LE 证书固定有效期；轮换后"上一份要保留……且在此期间必须仍在有效期内"。
- `backup-alerting` 照 AD-12：最后一份已验证快照永不删，快照可存活超过证书有效期。
- `recovery-drills` 照 AD-2 path B step 4："先用当前证书，不行再用上一份；都不行就走 AD-4 应急路径"。

**相撞点**：一张已签发的 LE 证书不可能被"保持仍在有效期内"到超过其签发寿命；恢复一份比上一份证书有效期更旧的快照时，两份证书都必然失效。

**后果**：管理身份其实没丢，却被强制推进应急 generate-root；"上一份必须仍有效"这一句在快照窗口长于证书寿命时无法满足，是一个自相矛盾的要求。

**最小 AD 修改**：删掉"必须仍在有效期内"，改成"两份证书都失效时即触发 AD-4 应急路径"（把旧快照恢复的证书失效明确列为已接受的应急触发条件），或把可恢复快照窗口上限压到证书有效期以内。

---

### F4 — high — AD-3 / AD-5 / AD-15 / AD-2

**两个单元**：`server`（seal key 生成/轮换）vs `recovery-drills`（path A step 3 / path B step 2 把 seal key 重新封装进新 vTPM）。

**各自如何"字面合规"却相撞**：
- `server` 照 AD-3 生成并（用 `previous_key*`）轮换 seal key。
- `recovery-drills` 照 AD-2 在恢复时"取快照生成时生效的那一对，重新封装到新的 vTPM"。

**相撞点**：AD-15 的"每类对象只有一个写入方"表列出了 cert/挂载/策略/AppRole/secret 值/secret_id/canary/watcher，却**漏掉 seal key 及它的两个托管文件**；AD-5 又要求"seal key 或 recovery key 每次轮换，都要在同一次操作里更新两个文件"，但 AD-3/AD-5 没给 seal key 轮换指定 owner、触发条件和步骤。两个单元可以各自"正确"地一边轮换、一边重封装同一个 key，却没有任何顺序约束。

**后果**：server 轮换了 seal key 而没同步更新托管文件（或反之），离线托管悄悄过期 → 从零恢复失效，bootstrap 层完整性被破坏。

**最小 AD 修改**：给 AD-15 表加一行"seal key 及 key id / 托管文件"，指定唯一写入方，并在 AD-3 补一段 seal key 轮换流程（谁轮换、且托管更新与旧对保留必须在同一次操作完成）。

---

### F5 — medium — AD-2 / AD-4

**两个单元**：`recovery-drills`（path B 的收敛步骤）vs 应急路径（AD-4，emergency.hcl 流程）。

**各自如何"字面合规"却相撞**：
- `recovery-drills` 照 AD-2 path B step 4→5：证书都失效就"走 AD-4 应急路径"，然后 step 5"重跑 Ansible 收敛"。
- AD-4 要求 emergency.hcl 存在期间"整个过程中不跑 deploy-openbao.yml"，且其 Verify play 检查 emergency.hcl 不存在、存在就失败。

**相撞点**：step 5 要求重跑 deploy-openbao.yml，而 AD-4 在 emergency.hcl 仍在时禁止跑它；AD-2 step 5 没有写"在 AD-4 完成并删除 emergency.hcl 之后"。

**后果**：照字面执行要么收敛被 Verify 卡住（emergency.hcl 还在），要么违反 AD-4；runbook 交接顺序含糊。

**最小 AD 修改**：AD-2 path B step 5 改为"在完成 AD-4（含删除 emergency.hcl 并重启）之后，再重跑 Ansible 收敛"。

---

### F6 — medium — AD-8 / AD-9 / AD-13 / AD-15

**两个单元**：`server`（`openbao` 角色定义 `ops-*` 身份与策略）vs `backup-alerting`（probe 读 canary）。

**各自如何"字面合规"却相撞**：
- `server` 照 AD-9 用 `openbao` 角色定义 `ops-*`，但 AD-9/AD-12 只钉死了 `ops-backup` 的策略（`read sys/storage/raft/snapshot`），从没给 `ops-probe` 授予 `read kv/data/ops/canary`。
- `backup-alerting` 照 AD-13 用 `ops-probe` "读一次 kv/ops/canary" 来发现 sealed/审计故障；AD-15 把 canary 创建者写成笼统的"Ansible"，没说清是 VM 上的 `openbao` 还是宿主上的 `openbao-ops`。

**相撞点**：canary 的创建者与 `ops-probe` 对它的读权限都没被任何 AD 钉死；两个单元各自合规也能得到"没人建 canary"或"probe 没读权限"的结果。

**后果**：probe 对 canary 的读取恒 403 → 无法区分 sealed 与健康，或"借一次被允许的读取发现审计失败"（AD-13/AD-14）静默失效。

**最小 AD 修改**：在 AD-13（或 AD-9）写死"`ops-probe` 策略含 `read kv/data/ops/canary`；canary 由 `openbao` 角色创建（非 secret 标记），两者同属 server epic"。

---

### F7 — low — AD-3（字面步骤问题）

**两个单元**：`server`（生成 seal credential）vs `recovery-drills`（重封装到新 vTPM）。

**各自如何"字面合规"却相撞**：AD-3 把 base64(32 原始字节) 存进 Vault，"只在目标机上解码"，然后交给 OpenBao `file:///run/credentials/.../openbao-seal-key`；但从未说明 OpenBao 读到的文件内容是"32 原始字节"还是"再编码成 hex/base64 的字符串"。两个单元都必须产出这同一个文件，各自按 AD-3 字面选不同编码都能算"合规"。

**后果**：重封装的 seal credential 若编码与 OpenBao 期望不符，重建节点后 static seal 无法解封。

**最小 AD 修改**：AD-3 明确 `current_key` 文件必须包含的字节形态（如"原始 32 字节，不再额外编码"），让两个单元写入同一形状。

---

## 缺失输入与权限边界

- **缺失输入**：脊柱 `sources:` 与 `Structural Seed` 引用的以下文件在当前源码树中不存在（属未来 epic 的产出，不是本次可读数据）：`_bmad-output/initiative-openbao-secret-service/*`、`docs/guides/openbao-client-onboarding.md`、`docs/guides/openbao-operations.md`、`ansible/roles/openbao/`、`ansible/roles/openbao-ops/`、`ansible/playbooks/deploy-openbao*.yml`、`scripts/openbao-env-fetch.sh`、`ansible/inventory/group_vars/openbao/`。源码树里实际存在的相关产物只有 `terraform/proxmox/openbao-testbed.tf`（VM 112/113）和 `homeassistant/packages/t7910-coordinator.yaml`。分析基于 AD 文本本身完成，不受此影响。
- **权限边界**：我未读取同级输入或其它 reviewer 的报告；尝试对 run 根目录做超出授权范围的 Glob 被拒绝（无该权限），已就此停止，未绕行。Brownfield 代码库只读，未修改任何文件、未执行代码、未调用 skill 或 subagent。

（附带说明，不构成独立漏洞）：现有 `openbao-testbed.tf` 以 `prevent_destroy=true` 管理 VM 112/113 且标记 `will-29`/`test-only`，而生产 VM 的 VMID/IP"待 WILL-29 结果"——复用测试床时的双重 state 所有权已在 Deferred 中被点名，正常阅读已排除，故不单列。
