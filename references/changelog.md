# 版本历史（完整）

> 本文件是 SKILL.md 版本历史的完整归档。查某功能是哪个版本引入的、
> 当时的设计决策与踩坑细节，先看这里。日常操作无需通读。


### v2.2.0（2026-12-17）
> **macOS 微信 4.x 本地库读取**：为 macOS 补 `wx/wa_db_macos.py` 引擎，复用
> [fangtimmy/wechat4-db-decrypt](https://github.com/fangtimmy/wechat4-db-decrypt) 的
> 密钥与解密产物（调试副本拦 CommonCrypto → 24 库解密 → `decrypted/`），
> `wechat_intake` / `wxwatch` 在 `darwin` 上自动切换；文档 `docs/wechat-macos.md`；
> 离线回归 `tests/test_wx_macos.py`。

- **为什么不在 `wa_db.py` 里加分支**：Windows 版 2525 行围绕 `ctypes`/`wintypes`/
  `OpenProcess`/`ReadProcessMemory` 与 `Weixin.exe` 进程内存扫描组织，macOS 既无对应
  进程入口也无 `weixin.dll` 特征码；而且 macOS 密钥是外部工具一次性抓取后离线解密，
  生命周期与 Windows「随微信在线实时取」不同。单独模块 + `_load_wx4` 平台分流最清晰，
  Windows 路径零回归。
- **接口对齐**：`get_groups` 结构沿用 `username/name/owner/member_count/members`
  （`members` 含 `username/nick_name/remark/is_owner`），`get_messages` 降序 / `get_new_messages` 升序
  按 `sort_seq`，消息字典字段 `local_id/type/sender_id/sender_username/create_time/content/sort_seq`
  与 `wa_db` 相同；`_db_files` / `_keys` 仅用于让 `doctor` 的「N 个库，已解密 N 个」正常显示。
- **踩坑**：macOS 解密库的 `message_content` 为 zstd 帧（`WCDB_CT_message_content=4`），
  需 `zstandard`；缺失时不输出乱码而是留空（`doctor` 标注 `zstd：缺失`）。
  外部工具 venv 里的 `zstandard` 二进制绑定其自身 Python 版本，跨解释器不可直接借用，
  应在运行 seatable 的解释器安装（`_load_zstd` 仍会尝试把工具 venv 的 site-packages 加入搜索路径作兜底）。
- **自检实测**：真实解密库上 `doctor` 识别账号、24 个库、371 个群；`wechat_intake._load_wx4()`
  返回 `MacWeChatDB` 且 doctor 通过；`tests/test_wx_macos.py` 全部通过。

### v2.1.5（2026-10-11）
> **第二大脑架构审计：10 条缺陷全部修复 + 一处跨层接缝漂移**。
> 起因是「RTK⇒北斗」那条错 —— 它的**形状**不是「算错了」，而是
> **把一条领域必然性写成了经验规律**，于是强度错、而在样本内**测试全绿**。
> 顺着这个形状查下去，同样的病**另有 9 处**（3 高 / 4 中 / 2 低），全部实测复现；
> 修完以后统一跑反证法，又抓出**第 11 处**（一处跨层接缝漂移）。
> 业主指令：「**按建议，全部修复！**」。

**三个母题（比 10 条本身更重要）**

| 母题 | 长相 | 命中 |
|---|---|---|
| **A · 守卫只护被点名的那一处** | **症状是「测试全绿」** —— 约束建立了，但只在一个出口生效 | F2 / F3 / F4 / F6 |
| **B · 聚合时挑最好看的样本** | 一批数据里有一条新鲜的就报「新鲜」 | F4 / F7 |
| **C · 定义了但不生效的状态与字段** | 字段/状态存在、有词表、却没人读或恒为空 | F5 / F8 / F9 |

> **A 类最危险**：它不报错、不变红，只是**在另一个出口悄悄不生效**。
> 本仓库**禁止性**约束（不覆盖历史 / 无授权不写 / 置信度≠授权）一向很硬；
> **声明性**约束（结论须带 `as_of`、来源过期须标注、不得静默）则常只护一处 ——
> 于是出现「测试全绿 + 不变量标注已闭 + 缺陷就在旁边」。

**① F1 · 空集被当成「没有」，于是「今天没事」变成「今日重点 N 项」**
`context.py::answer_today` 原写 `focus = ctx.get("today_focus") or _focus(ctx)` ——
`[]` 是**结论**（今天没有到期/阻塞事项），却被 `or` 当成假值 ⇒ 退化去端上**全部在办行动**。
现在区分「键不存在」（真退化，带 caveat 说明）与「值是空列表」（**结论**）。
旁证：契约样例 `decision-support-context-mock.json` 里 `today_focus: []` 却写着
「今日重点 1 项：…（采购-王，**None**）」—— **样例自己就在自相矛盾**。

**② F2 · 「读不到」被洗成「没有」**（`context.py::_Reader`）
原 `_rows()` 是裸 `try/except: return []` ⇒ 存储挂了 / 表名不对 / 无读权限 / 适配器抛错，
一律表现为「这张表里没有数据」。后果不是少几条记录，而是
`answers["gaps"]` 会心安理得地回答**「没有发现信息缺口。」**——**那句话会为真**。
现在失败落进 `failures`，转成 `G_SOURCE_UNREADABLE` 缺口 + 显式 caveat；
`source_freshness()` 被独立调用（没有留痕通道）时**抛 `SourceUnreadableError`**。

**③ F3 · 静默用当前时间兜底，违反 `timeparse.py` 自己的铁律**
`service.py::_ingest_one` 原写 `mtime = TP.parse_message_time(...) or _dt.datetime.now()`。
`timeparse.py` 的 docstring 明写「取不到消息时间时由调用方**显式决定**，本模块不偷偷兜底」——
调用方自己先偷偷兜底了。实测：同一句「下周一」在缺消息时间时 `due_date` **后移 30 天且无标记**。
现在降级必须写 `occurred_at_source = SRC_FALLBACK_CAPTURE_TIME` 并汇成 `G_TIME_FALLBACK` 缺口。

**④ F4 · 逐行动 `as_of` 混入了行写入时刻**
`context.py` 把 `action.updated_at`（系统写入时刻）并进 `as_of` ⇒ 同一份上下文
同时报「数据截至今天」与「来源 240 小时未更新」。
⚠️ **并且这个坑的 docstring 早就写过**（`tests/test_project_brain.py` 的 `data_as_of` 用例），
**同源第二处漏了** —— 典型的「修了被点名的那一处」。
处置不是简单删掉：两个事实各占一个位子 —— `as_of` 只认证据 `captured_at`，
`updated_at` 另立 `row_updated_at`。

**⑤ F5 · `confirmed` 被当成「死」**（`memory.py::is_active`）
原判据 `status == "active"` ⇒ 把 `confirmed`（观察已核实、升格为事实）与
`superseded`（已被纠正）归成一类。后果不是「少一条记录」，而是
**核实这个动作在上下文里表现为「这条记忆凭空不见了」**：
它不在 `observations`（不是 active 了），也不在 `facts`（kind 还是 observation）。
另外 `corrects_id` 也没投影 ⇒ 升格后**连来源都查不回**。
现在只把 `superseded` 当死；新增 `is_verified()`；`status`/`corrects_id` 进投影。

**⑥ F6 · 五个出口里只有一个带 caveat**
`today` / `blockers` / `decisions` / `gaps` 的 `caveats` 恒为 `[]`，
而**最驱动动作**的 `today` 恰恰会引用**未核实观察**。
一处生效、四处不生效的守卫**等于没有守卫** —— 谁走另一个出口谁就不受约束。
现在统一走 `_answer_caveats()`，并按 `is_verified()` 分别统计「未核实」与「已升格」。

**⑦ F7 · 来源时效只报「最新一条」，挑最好看的样本**
一个来源今天来过一条新消息，`stale` 立刻变 `False`，可它手里还有 8 条四天没动的记录。
现在两个判据都报（`stale`＝还在动吗 / `stale_oldest`＝最老一条多老），
**缺口只认保守的那个**，并给出规模（「最老一条 240.0 小时未更新，共 2 条」）——
只说「未更新」看不出是 1 条还是 800 条。

**⑧ F8 · `memory.supersede()` 是死代码，`superseded_by` 恒空**
`service.correct_memory` 自己手写 `SUPERSEDED` 载荷、根本没用 `supersede()` ⇒
「追加纠正」在数据上看不出指向谁（合同 §5 要求 `superseded_by`）。
现在 `supersede()` 成为**唯一实现**（无新 id 直接抛 `ValueError`），
`correct_memory` 调它。同时把**升格**路径的指针改名 `verified_fact_id` ——
它原先也写 `superseded_by`，于是出现一行自相矛盾的状态：
`status=confirmed`（读它的人说「还活着」）+ `superseded_by` 非空（说「已经死了」）。
**同一个字段名只能有一个意思。**

**⑨ F9 · `_rows_of(table, _key="")` 第二个参数被忽略**
假实现（签名说支持过滤、实际返回全表），`transition` 拿它取证据 ⇒ 证据范围过宽。
已删除该函数、改用真实的 `evidence_of_action()`。

**⑩ G30 · 跨层接缝漂移（统一反证时抓到的第 11 处）**
`F7` 把判据从「最新一条」改成「最老一条」之后，`build_context` 开始按保守判据产缺口，
但**两处下游仍在按 `stale` 自己挑字段**：`application/decision_support/alignment.py::read_context`
的 `stale_sources`、`project_brain.py` 的 `sources` 子命令。
⇒ **同一份 ProjectContext**：`missing_info` 说「来源过期」、提示层说「没有过期的来源」——
**同一份文档，两个答案**，而两个都长得很正常。
探针见工作区 `probes/probe_g30_seam_drift.py`，实测复现（退出码 1 = 漂移成立 → 修后 0）。
⚠️ **样例里本来就有这样一个桶**（`seatable/发货清单`：最新 20.07h 未过 24h 阈值、
最老 43.07h 已过）—— 这个自相矛盾**当时就写在契约样例里**。
**修法**：判据结论由**产出方**算好盖章（`source_freshness[].stale_source`，
实现 `context.is_stale_source`），下游**只读结论、不挑字段** ——
**挑字段这件事只能做一次**。三字段各归其位：
`stale`＝诊断 / `stale_oldest`＝测量 / `stale_source`＝★判据结论。

**验收与测试方法学**

- `tests/test_project_brain.py` **75 → 111** 例；新增
  `TestTodayFocusEmptyIsConclusion` / `TestUnreadableIsNotEmptiness`（含 `_FlakyAdapter`）/
  `TestNoDeadContracts` / `TestCaveatsAsOfAndFreshness` / `TestConfirmedMemoryIsLive` /
  `TestTimeBasisFallback`（注入 `_FrozenNow` 冻结时钟，使「漂移了多少」可断言）/
  `TestStaleVerdictIsSingleSource`（★ 三层同源，**过期与全新鲜两侧都测**）。
- 全量 **1231 → 1271 全绿**；`tests/test_smoke.py` **166 通过**。
- **反证法 29/29 ✓**：每处守卫退回后对应测试**真的变红**，恢复后 md5 逐字节一致。
  反证脚本见工作区 `probes/revert_verify_brain.py`（**不在本仓库内** ——
  它要临时改源码再还原，属于工作区的验收工具）。
- ⚠️ **本轮抓到「反证脚本自身会腐烂」**：统一跑一遍时 **3 条报「片段不匹配」** ——
  不是守卫失效，是**锚点漂移**（其中一条早在 `F6` 改动 `_answer_caveats` 时就烂了）。
  **单批跑永远发现不了**（每批只跑自己那几条）⇒ 这是「统一跑一遍」不可省的实证。
- 契约样例（`project-brain-context-sample.json` / `decision-support-context-mock.json`）
  经工作区 `probes/fix_brain_artifacts.py` **用实现重算**写回，只新增 11 行 `stale_source`；
  顺带修掉该脚本**自己另写了一遍判据**的问题。新增永久守卫
  `test_artifacts_are_rederivable_from_their_own_data`：样例的派生字段必须能被
  **它自己的数据 + 现口径**重新推出来。

**文档**

- `docs/contracts/project-brain-v1.md`：§1.2 新增 **§1.2.1**（时间基准降级的**唯一例外** +
  `occurred_at_source` 取值域）；新增 **§6.2**（时效桶三字段「两个测量、一个结论」）；
  §6.3 补 `time_basis_fallback`；§2 补 `verified_fact_id` vs `superseded_by` 对照表。
- `docs/invariant-coverage.md`：`G30` **闭到端**（原注只断言了 `data_as_of` 半边，
  而它自己写的「动作」就是「加一条交叉一致性测试」—— 本轮做了）；
  **新登记 `G32`（读不到 ≠ 空）/ `G33`（时间基准降级必须留痕）**；
  合计 **31 → 33 条**（已闭 21 → 23，70%）；引用 87 → **102 处**。

**已知局限（诚实记录）**

- ⚠️ **`cockpit/cockpit.py::SOURCE_SPEC` 是「来源过期」的第三处独立判据**，
  但它的输入是 `data/` 产物文件（不是 ProjectContext），**尺度不同**，
  本轮**刻意未合并**，由 `tests/test_source_health.py` 单独守。
- 业务侧待办照旧：型号勾选、字典补充、贴片补录；`项目产品` 表 0 行；
  `adapters/seatable.py` 仍无列 DDL 助手（架构改造的卡点）。

### v2.1.4（2026-10-11）
> **微信情报台「人名没读对」—— 两个独立根因，主因不是显示名，是查错了表。**
> 下面只记**维护者需要的落点、陷阱与实测数据**。

- 🔴 **主因**：`wx/wa_db.py::_sender_id_index` 读 `message_resource.db` 的 `SenderName2Id`，
  而 `real_sender_id` 的**真源**是**消息分片库自己的** `Name2Id`（`message/message_N.db`）。
  两张表在同一目录并存、**rowid 空间毫无关系**。判据取「正文自带发送者账号前缀」的
  **真值**样本：**128457 条**上，分片 `Name2Id` 命中 **100.0%**、旧表命中 **0%**
  （117639 不符 / 10818 查无）⇒ 此前**每条**群消息都被安到不相干的人头上。
- ⚠️ **`real_sender_id` 是分片局部 id**（同一 sid 在不同分片指不同人）⇒ 必须在该条消息
  **所属连接内**解析；四处调用点（`get_messages` / `get_new_messages` / `get_message_row` /
  导出）全部改为传入连接（导出路径原本还把多分片的行 `+=` 成一堆、丢掉来源连接）。
- ⚠️ **`real_sender_id == 2` 不是「本人」**：`Name2Id` 的 rowid 由**插入顺序**决定，
  本机 id=2 其实是一个**群聊**。本人改按「解析出的账号 == `self.wxid`」判定，
  显示名取 `wechat.self_name`（默认「我」）—— 换账号自动跟随，不必再手工登记。
- **第二处独立根因**：`contact` 行有**两个**显示名字段 —— `nick_name`（**对方**设的昵称，
  随时可改）vs `remark`（**我方**备注，语义是「这个人是谁」）。情报台取了 `nick_name`。
  实测：有备注的 637 人中 **564 人两者不同**；关注群 158 名去重成员里，有备注的 41 人中
  **33 人（80.5%）不同**。口径改 **remark 优先**（单点 `_member_display`），
  配置 `wechat.sender_name_source` 可切回。
- ⚠️ **只改代码不清缓存 = 最长 3 天「看起来改了没用」**：`member_names.json` 按旧口径落盘、
  TTL 3 天 ⇒ 缓存文件加 `__fmt__` 标记，读到旧格式**直接作废重建**。
- ⚠️ **同一根因的第二个实例**：`wx/wxwatch.py` 曾**自己再实现一份取名**（同样只取
  `nick_name`）⇒ 已委托给 `wechat_intake` 并用测试锁死不再分叉。引擎B 的
  `_find_contact_map` 同步改为有 `remark` 列就优先。
- ⚠️ **对已产出的历史摘要无效**：发言人与显示名都是**读取时**计算，但书签按消息序号续读、
  **不回看已读消息** ⇒ 修复只对**此后**的拉取生效。
- **测试**：新增 `tests/test_wx_sender_attribution.py`（**30 项**），**1201 → 1231 全绿**；
  **反证 11/11**（脚本见工作区 `probes/revert_verify_sender_attribution.py`）；去敏 166 项 0 命中。

### v2.1.3（2026-10-02）
> **后端范围收敛：金蝶移除，6 个后端即终态**（业主：「**金蝶不行就不兼容了**」）。

- **为什么不做**（写进 `SKILL.md` §0.5，不是删一行）：金蝶是**财务 / ERP 域**产品，
  数据模型（会计期间 / 账套 / 凭证 / 存货核算）与「生产交付」的业务对象**不同构** ⇒
  硬映射只会造出一层**语义可疑的翻译层**，正是本项目最忌讳的「用猜的行为冒充支持」。
- ⚠️ **但「库存源」不受影响**：客户已有金蝶/简道云/禅道/自建 ERP，仍可走
  `inventory.source: api` / `mcp` 的**通用连接器**（配置层做鉴权/分页/字段映射，
  不碰契约层、不需要新后端）。
- **同轮对其余 5 个后端做健康检查**：契约一致性 **6/6**（无缺必修方法、无非法能力位、
  `CAPS` 全是合法子集）；禅道真实只读 **30/30**、飞书任务真实只读 **24/24**；
  飞书多维表格与简道云**本机未接入**（config 段缺失，**非代码缺陷**）。
- ⚠️ **「未接入」≠「坏了」**：验证器对未配置回「[未配置，跳过]」+ 接入指引、**退出码 0**，
  不报假失败 —— 避免把「没配」误读成「坏了」。

### v2.1.2（2026-10-01）
> **多底座第 4 期 — 飞书任务（Task）底座** + **禅道全量摸透**。多底座改造**收官**。

- **为什么必须单独一个后端**：飞书在项目管理上是**两个产品两套 API** ——
  多维表格（Base）与**任务（Task）**。二者除都叫「飞书」外无任何共同点：
  没有共同的表概念、没有共同的 id 空间，连「写一个字段」的语义都不同
  （Base 是整条 record 覆盖，Task 是 **`update_fields` 白名单**）。
  硬塞进一个类只会造出一个到处 `if` 的怪物。
  映射：表=任务清单、行=任务、`__row_id__`=guid、列=内置属性+清单自定义字段。
- **四轮真实读写探测**（全程只碰自建的一次性清单、反序清理、基线比对，**四轮零残留**），
  约 18 条事实，**6 条与直觉相反**：
  ① `tasks.patch` 的 `update_fields` 是**必填的固定 14 项白名单**，且 **`members` 不在其中**
  ⇒ 改负责人/关注人**只能**走 `members add/remove`；
  ② **列了就必须给非空值**（列了 `summary` 而 body 没有 → `1470400`，**整条失败**，
  不是「忽略那一项」）；③ **给了却没列 → 静默忽略**（调用成功、原文不动，**只看返回值发现不了**）；
  ④ `tasklists.tasks` 是**只有 7 个键的摘要投影**，而 `tasks.get` 有 **28 个键**
  ⇒ **拿列表当行用，会让所有详情列看起来「本来就是空的」**；
  ⑤ `tasks.get` 对不存在 guid **抛 `1470404`**，不是回空；
  ⑥ `tasks.create` 不带清单**照样成功** ⇒ **孤儿任务**任何清单都看不到。
- 其余：`--yes` 是另一条命令分界线（high-risk 不加时服务端**什么都没做**、**rc=10**）；
  单选**写入必须给选项 guid**、读回来也是 guid（**写名/读 guid 不对称**）；
  完成状态不是布尔位（判据 `completed_at != "0"`）；创建类接口回的是**包装键**。
- 🐞 **两个缺陷，都不是单元测试抓到的**：
  ① **`get_row()` 没翻译 `1470404`** —— **真实验证**抓到（离线 mock 恰好回空 `data`，
  **mock 掩盖了真实行为**）；② **两处「关注人」写入分支完全没有测试**（`append_row` 与
  `_to_body` 各有一份独立成员处理），退回后**测试依然全绿** —— **反向验证**抓到。
- ★ **测试方法学（本版真正值钱的部分）**：
  ① 反向验证成为常规手段（飞书任务 **14/14** 守卫「退回即断言失败」，恢复后字节级一致）；
  ② 新增 `tools/verify_feishu_task.py`（只读 24 项 / 写路径 56 项）；
  ③ **修正两条方法学错误** —— 反向验证脚本用「模块.方法名」调类内测试会被 unittest
  包成 `_FailedTest`(**ERROR**)，**12/12 被误判成「代码坏得加载不了」**（改用 `ast`
  解析「方法名→所属类」）；「**只认 `FAIL` 不认 `ERROR`**」这条纪律**本身是错的**
  （测试体里未捕获的异常同样报 `ERROR`，筛掉它＝人为制造假阴性）。
- ⚠️ **已知局限**：飞书任务**刻意不声明** `CAP_LINK`/`CAP_LINK_READ`（`dependencies` 是
  任务↔任务不是表↔表，实测只读且本机 99 条任务里**全为空** ⇒「读出来是空」与
  「这字段根本不生效」**无法区分**，硬做等于猜）、`CAP_BATCH_WRITE`、
  `CAP_IDEMPOTENT`/`CAP_OPTIMISTIC_LOCK`，`link()`/`list_linked()` **如实抛 `Unsupported`**；
  `multi_select`/`datetime` 两种自定义字段的值键**未实测**（按同构推断）；
  成员写入**不是并发安全**的。测试 **742 → 828 全绿**。

### v2.1.1（2026-09-30）
> **多底座改造第 1～3 期**：一次接入三个真后端。**从这一版起「第二大脑」不再绑定 SeaTable。**

- **`feishu`（多维表格）**：**全部协议事实来自 4 轮只读探测**（不照文档猜），含
  `PUT /rows/` 的**整条 record 覆盖**语义、关联字段双向是**双列**、
  字段类型字符串**大小写混用**（`link`/`LINK`、`date`/`DATE` 并存）。真实 Base **只读**
  端到端验证通过，含「**零写请求**」取证。
  ⚠️ 这条「类型大小写混用」是**贯穿性**的 —— 凡按类型分支**一律 `.lower()`**。
- **`jiandaoyun`（简道云 API v5）**：⚠️ **唯一一个协议细节全部来自官方文档、没有实测环境**
  的后端 —— 模块内**逐条标注 ⚠️**。接入真实企业**第一件事**是跑
  `python tools/verify_jiandaoyun.py --read-only` 核对推断，尤其
  **「日期按 UTC 存」**与**「格式不合法的值会被静默写成空」**两条。
- **`zentao`（禅道 REST v2）**：**唯一一个「实体与字段系统固定、不能建表」**的底座 ⇒
  `adapters/schema.py` 的 `BACKEND_TYPES` **刻意不给它类型表**（硬凑一张会让人误以为能建列），
  `ensure_table()` 老实抛 `Unsupported`；「字段类型 ↔ 中立类型」的读向对应改由
  `adapters/zentao.py::neutral_type()` 提供。覆盖 PM 实体 10 类；
  **采购/发货/库存那类表禅道承载不了**，`_resolve()` 会明确拒绝并指回其他后端。
  ⚠️ **实测副作用**：写「项目」会顺手建一个**同名产品**（删项目不删产品），
  且那个名字**用过一次就不可回收**（再建同名项目被拒，报的却是「『产品名称』已经有…」）——
  **批量建项目前必须用一次性名字**。
- 🐞 **修掉 `factory` 的静默退回**：未知 `backend` 此前**静默**返回 local
  （把「写线上」变成「写本地 CSV」且读回照样通过）⇒ 现在默认打 `[warn]`，
  **写入路径**（`strict=True`）直接抛错拒绝退回。
- **测试 `466 → 742` 全绿**，新增飞书 / 简道云 / 禅道三套契约测试（禅道 1188 行）。

### v2.1.0（2026-09-30）
> **多底座改造 · 第 0 期「地基」**。起因（业主原话）：「把这套生产经理的第二大脑整体也兼容禅道的
> 系统，为的是适配更多不同的底座，比如 partdb 简道云 飞书多维表格 禅道 金蝶等」→「我肯定是要全套支持」。
> 批准路线：**第 0 期地基 → 飞书 → 简道云 → 禅道 → 金蝶**。本期**不新增任何后端**，
> 只把「接一个新后端要付的代价」从「改 6 处硬编码 + 碰 4 个私有属性」降到「登记一行」。

**① 三层适配器契约（`adapters/base.py` 重写）**
旧文件只有 8 个 `@abstractmethod` + 1 个具体方法，**没有任何能力声明机制** → 上层只能靠
`hasattr` / 类名嗅探分叉，于是长出一堆「看着存在其实是空实现」的坑。新契约三层：
- ① **必修方法**（ABC 强制，**8 个**）：`auth` / `list_rows` / `get_metadata` / `append_row` /
  `update_row` / `delete_rows` / `link` / `list_linked`
- ② **能力声明**：`capabilities()` / 类属性 `CAPS` —— 声明式、无副作用、**建连前可读**
- ③ **可选方法**（**9 个**）：`close` / `query` / `get_row` / `table_exists` / `append_rows` /
  `link_append` / `link_one_way` / `ensure_table` / `version_of` —— 有通用兜底，拿不到正确答案时抛 `Unsupported`
- 📌 `auth` 在**必修**、`query` 在**可选**（有客户端过滤的具体实现，故非抽象），别记反。

**② 12 个能力位 + `Unsupported` 铁律**
`read` `write` `update` `delete` `link` `link_read` `batch_write` `schema_manage` `idempotent`
`optimistic_lock` `query_pushdown` `server_row_id`；`BASE_CAPABILITIES` 默认含前 5 个。
- `Unsupported(NotImplementedError)` —— 继承 `NotImplementedError` 让老代码的 `except` 仍能兜住。
  铁律：**可选方法只有在能给出正确答案时才返回结果**；`return []` / `return None` 冒充「没有」是禁止的。
- **不推断关联能力**：`link` / `list_linked` 完全可能**存在**却是个空实现，靠方法存在性推断必踩坑。
- 为什么这么严：**静默失败是本仓库的历史主坑**。SeaTable 的 `PUT /rows/` 传错列 key 会返回
  `{"success":true}` HTTP 200 却**不落库**；空桩 `list_linked` 让「读关联」永远返回空 —— 两者都「看起来成功」。
- 🔴 `link_append()` 默认抛 `Unsupported`，**不提供**「读-改-写硬凑」兜底（并发写后端上会丢失更新，
  悄悄做这个加法比不做更危险）；`link_one_way()` 默认抛 `Unsupported`，**不降级成双向 `link()`**
  （那正是它要消灭的错误行为，悄悄降级等于把坑换个地方埋）。

**③ 🔴 修掉 `adapters/seatable.py::list_linked` 的**空桩**（历史遗留的静默失败）**
旧实现是 `return []` —— 命令成功、返回空、**无报错**，调用方无从分辨「没有关联」和「读不了」。
- 根因：`GET /links/` 是 **405**（走不通）；`GET /metadata/` 的 `metadata` 顶层**没有 `links` 键**
  （只有 `format_version` / `tables` / `version`），旧 `_resolve_link_id` 读 `meta["links"]` **恒为空 → 是从未走通的死代码**。
- 新实现：读该行 → 按 `link_id` 找列 → 抽 `row_id`。关联列在行数据里回传为
  `[{"row_id": ..., "display_value": ...}]`，**`row_id` 就在里面**（这是读关联的唯一可用入口）。
- `link_id` 传空字符串 = 返回该行在**所有**关联列上的对方 `row_id` 并集。
- 表/行/`link_id` 任一不存在都显式抛错 —— 空列表**只**代表「确实没有关联」。
- 📌 `link_id` **只存在于每个关联列的 `data.link_id`**（本 Base 实测均为 4 位字符串，但代码无长度校验，
  属观察值而非契约）；新增 `link_map()` / `link_columns()` / `known_link_ids()` 供查询。

**④ `link_append()` 新方法 + `crm_dispatch` 去私有属性**
`domain/crm_dispatch.py::_link_single()` 原来借 `a._base()` / `a._h` 裸发 PUT —— 两个私有属性，换后端必崩。
现走 `a.link_one_way(...)`：**只写跟进记录一侧**，完全不碰线索表（避免把线索侧的历史关联整体替换掉）。
- 为什么不用 `POST /links/`（它确实存在）：实测无法在不向 Base 真实写入的前提下确证它是「追加」还是
  「把该行关联设置成这一个」。猜错的后果是逐条 POST 后**只留下最后一条**，既有历史被静默冲掉。
  故选择**已验证的读 + 已验证的写**（`list_linked` + `link`）并加读回验证。
- ⚠️ 已知局限：读-改-写**不是并发安全**的（SeaTable 无行版本号、无条件写）。

**⑤ `adapters/factory.py` 重写为**后端注册表****
`register_backend(name, label=, make=, required_keys=, key_aliases=, named_bases=, default_server=, deploy=)`
—— 终结散在 6 处的 `backend == "seatable"` 硬编码。`deploy` 声明部署钩子（`verify` / `init_sync`），
`tools/deploy.py` 据此拉活，不再写死后端名。
- 🔴 **未知后端不再静默**：以前会**静默**返回 `LocalAdapter`。加了新后端之后那成了隐患 ——
  `backend: feishu`（还没实现完）会被当成 local，把线上写入变成写本地 CSV，**且毫无提示**。
  - 📌 准确行为（实测）：**默认** `get_adapter(cfg)` 打 `[warn] …退回 local 模式` 到 stderr 后**仍然退回 local**；
    只有 `strict=True`（由 `application/dataservice.py:310` 这条**写入路径**传入）才抛 `RuntimeError` 拒绝退回。
  - 所以区别是「**不静默**」而不是「**不退回**」。真正防住误写的是写入路径的 `strict=True` ——
    因为**读回校验在本地库上照样会通过**，不能拿「读回验证」当兜底。
- 这是**本期改造成立与否的判据**：注册完不需要改工厂一行代码，`get_adapters()` / 命名 Base 解析 /
  键别名归一化就都通了 —— `tests/test_adapter_contract.py::PluggableBackendTests` 就是拿这事当验收标准的
  （注册一个假后端 `feishufake`，验证工厂不改一行就能路由）。

**⑥ 类型归一中立化（`adapters/schema.py`）**
`NEUTRAL_TYPES` / `BACKEND_TYPES` / `NON_CREATABLE_TYPES` + `backend_type(backend, neutral)`。
- **未知类型抛错，绝不静默降级成 text**；关联列/计算列明确列为「不可创建，需人工预建」。
- `link_id_for()` 改为**方向敏感**：`生产计划 ↔ 项目` 实测有两条方向相反的关联（`3Fld` / `wana`），
  旧实现用无序集合比较 → **永远只返回先出现的 `3Fld`**。

**⑦ 只读实测推翻多项旧假设（4 轮 probe，全程零写请求）**
| 旧假设 | 实测事实 |
|---|---|
| `metadata` 里有 `links` 键 | **没有**；link_id 藏在每个 link 列的 `data.link_id` |
| 关联用 `GET /links/` 读 | **405**；改用读该行 + 抽 `row_id` |
| 双向关联的 `data.other_table_id` 指向对方表 | **不可靠**（双向会在**两张表上各建一个同 link_id 的列**）→ 改按「link_id 覆盖哪两张表」判定 |
| `schema.LINKS` 里的 link_id 都是真的 | `PlAl` / `RsAl` **不存在**；`JV66` / `Ya8b` / `s7AE` 存在但漏登记 |
| 列名 | 真实是 `成品采购` / `关联项目` / `PCBA采购` / `工序`（旧写「成品采购记录」「项目」） |
| 关联列的 `type` 恒为小写 `link` | **大小写混用**：`link` 36 列 + **大写 `LINK` 4 列** + `link-formula` 9 列 → 见 ⑫ |
- `POST /links/` 字段契约：`link_id` + `table_name` + `other_table_name`；伪 link_id → `"link for ZZZZ not found"`（**同时证明探测零副作用**）。
- `GET /rows/{row_id}/?table_name=` → **200，返回裸行对象**（不带 `rows` 包装、含 `_id`）。
- 「link 列」的精确口径（只读实测 production Base）：
  **`type == "link"` 36 列**（可真写）、**`type == "LINK"` 4 列**（大写，同样可真写）、
  **`type == "link-formula"` 9 列**（计算列，`data` 里**没有 link_id**，不可真写）。
  适配器 `_link_index()` 认定的 link 列 = **40**，去掉 `link-formula` 是对的。
- 真实 Base = **18 张业务表**、**20 个 link_id**（不是 18 —— 见 ⑫）；逻辑 schema = 22 张（含资源域/记忆域）。

**⑧ 🔴 修掉 `_link_index()` 的大小写敏感比较（静默漏列，与 `list_linked` 空桩同类）**
`adapters/seatable.py` 的 `_link_index()` 原来写 `if c.get("type") != "link": continue` ——
精确比较，而真实 Base 里有 **4 个大写 `LINK` 列**（`生产计划.工时记录` / `生产工序.工时记录` /
`工时记录.关联生产计划` / `工时记录.关联工序`，link_id = `W1Q1` / `Hh3j`）。后果（只读实测）：
- `link_columns("工时记录")` → **`[]`**（真表有 2 个关联列）
- `known_link_ids()` → **18** 个（真实 20 个）
- 🔴 最糟：`_assert_link_id_known("W1Q1")` **谎报「在本 Base 中不存在」** ——
  一个**守卫反过来拦截合法 link_id**，且报错文案还把责任推给调用方（「多半是调用方用了过期的硬编码值」）
- 这恰好是本轮反复谴责的「**静默返回空**」同类残留：`list_linked` 修好了，`link_columns` 漏了
- 修法：`str(c.get("type") or "").lower() != "link"`（`link-formula` 仍被正确排除）。
- 回归测试：`tests/test_adapter_contract.py::SeaTableLinkTypeCaseTests`（6 项）。
  **已验证测试有效性** —— 临时退回精确比较后 2 failures + 3 errors，不是橡皮图章。

**⑧-b 同类问题：`date` / `single-select` 的类型比较也是大小写敏感的（一并修掉）**
由**独立验证者**在复验 ⑧ 时提示、我实测确认 —— 大小写混用**不止 `link`**。
真实 Base 类型直方图（只读实测）：

| 类型 | 小写 | **大写** | 影响 |
|---|---|---|---|
| `link` | 36 | **4**（`LINK`） | 见 ⑧ |
| `date` | 40 | **2**（`DATE`） | `_flat_cell()` 不截 ISO → 日期留着 `2026-05-07T00:00:00+08:00` |
| `single-select` | 31 | 0 | （本次未发现大写，同属风险面） |
| 其它 | — | `LONG_TEXT` 2 / `NUMBER` 1 | 代码未按类型分支，暂无影响 |

- 受影响的具体列：`工时记录.开始时间` / `工时记录.结束时间`（`type == "DATE"`）。
  ⚠️ **该表当前无数据**，所以是**潜伏**的坑、不是正在出错 —— 但一旦有人往 `工时记录` 写行，
  日期会静默保持完整 ISO，而下游是按 `YYYY-MM-DD` 写的（正是 `_cell_meta` 自己 docstring 记的那类错）。
- 修法（2 处，都在 `adapters/seatable.py`）：
  - `_cell_meta()`：`str(c.get("type") or "").lower() in ("single-select", "multiple-select")`
  - `_flat_cell()`：`str(ctype or "").lower() in ("date", "ctime", "mtime", "datetime")`
- 回归测试：`tests/test_adapter_contract.py::SeaTableOtherTypeCaseTests`（3 项）。
  **已验证测试有效性** —— 临时退回精确比较后 **3/3 全红**（含端到端 `list_rows` 断言 `'9' != '高'`）。
- 🔎 **尚未修（如实记录）**：`sync/seatable_sync.py:136` 与 `sync/backfill_seatable.py:100`
  也有 `c.get("type") in ("single-select", "multiple-select")`。它们走 **CSV 同步路径**、
  不在适配器契约内，且实测当前 **0 个大写 select 列**，故本轮不动 —— 列为已知风险面。
- 📌 教训：**「类型字符串」在这个 Base 里不是个可靠的不变量**。凡按 `type` 分支的代码，
  一律 `.lower()` 比较；新写后端适配器时同样适用。

**⑨ 🔴 `wx/wxmatch.py` 写入路径复活（原先在本机 100% 死掉）**
旧 `_get_business_adapter()` 只认命名 Base `business`，而本机 `config.yaml` 用的是
`seatable.bases:` 形态、**根本没有** `business` → `has_biz` 恒为 False → 必然抛 `RuntimeError`，
`wxmatch apply` 的写入路径在本机完全不可用。旧实现还直接 `new SeaTableAdapter`、**绕过工厂**，
「多底座可插拔」对写路径无效。
- 新解析链：① `seatable.bases` 里的 `business` → ② `wx.business_base` 指定的 Base 名
  → ③ `seatable.default_base`（本机是 `production`，wxmatch 写的是到货/发货类生产业务表，语义正确）。
- ⚠️ 写路径**不许静默降级**：解析不出可用 Base 时**直接抛错**（由调用方记成 blocked），
  绝不退回 `LocalAdapter` —— 否则「写 SeaTable」会变成「写本地 CSV」且**读回校验照样通过**。

**⑩ 上层去私有属性 / 去类名嗅探**
- `workflows/loop_sync.py::ensure_tables()`：去掉 4 个私有属性（`_ensure_meta` / `_meta` / `_base` / `_h`）
  + 裸 `POST /tables/`，改走 `adapter.table_exists()` / `adapter.ensure_table()`，
  并在 `not supports(adapter, CAP_SCHEMA_MANAGE)` 时显式 `RuntimeError`。
- `workflows/loop_trigger.py` / `wx/wechat_intake.py`：`hasattr(adapter, "auth")` 与
  `adapter.__class__.__name__ == "SeaTableAdapter"` 这类嗅探 → `backend_of(adapter)` / `supports(...)`。
  📌 `hasattr(adapter, "auth")` **恒为真**（`LocalAdapter` 也实现了 `auth`）→ 该分支**永不触发**，闸门形同虚设。
- `tools/deploy.py`：3 处 `backend == "seatable"` → 读注册表声明的 `verify` / `init_sync` 钩子。

**⑪ 测试 403 → 466（全绿）+ 真实 Base 只读端到端验证**
- 新增 `tests/test_adapter_contract.py`（**56 项**）：三层契约 / 能力声明（含鸭子类型）/ 两后端契约 /
  schema 契约 / **可插拔性证明** / **link 列类型大小写**（见 ⑧，6 项）。
- `tests/test_loop_sync.py`：`FakeAdapter` 升级到新契约（旧替身自带 4 个私有属性 + 劫持 `requests.post`，
  是照着**旧绕过契约**造的），**原有断言一条都没改**；新增 2 项（中立列定义透传 / 无 `schema_manage` 时必须响亮失败）。
- `tests/test_wxmatch.py`：新增 5 项覆盖命名 Base 解析链四分支 + fail-closed。
- 真实 Base **只读**端到端验证全部通过，含「单行与列表逐列一致（25 列）」与「全程未发出任何写请求」的**写请求守卫取证**。
- 修掉一个**自查发现的真 bug**：`capabilities_of()` 首版只看 `capabilities()` 方法，
  **忽略鸭子类型适配器的 `CAPS` 类属性** → 能力声明形同虚设（`FakeAdapter` 声明了 `schema_manage` 却被判不支持）。
- **独立审计**（另一 agent 用新鲜眼睛、只读复核 12 条可证伪断言）发现 4 条文档不准确 + 2 条代码外的错误，
  其中最高危的就是 ⑧ 的大小写漏列 —— 由审计发现、我实测复现后修掉。审计还确认 `config.yaml` 零改动、
  新增行**未泄露**任何凭证（拿 9 个真实凭证值比对新增内容，命中 0 次）。

**⑫ 文档同步**
- `SKILL.md` 新增 **§0.5 多底座适配器契约**（三层契约 / 12 能力位 / `Unsupported` 铁律 / 新增后端五步 / 已知局限）；
  §0 的 `backend` 取值与「如何确认当前后端」改指向注册表；§9.6 的「项目 `阶段` …**不可读**」**作废**
  （关联现已可读，并补「同一对表可能有多条关联 → 须用 `column=` 指定列名」）。
- `config.yaml.example` 补 `wx.business_base` 说明与 fail-closed 警示。

**⑬ 已知局限（诚实记录）**
- `link_append()` 读-改-写**非并发安全**（SeaTable 无行版本号）
- `adapters/partdb.py` **至今未继承 `BaseAdapter`**，是侧挂集成，不在本契约内
- `version_of()` 只在基类定了契约，尚无后端实现（SeaTable 无行版本概念）
- `_minimal_yaml()` 遇到 YAML 列表**静默丢弃**（`watch_groups` 会变空 dict）；本机装了 PyYAML 故不触发
- `tests/test_crm_dispatch.py` 是脚本式测试（`unittest discover` 恒为 0 用例）→ `_link_single()` 非 `stub_mode` 分支零自动化覆盖
- `wx/wxmatch.py::_factory_biz_adapter()` 仍读 `adapter.server` / `.uuid` / `.base_name`（SeaTable 实例属性，非契约一部分）
- **未修**：`wx/wxmatch.py` 的 `DataService(lambda _name: _get_business_adapter()[0])` **吞掉路由参数**


### v1.9.0（2026-09-15）
> 本轮业主一次性提了四条需求（原话见文末），逐条落地并全部通过无头 Chrome / CLI 实测。

**① 甘特图三状态同轴并存**（原话：「甘特图中要显示三种状态，一个是实际的状态，第二个是合同需要的交期，
第三个是根据历史推算出来的交期。这三种状态。」）
- 旧做法是「有合同交期就画合同交期，**没有就用推算值替代**」（二选一，见 v1.8.9 ①）。
  业主本轮要求**三者并存**，目的是**对比合同交期比历史惯例紧还是松**。
- 数据结构：每条甘特条同时带 `due`（合同交期，未填为 `None`）与 `due_est`（历史推算交期，**恒有值**，
  `= 立项日期 + 历史中位工期`）。
- 视觉分层（**避免互相遮挡**）：
  - **实际进度** = 进度条**下半部**填充（`.gantt-bar{top:11px}`，轨道高 30px）。
  - **合同交期** = **实心菱形**（`.gantt-ms.due`），画在轨道**上半部** 10px 泳道。
  - **历史推算交期** = **空心虚线菱形**（`.gantt-ms.est`）。
  - tooltip 改成三行状态 + 一行**松紧差**：`slack = round((due − due_est) / 86400000)` 天（负 = 合同比惯例紧）。
- 刻度范围必须同时纳入 `due` **和** `due_est`，否则实心/空心菱形会被甩出画布（`allD` 补两段 concat）。
- 新增 `clampPct()` 把百分比夹在 `[0,100]`，防止推算交期早于刻度左界时菱形跑到画布外。
- `initGanttTools(...)` 新增第 5 参 `estDays`（此前 tooltip 里引用了不存在的 `histDaysText()`，本轮改真）。
- 🔴 推算交期**只读展示**，绝不写回 SeaTable（理由同 v1.8.9 ①）。
- 验收（无头 Chrome 真渲染断言）：**33 行 / 21 个合同交期实心菱形 / 33 个推算交期空心菱形 / 33 条进度条**；
  内联 JS `node --check` cockpit 2 段 + share 1 段全部通过；静态断言 9/9 ✅。
- 📌 共享页（`cockpit/build_share.py`）**甘特是自有 `renderGantt()`**（与 cockpit 不共用），故两边同改：
  `plans`/`gantt` 均加 `due_est`；生产进度表新增「**推算交期**」列（`≈` 前缀 `.appx`，未填合同交期显示 `.dash`「未填」）；
  `.gtrack` 高 26px、`.gbar{top:10px}`；新增 `.gms`/`.gms-due`/`.gms-est` 与图例；`#ganttBasis` 说明改写。

**② 微信图片离线解密 + OCR —— `wx/wxmedia.py`（新建）**
> ⚠️ **本条推翻了本技能此前写入文档的结论**：「图片拿不到字节 / 付款截图无法 OCR」**作废**。
> 根因：旧排查**看错了路径层级**（把 `xwechat_files` 父目录当账号目录，自然一个 `.dat` 都找不到）。
- 实测数据（2026-09-15）：`msg/attach/<md5(会话username)>/<YYYY-MM>/Img/` 下 **57,606 个 `.dat`、9.4 GB**，
  2026-09 单月 3,847 张。旧结论「attach 下 0 个文件」彻底作废。
- **三种加密格式**（按文件头区分）：
  | 格式 | 魔数 | 密钥 |
  |---|---|---|
  | V0 / 旧 XOR | **无魔数** | 整文件单字节 XOR |
  | V1 | `07 08 56 31 08 07` | **固定** AES key `cfcd208495d565ef` |
  | V2（本机主流） | `07 08 56 32 08 07` | **离线派生**（见下） |
- **V2 结构**：`[6B magic][4B aes_size LE][4B xor_size LE][1B 0x01][AES-128-ECB 段][16B 分隔尾][单字节 XOR 段]`；
  **总长恒等式 `file_size == 15 + aes_size + 16 + xor_size`** 是字节级精确的结构自检（用它判格式，比猜魔数靠得住）。
- **密钥离线派生**（**无需扫进程内存**）：
  - `code` = MMKV `key_<code>_*.statistic` 文件名首字段（本机 **1XXXXXXXXX**）；
  - `wxid` = 账号目录名**去掉 `_数字` 后缀**后清洗（本机 `wxid_xxxxxxxxxxxx_xxxx` → `wxid_xxxxxxxxxxxx`）；
  - `aes_key = md5(f"{code}{wxid}").hexdigest()[:16]` —— **取前 16 个 ASCII 字符直接当 16 字节密钥**，
    **不是** hex 解码（这是首次猜错的地方）；`xor_key = code & 0xFF`（本机 `0xXX`）。
  - **自证**：V1 固定 key `cfcd208495d565ef` == `md5("0")[:16]` → 同一派生式统一 V1/V2。
  - 交叉验证：`1XXXXXXXXX & 0xFF = 0xXX`，与早期用「末字节 ^ 0xD9」独立推出的值一致。
- **wxgf**：微信自研图片封装（**非 JPEG**），需调安装目录 `VoipEngine.dll` 的 `wxam_dec_wxam2pic_5` 转码。
- 命令：`doctor`（自检）/ `key`（打印派生密钥）/ `scan [--hours N] [--max N] [--ocr]` / `index`。
  产物落 `data/wechat_media/<YYYY-MM>/<md5>.jpg|png` + `data/wechat_media/index.json`。
- **端到端实测**：`scan --hours 72 --max 10 --ocr` → **扫 122 会话 / 解密 80 张 / 命中业务关键词 18 张**，
  其中读出一张**建行电子回执单全文**：
  > 付款人：示例科技（深圳）有限公司｜收款人：示例供应商A有限公司｜
  > **小写金额 ￥9,9XX.XX 元**｜用途：货款｜交易状态：银行受理成功
  `doctor` 全绿：数据根 ✓ / 账号 ✓ / code ✓ / `aes_key=XXXXXXXXXXXXXXXX` / `xor_key=0xXX` / 抽样解密 **5/5** / OCR 引擎可用。
- OCR 引擎：`rapidocr_onnxruntime`（**`C:\Python311` 有，managed 3.13 缺** → 跑微信命令一律用 `C:\Python311\python.exe`）。

**③ 新供应商群自动纳入监控 —— `wx/wx_watchlist.py`（新建）**
- 业主问：「如果我后面新加了供应商的群，它会自动识别吗？比如说我在群名称上加上公司的名字，
  或者是说供应商的名字什么的，然后在 seatable 表格上也加入对应的供应商名字。」
- 答：**会** —— 只要**同时满足三个前提**：① SeaTable 里登记了该供应商名；② 群名里含这个名（
  `watch_groups` 是**子串匹配**）；③ 跑过词表刷新。
- 机制（三步）：
  1. `wx/wx_watchlist.py refresh [--with-customers]` 从 SeaTable **供应商/客户实体**（复用
     `audit_wx_coverage.load_live()` + `collect_suppliers()`）取全量名字；
  2. `normalize()` **三层剥离**：城市前缀（`CITY_PREFIX`）→ 公司后缀（`COMP_SUFFIX`）→ 行业通用词
     （`INDUSTRY_WORDS`），再被 `STOPWORDS` 过滤、`MIN_LEN=2` 卡长度 → 产出 `entities` + `keywords`；
     写入 `data/wechat_intake/watch_auto.json`；
  3. `wechat_intake._wechat_cfg()` 变成**自动词表注入点**，把 `watch_auto.json` 的词**并进** `watch_groups`
     （`w["_auto_watch_n"]` 记录新增条数）；**三处谓词同时生效**（`_wx4_pull`、引擎B `pull`、`summary`）。
- ⚠️ **审计侧必须同步并表**：`audit_wx_coverage.load_watch_groups()` 也读 `watch_auto.json`，
  否则审计会把**已被自动纳入的群**误报成监控缺口。
- 首次实测：**43 实体 → 49 匹配词**；在真实群库中**新增覆盖 0 群**（现有手工关键词已兜住）——
  定位为**面向未来**的价值（以后加新供应商群才会体现）。词表质量健康：**单个词最多只命中 2 个群**（无过宽词）。
- CLI：`refresh [--with-customers]` / `show` / `check`。

**④ 自动化双班定型**（原话：「生产进度看板纳入每天晚上 7 点做大更新（抽取所有能调用的数据，
比如微信聊天记录。微信本地保存的文件等。特别要注意微信聊天记录里面的图片。）」
「早上 9 点做轻微的同步就好。（也就是收集头一天晚上 7 点到第二天早上 9 点前的微信群聊数据同步就好了。）」）
- **19:00 全量重扫**（自动化 `f7ce8e75-…`，更名「生产驾驶舱·每晚19:00全量重扫（含微信图片OCR）+发布」）
  prompt 重写为七节：词表刷新 → 全量同步（SeaTable + PartDB）→ **微信媒体抽取（含图片 OCR）** →
  AI 语义归纳 → 看板重建发布 → 当日复盘 → 播报。
- **09:00 轻同步**（自动化 `automation-1786757548346`，更名「生产驾驶舱·每日09:00轻同步（仅群聊增量）」）
  prompt 收窄为 5 步：`refresh` → `pull` → `summary` → 事件登记 → 轻量告警；
  **显式禁止重建看板 / 禁止发布**。
- 两条都是**更新**既有自动化（非新建）。

**⑤ 环境备忘（本轮踩到的）**
- **Bash 工具整体失效**：`dirname`/`cd`/`grep`/`head`/`tail` not found → 全部改用 Python 脚本 + `Glob`/`Grep`/`Read`；
  输出用 `sys.stdout.reconfigure(encoding='utf-8')`。
- **PowerShell 静默截断**：删 11 个临时文件只删掉 1 个（`exit 1` 无 stderr）→ 改用 Python `os.remove` 循环，11/11 成功。
- `pycryptodome` 未装 → 改用 `cryptography` 的 `Cipher/algorithms/modes`。
- **先跑 `py_compile` 不够**：改完 `cockpit/cockpit.py` 必须**真跑一次** `python cockpit/cockpit.py` 才能发现 `NameError`。


- ★★ **业主定下看板三条口径**（原话：「生产进度看板的数据。交期如果没有填的，以历史数据推算，
  然后当前进度根据表格实际的数据，也就是说每天晚上七点收集的各类数据为准。
  然后所有的排序以及状态在计划中为优先排序。」）

  **① 没填交期的 → 用历史数据推算（覆盖 v1.8.1 的「一律不推算」）**
  旧做法是把这些计划沉到甘特图底部的灰色虚线「待补交期」条，理由是当时的业主口径
  「暂时还没有，后期手补」——**该口径 2026-09-15 作废**。
  新做法：`推算交期 = 立项日期 + 历史中位工期`，照常画在时间轴上，用
  **虚线边框 + 名称后 `≈` 号 + tooltip 写明推算依据**与真实交期区分（`est=True`）。
  - 历史基线 = **已交付计划（状态∈`STATUS_DONE`）的 `花费天数`** 分位。
    2026-09-15 实测 **n=27 · 中位 28 · p75 37 · p90 49 · min 3 · max 94 天**
    （与 `domain/foresee.py` 的「立项→`交货时间（自动记录）`」口径**逐值吻合** 28/37/49，互为印证）。
  - 取**中位**而非 p75：交期是「典型多久能做完」，中位最无偏；p75/p90 作为保守上界写进 tooltip。
  - `hist_cycle()` 在 `compute()` 开头算一次，**全页共用**（甘特图与生产计划全表不会再各算一个数）。
  - 🔴 **推算值只读展示，绝不写回 SeaTable** —— 这些计划恰恰是因为「交期待收款后回填」的规则才留空
    （见 SKILL.md「交期以收款起算」），写回等于把业主的规则搞脏。

  **② 进度改为「表格实际数据」**
  业主：「当前进度根据表格实际的数据，也就是说每天晚上七点收集的各类数据为准」。
  → 进度不再按日期推算（那算的是「今天**该**干到哪」，不是「**实际**干到哪」），
  改读 **生产计划表「阶段」列的实测值**（`库存核对`/`备料中`/`贴片`/`组装`/`测试`/`改造中`/`已交付`…）。
  - 映射表 `STAGE_PCT`；匹配用「**最长键优先**，同长取进度更大者」——
    否则「组装料采购」会被「组装」抢走（判成 80% 而不是 45%）、「贴片料采购」会被「贴片」抢走。
  - 已交付恒 100%；阶段认不出时按 0 **低报**，绝不虚构。
  - 另把每条计划在 9 张环节表里的**实际记录数**（`plan_stages`，按 `row_id` 归属 ——
    链接列的 `display_value` 是产品名会重名，如 4 条都叫「蓝牙信标」）放进 tooltip，
    台账全空时一眼看出「进度是虚的」。

  **③ 所有排序统一「计划中」优先**
  `STATUS_ORDER` / `status_rank()`：计划中(含暂放) → 暂停 → 进行中 → 其它 → 已交付。
  甘特图、生产计划全表、项目全表都用这一套；甘特筛选档也按此顺序，并新增「计划中」按钮。
  例外：**应收口径差异明细表**仍按合同交期排（那是金额核对表，不是进度表）。
  甘特图刻度范围顺带把「今日」框进来，避免末条已交付时今日线被推出画布。

- 🔧 **顺带修掉一个静默 bug：适配器吞掉 `ctime`/`mtime` 列**
  SeaTable 的「创建时间 / 修改时间」类列（type = `ctime` / `mtime`）**不按列 key 回传**，
  而是作为**行级** `_ctime` / `_mtime` 给出（这类列的 key 恰好就是 `_ctime` / `_mtime`）。
  生产计划表的「**交货时间（自动记录）**」就是一条 **mtime 列**、`创建时间` 是 **ctime 列**。
  `adapters/seatable.py::list_rows` 早先 `if k in ("_id","_ctime","_mtime"): continue` 无条件跳过，
  于是**直连路径永远读不到这两列**（CSV 路径有，因为导出接口带真实列名）
  → `domain/foresee.py` 用 `交货时间（自动记录）` 算历史工期分位，在直连下会**静默全空**、风险雷达失效。
  修法：只要该 key 在列定义里对应一个业务列，就照常 `key2name` 映射回列名；没定义才当纯内部时间戳丢弃。
  （`_flat_cell` 本就支持 `ctime/mtime` 类型的 ISO→`YYYY-MM-DD` 转换，无需改动。）

- 📌 共享页（`cockpit/build_share.py`）同步：KPI「待补交期」→「**交期推算**」，
  甘特新增 `est` 虚线样式与说明段 `#ganttBasis`（写出样本数/中位/p75/p90 与算式），
  生产计划表交期列显示 `≈ 2026-09-28`，筛选档同步。
- 📌 验收（无头 Chrome 注入解锁后断言真实 DOM）：甘特 33 行、`data-est=1` 12 行、
  进度取值集合 `{10,30,92,100}`、阶段取值集合 `{库存核对,备料中,测试,改造中,已交付}`、
  项目全表与生产计划全表均「计划中/暂放」打头、页面无「待补交期」残留、两个页面的内联 JS
  `node --check` 零语法错误。


### v1.8.8（2026-09-15）
- ★★ **业主裁定「永久排除」131 个群** —— 上一版审计报告里列了 4 类「待确认」，
  业主批复原文：**「123不要，4出现这种情况，都是临时拉的群聊，都是可以排除的。」**
  ① **另一条业务线的群 ×34** —— 文具/礼品/化妆品/碳化硅渠道网，
     SeaTable、台账、微信摘要里零痕迹，与本公司业务无关；
  ② **疑似「客户新品/方案开发」群 ×9** —— 业主：「都是**临时拉的群聊**」；
  ③ **身份不明群 ×16** —— 资质代办 / 个人事务 / 学习群；
  ④ **72 个「name 就是 ID」的无名群**（`12307067401@chatroom`）
     —— 业主：「出现这种情况，都是临时拉的群聊，都是可以排除的」。
- 🔧 **落地方式（关键）**：新增 `EXCLUDED_GROUPS_EXACT` / `EXCLUDED_GROUPS_SUBSTR` +
  `excluded_reason()` / `is_excluded()`，把「裁定」变成**代码**而不是「报告里的一句备注」。
  两张表的内容**不入库**（群名能反推出业务关系），放 `config.yaml → entities.excluded_groups_*`：
  - `to_add`（建议补加清单）**过滤**被排除群 → 不会再被建议加进白名单；
  - `unknown_partners()`（表外主体反向检测）跳过被排除的群与主体 → 不再重复问「示例供应商AR是谁」；
  - 报告末尾新增 `🔒 业主已裁定排除的群` 段 + `--excluded` 全列开关；
  - JSON 输出新增 `excluded`（含 `by_reason` 与 `monitored_overlap`）。
- ⚠️ **两条维护纪律（写在代码注释里防手滑）**：
  1. **泛称一律精确匹配**：`硬件群`、`设备加工` 这类词用子串会误伤将来出现的同名真业务群，
     所以走 `EXCLUDED_GROUPS_EXACT`（`==`）；只有 `示例供应商AR`/`示例供应商AU`/`示例供应商AV`/`示例供应商AW`
     这四个「主体名后面总跟店名/版本号」的才用子串。
  2. **零重叠自检**：131 个群里**没有一个**被现行 68 条白名单命中
     （① 34/0 · ② 9/0 · ③ 16/0 · ④ 72/0）→ **`config.yaml` 无需增删**，
     白名单保持 68 条 / 实覆 162 群 / 零失效。脚本每次都会核对这条，
     若哪天变成非零，说明白名单被宽词误命中，需处理。
- 📌 顺带修正：脚本文件头两处**已作废的示例**（`示例供应商I→马达`、`示例供应商K→rtk基站`
  在 v1.8.7 已被业主纠正剔除），避免以后照抄。
- 📌 ④ 的补充数据：72 个无名群成员数多为 0~7 人，其中 6 个 ≥10 人（最大 23 人）；
  成员数大 ≠ 有业务价值，按业主裁定一并排除。


### v1.8.7（2026-09-15）
- ★★ **新认知（业主指出）：供应商名匹配不到群 ≠ 该供应商没群 —— 群可能是以「所采购的产品」命名的。**
  业主原话：「搜不到的那些可能是以所采购的产品命名的，比如示例供应商E是喇叭，示例供应商N那个是基站的外壳，
  示例供应商D是磁铁。」→ `tools/audit_wx_coverage.py` 的 `resolve()` 从两层扩到**三层**：
  ① 供应商名 → ② 前缀退化 → **③ 产品名（`PRODUCT_ALIAS`）**。
  实测印证：示例供应商D→`示例科技-磁铁`、示例供应商E→`示例科技-喇叭`、示例供应商N/示例供应商O→`防爆窄带基站外壳`、示例供应商P→`示例科技-充电线`。
- 🔴 **产品名是弱证据，必须过「独家性」关**（业主当场纠正一处）：
  「不会，**示例供应商F的按键是组装料，示例供应商G的是贴片料**」——「按键」被两家供，
  所以 `示例集团-硅胶按键`/`示例集团金属按键` **不是**示例供应商F的群。同批剔除 `示例供应商I→马达`（示例供应商J也供）、
  `示例供应商K→rtk基站`（示例供应商L/示例负责人乙各有一家）。
  ⚠️ **光靠 SeaTable 判不出独家**：示例供应商G压根不在 8 张采购表里 → 纯数据驱动会误判。
  故 `PRODUCT_ALIAS` **人工维护、宁缺勿滥**，产品名命中单列 **A2 档（弱匹配·建议确认归属）**，
  不并进 A；另有 `PRODUCT_DENY` 排除「群名里另有主体」的情况
  （`示例集团-示例供应商M 基站外壳` 的供货方是示例供应商M → 不算示例供应商N的）。
- 🆕 **白名单 54 → 68 条（实覆 136 → 162 群，零失效）**，按业主三问扩张：
  - **工艺工序群**（业主点名`外壳` `镭雕` `治具`）：`小卡外壳`、`防爆窄带基站外壳`、`镭雕`、`治具群`；
  - **产品/料件群**（第 ③ 点延伸）：`胸卡` `胶水` `报警器` → `智能胸卡`、`1193胶水`、`报警器电池定做`；
  - **方案商 / 技术服务对手方**（业主：「新开发的东西也会在这些群里讲，到时候可能会分配到项目上」）：
    `示例方案商A`×4(UWB方案/抄板/模具) · `示例方案商B`×7(示例芯片品牌AMCU/示例蓝牙品牌B蓝牙/夜光照明) ·
    `示例方案商C`×4(打标机/测光表/IP/加密) · `示例方案商D` · `ExampleVendor1`(设备维修) · `ExampleVendor2`(RFID) ·
    `示例供应商BA`(示例供应商BA) · `示例内部群A`。
- ⚠️ **`技术` 这条关键词不要删**（业主明确）：技术群里在讲**返修**，也在讲**公司新开发的需求**，
  为降噪删掉等于丢掉需求与返修两条输入。§11.4.2 原「降噪建议去掉技术」已作废。
- 📌 **类 1 供应商最终判定**：已监控 33 · **A2 产品名命中 4** · 无群 10 · 购买平台 5。
  C 类余 10 家：示例供应商Q · 示例供应商B · 示例供应商C · 示例供应商K · 示例供应商F · 示例供应商I · 示例供应商R · 示例供应商S · 示例供应商T · 示例供应商U。
- 📌 **未纳入（等业主确认）**：**另一条业务线的群 ×34**（跨文具/礼品/化妆品/碳化硅，成员 5~13，
  SeaTable/台账零痕迹，量大未擅自纳入）；另有一批资质代办类主体（×5、×2、×2）与若干身份不明群、
  疑似客户**新品/方案开发群**（看名字像「新开发的东西会讲」那类）。
  完整群名见 `config.yaml → entities.excluded_groups_*`（不入库）。
- ⚠️ **群库自身缺口**：`groups.json` 386 条中 **72 条只有 `@chatroom` ID、无群名** → 无法归类，
  只能按 ID 纳入监控。


### v1.8.6（2026-09-15）
- ★ **口径修正（业主指出）**：关键词 `示例集团/示例科技/采购/商务/技术` 命中的**不止供应商群**，
  而是**三类业务群** —— ①供应商群 ②**客户群** ③**客户的技术服务/售后群**。
  只看供应商会漏掉客户侧与售后侧。分桶定义与实体来源见
  `references/wx-intake-and-check.md` §11.4.2。
- 🔴 **关键坑：客户实体不在 CRM 表里。** `客户档案表 / 销售线索表 / 客服线索分配表 / 合同信息表 /
  开票记录表 / 售后服务记录表` **全是测试数据**（`北京某信息系统技术有限公司`、`13711111111`、
  `发票抬头测试`）。**真实客户在 `项目.项目` 列**，格式 `客户（渠道）` 或 `客户-产品说明`，
  常与产品描述粘成长串，需 `cust_core()` 清洗 + `CUST_ALIAS` 人工别名表
  （项目表写「客户I」，群名只写「客户I」）。
- 🆕 `tools/audit_wx_coverage.py` 升级为**三类审计**：新增 `--only supplier|customer|service`、
  `--buckets`（五桶分类 S 供应商 / C 客户 / A 客户售后技术 / I 内部 / O 其他 / N 噪音）、
  `CUST_ALIAS`、`SVC_KW`、`counterparties()` + `unknown_partners()`（**反向检测**：
  从群名拆对方主体，凡客户/供应商都认不出的列为「表外主体」）。
- 📌 **实测（三类）**：
  - 类 1 供应商：已监控 **33** / 购买平台 5 / 无群 14。
  - 类 2 客户（`项目` 36 条 → 20 家）：已监控 **13** / 无群 7（客户H·客户S·客户D·
    客户T·客户L·客户M·客户G）。⚠️ **表外客户 8 家有群却无项目**：客户U·客户W·
    客户X·客户V·客户Y·客户Z·客户AB·客户AA → **缺口在台账侧不是监控侧**。
  - 类 3 客户售后/技术：15 个业务相关群，**已监控 15**（本轮补齐）。
  - 五桶：供应商群 34/34 · 客户群 14/14 · 售后群 23(18) · 内部群 9(5) · 其他 189(59) · 噪音 117(6)。
- 📌 **白名单 48 → 54 条，实际监控 130 → 136 / 386 群，零失效**。本轮补 6 条：
  `客户AC 示例项目群A`、`UWB三融合工卡[外部]`（客户侧）、
  `示例客户群B`、`示例客户群A`、`RTK+UWB 标书`、
  `示例供应商BA售后群`（售后台服务侧）。
- 📌 **反向检测发现 33 个表外主体**（有群有对接、SeaTable 没登记），其中明显的客户：
  客户U / 客户V / 客户W / 客户X / 客户Y / 客户Z / 客户AA / 客户AB / 客户AC / 客户AD /
  **示例方案商B ×7 群** / **示例供应商AU ×5 群**（后两家待确认身份，尚未纳入监控）。

### v1.8.5（2026-09-15）
- ★ **关键认知：`watch_groups` 是「子串匹配」而不只是精确群名。** 三处代码用同一谓词 ——
  `wx/wechat_intake.py` 的 `_wx4_pull:267`、引擎B `pull:517`、`summary:850`：
  `g["name"] in watch or g["username"] in watch or any(w in g["name"] for w in watch)`。
  **所以白名单里可以直接写关键词**（写「示例集团」＝监控所有含「示例集团」的群，且新群自动纳入），
  不必维护上百个群名。代价：词越短越易误伤（`技术` 会带进外部培训群）。
- 🆕 **重写 `tools/audit_wx_coverage.py`**：改为**直连 SeaTable**（`--csv` 可离线回退）+ 四类判定
  `A 有群·已监控 / B 有群·未监控 / C 无任何群 / D 购买平台·非物料`；新增
  `PLATFORM`（淘宝/天猫/京东/拼多多/1688/立创/示例采购平台A/得捷/顺丰/财税…）、`ALIAS`（全称→简称人工别名）、
  前缀回退匹配（`示例供应商D`→群`示例供应商D-…`）、`--groups`（列出实际监控的全部群）、
  `is_watched()`（与 `wx/wechat_intake.py` 谓词对齐，含关键词）、白名单条目有效性校验。
- ⚠️ **踩坑修正**：首版把 `发货清单.快递单号` 当成供应商列 → 抽出 150 个「供应商」、
  C 类塞满 `JDVC…/SF…/KY…` 运单号。**该表整表排除**；供应商来源收窄为 8 张表。
- 📌 **实测（供应商侧）**：8 张表 45 个取值 / 43 家主体 → **25 家有对应群**（此前只监控 5 家）、
  **15 家搜不到任何群**、**3 家是购买平台**。**IC 是重灾区**：12 家 IC 供应商此前无一群在监控
  （示例供应商V 12 次、示例供应商W 6 次、示例供应商X 5 次、示例供应商Y 5 次…）。20 家 / 25 个群已补入白名单。
- 📌 **实测（关键词侧）**：加 `示例集团 / 示例科技 / 采购 / 商务 / 技术` 5 条关键词 → 命中
  78 / 39 / 6 / 17 / 31，去重 **124 群**；加 6 个不含关键词的老群 → **实际监控 130 / 386 群**（此前 43）。
  白名单共 **48 条，零失效**。
- 📌 **顺带查出的数据缺口**：`20260911-001 客户A（山东）-UWB定位工卡及信标`（合同 ¥126,600、
  实收 ¥88,620）**没有任何生产计划关联它** → 既不进甘特图也不计生产进度，而群里 09-10 已在催订料赶交期。
  另有 4 条在产计划 9 个环节记录全空（详见工作区交付的《在产计划台账补录清单》）。
- 📄 文档：`references/wx-intake-and-check.md` §11.4.2 全面重写（含子串匹配认知、`--groups`、加群后必做的校验）。

### v1.8.4（2026-09-15）
- 🆕 **白名单覆盖自查** `tools/audit_wx_coverage.py`：把「贴片厂 / 组装厂 / 物料供应商」这些业务实体
  逐个拿去比对微信监控白名单，输出 **已监控 / 有群未监控 / 无群** 三态矩阵。实体来源＝
  `贴片生产记录.贴片厂`、`组装记录.组装厂`、5 张采购表的 `供应商` 列；匹配＝名称去后缀后取
  `{全名,前3字,前2字}` 关键词命中群名；`GENERIC`（深圳/上海/科技…）与噪声群（淘宝/顺丰/福利…）已排除。
  支持 `--min-records N` / `--json out.json`，只读。
- 📌 **实测暴露的真缺口（2026-09-15）**：白名单 14 群 / 群库 386 群下，**示例供应商AX是贴片记录最多的一家
  （8/12 条）却两个群一个都没监控**；示例供应商AE**商务群**、示例供应商AC**对账群**漏；物料供应商
  **有群未监控 32 家、已监控仅 4 家**（空循环/示例供应商J/示例供应商AC/示例供应商AE），记录数最高的漏网是
  示例供应商V(IC 12)、示例供应商W(IC 6)、示例供应商X(IC 5)、示例供应商Z(成品 5)、示例供应商AA(成品 5)、示例供应商AB(组装料 5)。
- 📌 **为什么覆盖比匹配更值得定期查**：在产 6 条生产计划中 **4 条的 8 个环节记录全空**，
  台账里根本没有在产进度 → 「在产走到哪一步」**唯一可得渠道就是厂/供应商微信群**，漏一个厂＝
  该厂的活儿在驾驶舱里完全不可见。文档见 `references/wx-intake-and-check.md` §11.4.2。
- 🔎 **顺带发现的数据漂移**：本地 `data/生产计划.csv`（09:03 快照，34 行）与云端实时（33 行）不一致——
  `20260716-001` 已转已交付、`20260706-001`（客户A UWB信标 24 个）**云端已删除**。驾驶舱直连云端不受影响，
  但走 CSV 的脚本（`domain/foresee.py` 等）会用旧数，需 `python sync/seatable_sync.py` 校准。

### v1.8.1（2026-09-14）
- 🆕 **项目矩阵板块**（见 §9.5）：项目全表 `sec-PT`（36 行全字段）+ 生产计划全表 `sec-PL`（34 行）+ 流程思维导图 `sec-MM`（7 张 XMind / 531 节点，可折叠 SVG 水平树）。注册到 `production`（项目经理）与 `boss` 角色，默认进首屏。新增 `tools/extract_mindmaps.py`（XMind → `data/思维导图.json`）。
- 🐛 **修直连路径两处静默错误**（见 §9.6，此前导致驾驶舱大面积数字失真）：
  - `adapters/seatable.py` 新增 `_cell_meta()` / `_flat_cell()`：`GET /rows/` 返回的 **select 选项 id** 翻译为选项名（此前状态显示 `58668`、KPI 在产/计划/已交付恒为 0）、**ISO 日期**截为 `YYYY-MM-DD`。
  - `cockpit/cockpit.py::_date()` 支持 ISO 带时分秒/时区（此前 strptime 全部失败 → **甘特图为空**、剩余天数为 null、交期达成率 N/A、现金流全 0）。
- 🐛 `receivable_list.sort(key=...)` 对空合同交期抛 `TypeError: '<' not supported between 'NoneType' and 'str'` → 排序键改 `str(x.get("due") or "")`；`proj_overview`/`wip` 的 `due` 改 `or ""`。
- 🆕 **甘特图「待补交期」**：13/34 条计划无合同交期（且无其它可用日期字段）。业主口径＝「暂时还没，后期手补」→ **不推算、不猜日期**，沉到底部单列灰色虚线「待补交期」条（`pending=True`），图注写明条数；补录后自动落到时间轴。`model["gantt_pending"]` = 条数。甘特覆盖 0 → 34 条（21 条真实排期 + 13 条待补）。
- 🧪 无头 Chrome 实测：7 图切换 / 折叠（root 85→1→85）/ 搜索命中 / 缩放 全部正常，**0 JS 报错**。
- 🔢 **KPI 口径修正**：`p_planned` 现含 `"暂放"`（业主口径归入「计划中」），修掉 1+10+22=33 ≠ 36 的凭空消失。
- 🆕 **应收口径对照** `model["recv_check"]`（见 §9.7）：把「表内待收」(SeaTable 公式列) 与「应收」(看板现算＝合同总价−实收) **两个数并列**摆出，并逐项列出差在哪、差多少、成因。实测差 ¥150,043，**全部来自 3 个项目**（2 个待收列为空实际仍有未收 + 1 个 ¥2 舍入）。
- 🆕 **对内共享页** `cockpit/build_share.py`（见 §9.8）：生成**只含项目进度 / 生产进度 / 甘特图**的独立单页 HTML（35 KB，无口令、无任何金额/成本/供应商/微信数据），用于发给公司内部同事。已发布为在线链接。
- 🐛 `main()` 开头把 stdout 切 UTF-8 —— Windows 控制台默认 GBK，末行 `print` 里的 `¥` 抛 `UnicodeEncodeError` 会让生成器**退出码=1**（HTML 其实已写好），自动化会误判成失败。

### v1.8.2（2026-09-15）
- wxmatch v1.9：新增第 4 类「到货/发货 ↔ 采购在途行」核对（`scan_arrivals`，供应商名含
  别名唯一命中=高置信并预填「状态→已到货」意图）；新增 `apply [--dry]` 自动写库通道——
  只碰「待确认+高置信+有预填意图」的行，复用 Intent+adapter 链路，幂等（成功标记
  「已自动写入」、失败回退「待确认」），scan 保持只读。
- 晚 19:00 自动化从「风险雷达+群聊日报」升级为「当日复盘」：新增 C 段四类交叉核对
  （wxmatch scan → apply 高置信 → 未闭环清单），合并推送企微。
- 测试：test_wxmatch.py 新增测试 7（到货核对：唯一命中/问句排除/意图生成）与
  测试 8（apply 边界：仅高置信待确认、中置信不写、已处置不重写）。

### v1.7.0（2026-09-03）
- 🆕 **风险预测引擎**：新增 `domain/foresee.py`，从「事后告警」升级为「事前预测」——
  - **合同倒排**：以 24 个已交付计划的**真实工期**（立项→交货，中位 24 / p75 33 / p90 49 天）为基准，对每个在制计划算剩余天数 vs 历史分位，输出 已逾期/高风险/偏紧/正常 四档判定 + 各环节（BOM核对→IC/PCB采购→组装料采购→贴片组装→测试发货）最晚开始日，「必须立刻执行」清单。
  - **供应商交期画像**：5 张采购表 承诺交期 vs 实际交期 按类别/供应商统计偏差（样本 86 条：组装料平均 +29 天是最不稳环节，IC 最准 +0.2 天），自动生成采购 buffer 建议；缺料 ETA 计算时按类别自动加 buffer。
  - **缺料预警**：PartDB BOM 缺口 × 在途采购（状态∈已下单/已付款-未到货/未下单，ETA=下单日+承诺+buffer），按产品名/编号关联生产计划，输出 必须立刻下单/在途来不及/在途可覆盖 三档结论。PartDB 项目名与生产计划产品名非同一体系，精确→前 6 字模糊匹配，匹配不上诚实标注「未关联生产计划」。
  - 产出 `data/foresee.json`，`python domain/foresee.py` 一键重算，终端打印三段风险摘要。
- 🖥 **驾驶舱「风险雷达」section**：老板/生产/采购页接入（`sec-FC`）——合同倒排表（环节最晚开始日红标）、供应商画像表（类别 buffer + 风险供应商徽章）、缺料预警表（缺口×在途×结论）；已逾期/高风险/必须立刻下单自动进「下一步行动建议」（`cat: "risk"` → 跳转 FC section，CAT_SEC 已登记）。
- 🧪 `test_smoke.py` 187 项断言全过（KNOWN 集合同步补 `risk` 类别）。

### v1.7.1（2026-09-03）
- 🆕 **预测自我学习闭环**：
  - **预测台账** `data/预测台账.csv`：每次计算自动落当日预测快照（同日同计划同类型去重覆盖），跨天留痕。
  - **`review` 复盘**：预测 vs 实际交货对照——预警(高风险/偏紧)+晚了=预警正确；预警+没晚=误报（可容忍）；**正常+却晚了=漏报（逐条点名）**。预警准确率随台账积累成为硬数字，环节提前量可据此校准。
  - **`ask` 对话追问**：`python domain/foresee.py ask <计划编号|产品|供应商|类别>` 一问即答——计划判定+五环节最晚开始日+缺料在途 / 供应商画像 / 类别 buffer。
  - 已挂每日 9 点自动化（步骤 2.6），漏报>0 早报点名。

### v1.6.2（2026-09-03）
- 🆕 **消息↔SeaTable 核对引擎**：新增 `wx/wxmatch.py`，把微信情报从「归纳总结」升级为「结构化对账」——群消息里的**收款**（已打款/到账 20+ 词 + 金额 ↔ 项目「待收」±2% 容差）、**新下单**（↔ 项目表客户名，匹配不到提示漏立项）、**客户合同 PDF**（磁盘明文文件名 ↔ 项目表合同列，客户名+产品词双维度 ≥2 词重叠）、**供应商合同**（↔ 5 张采购记录表，`SUPPLIER_ALIASES` 别名归一字之差）四类逐条核对，台账落 `data/核对结果.csv`。
- 🔍 **微信 4.x 文件消息数据源破案**：type=49 数据库 content 是加密容器解不出 XML、compress_content 为空，但磁盘 `msg/file/月份/` 下**文件名是明文**（近 60 天 472 个 PDF）——核对引擎走磁盘扫描。附件（`附件二…`）排除、重传 `(1)(2)` 后缀 canon 去重，65 → 36 条噪声清干净。
- 🏷 **我方主体识别**：文件名含自家公司名义的销售合同（客户名在 PDF 内文）→ 低置信待人工，不刷「漏立项」误报；「蓝牙信标」单产品词几乎全项目命中 → ≥2 词重叠门槛 + 项目名含原词优先排序。
- 🐞 **引擎 A 探测 bug 修复**（`wx/wa_db.py`）：受限执行环境 `APPDATA` 环境变量为空导致漏扫 Roaming 配置 → 误报「未找到微信数据库目录」。补 USERPROFILE 兜底后 19 库 380 群恢复可读。
- 🔒 **铁律：只读核对绝不自动写库**——高置信收款生成预填意图 JSON（复用 wechat_intake approve 链路），人确认后才写项目「实收」。
- 🧪 新增 `test_wxmatch.py`，33 项离线断言全过（金额提取含万元换算/千分位/年份过滤、双维度客户匹配、容差、事件扫描、合同正则、供应商别名），测试数据落临时目录不污染真实台账。
- 🖥 **驾驶舱接入**：新增「消息↔SeaTable 核对台」模块（老板/生产/销售页）——待核对表（类型/置信度徽章）、分布统计、处置指引；高置信收款进「下一步行动建议」红字置顶。
- 📦 `sync/sync_expert.py` 清单补 `wx/wechat_intake.py`/`wx/wxmatch.py`/`test_wxmatch.py`/`wx/wa_db.py`（此前专家副本一直缺微信引擎，装了专家拿不到该能力）。

### v1.6.0（2026-09-03）
- 🆕 **原料行情监控**：新增 `domain/commodities.py`，跟电子产品生产常用的**上游原料**价格——金/银/铜/锡/铝/镍 6 种金属 + PP/LLDPE/PVC 3 种石化代理指标，全自动；ABS/PC/PS 3 种塑料现货走人工录入。统一入口 `python domain/market.py raw <子命令>`。
- 📡 **零凭证数据源**：实时行情走新浪期货 `hq.sinajs.cn`（**无需 API key**，GBK 编码，需带 `Referer` 头，一次请求取回全部品种）；历史 K 线走东方财富 `push2his`（新浪日 K 线接口已下线，返回 `Service not found`）。模块内**不存任何 key**。
- ⚖️ **同口径环比（核心设计，易踩）**：期货「连续合约」与「具体合约」（如 `au2612`）是**两个口径**，环比时只跟**同口径的上一条**比。若混着比会算出假涨跌——和元器件「串渠道假涨跌」是同一个坑。`_recalc_pct()` 补历史后按日期重算，口径字段写入 CSV 便于追溯。
- 🧩 **塑料数据如实交代**：ABS/PC/PS 是石化下游**现货**，无公开免费 API（生意社/卓创/中塑在线都是付费墙）。本版不编造数据，改用 PP/LLDPE/PVC 期货作**上游石化链代理指标**，并在 CSV 里标注口径为「代理」。架构预留 `source` 适配器位，日后接同花顺 iFinD 不用返工。
- 📈 **sparkline 走势条**：`raw show` / `raw trend` 用 `▁▂▃▄▅▆▇█` 字符画最近 N 天走势，**依赖等宽字体**（HTML 演示页已加 `.spark` 样式）。
- 🧪 新增 `test_commodities.py`，22 项离线断言全过（人工录入环比、同口径隔离、sparkline、品种表完整性），测试数据落 `tempfile.gettempdir()` 不污染真实 CSV。
- 🖥 **驾驶舱接入**：新增「原料行情（上游成本 · 金属/塑料）」模块（老板/采购页），最新价 + 区间涨跌 + SVG 走势 + 口径徽章；波动告警按幅度降序，前 2 条进「下一步行动建议」（中优）。阈值与回看天数与 CLI 同读 `commodities` 段，单一真源。
- 🧩 **现货源适配器**：`_spot_adapter()` 预留 ABS/PC/PS 现货源接口，目前内置表为空（无免费源，不编造数据）；`fetch` 对人工品种明确提示录入方式，绝不静默跳过。接 iFinD 只需注册取价函数。
- 🐞 **顺手修掉两个历史 FAIL**：test_smoke 的 KNOWN 集合补 `wechat`/`market`（v1.3 起就漏登记）；SKILL.md v1.4.5 版本记录里的 31 个真实群名（供应商/客户名单）与 manual.md 示例里的真实供应商名脱敏。150 项检查全过。

### v1.5.2（2026-09-02）
- 🔍 **得捷 401 破案**：用户贴开发者后台截图（App 状态 Approved、五个 API 全 Enabled）质疑「不是显示正常吗」。真相是 **App Approved ≠ 端点能调** —— 要看订阅列表里有没有你调的那个产品。用户订的是 **ProductInformation V4**，代码却在调 Search v3，一律 401。→ **改代码调 V4**，不要求用户改订阅。
- 🔀 **`domain/suppliers.py` 重写为 V4/v3 双实现**：`lookup()` 分发到 `_lookup_v4()` / `_lookup_v3()`，config 加 `api_version: v4`（默认）。**用 V4 keyword 端点**（价/库存/中文生命周期全有），**弃用 productdetails**（2-legged 下库存恒 0，US/CN 站都试过）。V4 语言码是 `zhs` 不是 `zh`，config 写 `zh` 自动映射。
- 🎯 **前缀变体命中**：查 `2SK3541` 命中 `2SK3541T2L`（T2L 是包装编码），desc 加 `[近似命中→...]` 前缀，不误报精确匹配。
- 🏭 **两渠道交叉验证首次兑现价值**：`2SK3541T2L` 得捷标 EOL 停产、贸泽「无报价不备货」，两边对得上；`sync` 端到端**自动触发首个停产预警**。

### v1.5.1（2026-09-02）
- 🚪 **三道省配额闸门**：① 本地预筛 `_looks_like_mpn()` 判掉内部料号/规格描述（实测拦 7/25）；② 未知缓存 `data/.cache/unknown_mpn.json`（TTL 30 天，实测再拦 17/25，第二轮只剩 1 个发请求）；③ 节奏到期跳过。闸门计算**移到 `--dry-run` 之前**——此前预览「将查 25 个」实际只查 1 个。
- 🐞 **空价不写库（真 bug）**：命中但 `price_cny` 为空的绝不写快照，否则这条废记录会成为「上次快照日期」，把该型号在整个复查间隔内屏蔽掉。NRND/EOL 例外。已清理 `2SK3541` 污染记录（备份 `.bak-20260902`）。
- 🧹 错误信息去重汇总（同一句订阅指引此前刷 78 遍）、`_brief_err()` 压短长错误、`lookup` 库存 `None` 显示 `—`。

### v1.5.0（2026-09-02）
- 🆕 **代理商 API 自动查价**：新增 `domain/suppliers.py`，接入得捷（DigiKey API v3，OAuth2 client_credentials + `Search/v3/Products/{mpn}`，locale 头指定 CNY/CN）与贸泽（Mouser Search API v1，`/search/partnumber`，**一次最多 10 个型号**，代码自动分批省配额）。统一吐出 `{price, currency, price_cny, stock, lifecycle, url}`，生命周期文案归一到「在产/NRND/EOL停产/未知」。
- 💱 **默认人民币 ¥**：返回原始币种 + 折算 `price_cny`；汇率优先当日缓存 → 免费汇率接口 → `market.fx.static` 静态兜底，来源写进备注列便于追溯。
- 🔑 **凭证纪律**：只从本地 `config.yaml` 的 `market.api_keys` 读取（已 gitignore），仓库只有 `config.yaml.example` 空占位符，clone 的人自己申请。日志/报错一律脱敏（前 4 位）。**只读**，绝不调下单接口。
- ⏱ **自适应节奏**：按「库存电子料数量」（`partdb_snapshot.json` 的 `part_count`，当前 369）自动选复查间隔——≤100 种每 7 天 / 101~300 种每 15 天 / >300 种每 30 天；逐型号比对上次快照日期，未到期跳过。`market.cadence` 写死数字可关闭自适应，`cadence_tiers` 可自定义阈值。
- 🆕 `domain/market.py` 三命令：`lookup`（只查不写）、`compare`（多源比价，标最低/最高/差价）、`sync`（批量拉价写快照，支持 `--dry-run/--limit/--force`）。
- 🐞 **修掉串渠道假涨跌**：多渠道各写一条快照时，涨跌幅原本拿「同型号上一条」比，会把得捷价跟贸泽价对比，渠道差价轻易超 10% 阈值刷出假告警。改为**有渠道时只跟同渠道的上一条比**。
- 🧪 新增 `test_market_sync.py` 离线回归测试（假数据跑通写库/跳过/强制重查，不联网不污染真实 CSV）。

### v1.4.5（2026-09-01）
- 🎯 **监控群选择工作流固化**：监控范围属于用户偏好配置，**必须先列候选让用户勾选，禁止默认替用户决定**。标准流程：`python wx/wechat_intake.py groups` 列出全部群（380 个，缓存到 `groups.json`）→ 按业务关键词（生产/贴片/组装/供应商/客户）筛出候选 → 用户确认后写入 `config.yaml` 的 `wechat.watch_groups` → `python wx/wxwatch.py once` 验证。
- 📈 **监控范围 11 → 31 群**（用户确认后扩容）：按业务关键词分四类——生产/组装/贴片、IC/物料/供应商、客户/项目等共 31 个群（具体名单在本地 `config.yaml` 的 `wechat.watch_groups`，不写入本文档）。客户群入列后，超期项目（A2 规则）与群聊催货情报（高危关键词）形成交叉印证。
- 📌 群名含空格/特殊字符（如含公司名与项目号混排的群名）直接原样写入 YAML 列表即可，匹配逻辑同时支持群名精确匹配、群 ID 匹配和子串包含。

### v1.4.4（2026-09-01）
- 📝 **新增 `wx/wechat_intake.py summary` 群聊摘要**：按时间窗口（默认 24h）回溯任意群的完整对话，输出统计 → 发言分布 → **需关注**（交期/价格/供应/决策/风险五类关键词自动标注）→ 正序对话记录（含图片/文件等非文本标注）。支持 `--group`（部分匹配、可多次/逗号分隔）、`--hours`、`--limit`、`--all`、`--json`、`--out`。这是 4.x 上替代已失效的 WeChat-Summary 类 GUI 工具的能力。
- 🐞 摘要人名解析补兜底：只用 `member_names.json` 会漏掉非好友/不活跃成员（显示成 `wxid_xxx`），改为「群成员表 → `wdb.get_nickname()`」两级解析（实测把 `wxid_xxxxxxxxxxx` 解成 `示例昵称`）。
- 🐞 剥掉微信正文里冗余的发送者账号前缀。分隔符是**换行不是空格**（`wxid_xxx:\n正文`），全角冒号也兼容。
- 🐞 过滤 `type=="系统消息"` 与 content 为 `[文本]` 的解析失败空占位（此前会把撤回提示当消息输出）。
- 📖 §11.1 新增微信命令速查；README 补充 venv 依赖陷阱与「WeChat-Summary 类工具在 4.x 上必死」的结论。

### v1.4.3（2026-09-01）
- 🐞 **修复 `update_row` 静默失败（高危）**：`PUT /rows/` 传**列 key** 时 SeaTable 返回 `{"success":true}` + HTTP 200，但数据**不落库**，不报错、不提示。实测必须用**中文列名**才生效。此前 `_row_with_keys()` 把列名全部转成 key，导致**所有 update 操作实际都没写进去**，而调用方看到的是 OK——已改回直接传列名，`_row_with_keys` 保留但 update 不再调用。
- 📌 附带确认：`append_row` 同样按中文列名匹配（传 key 会 `inserted_row_count=0`）；`batch-update-rows` 端点在本 Base 返回 404，不可用。
- 🧭 新增 §12「在自定义脚本里调 adapter」踩坑记录（auth 时机、选项 ID 读取、long-text 列解析）。

### v1.4.1（2026-09-01）
- 🐞 **修复 `update_row` 静默失败（高危）**：`PUT /rows/` 传**列 key** 时 SeaTable 返回 `{"success":true}` + HTTP 200，但数据**不落库**，不报错、不提示。实测必须用**中文列名**才生效。此前 `_row_with_keys()` 把列名全部转成 key，导致**所有 update 操作实际都没写进去**，而调用方看到的是 OK——已改回直接传列名，`_row_with_keys` 保留但 update 不再调用。
- 📌 附带确认：`append_row` 同样按中文列名匹配（传 key 会 `inserted_row_count=0`）；`batch-update-rows` 端点在本 Base 返回 404，不可用。
- 🧭 新增 §12「在自定义脚本里调 adapter」踩坑记录（auth 时机、选项 ID 读取、long-text 列解析）。

### v1.4.0（2026-09-01）
- 🌉 **`wx/wxwatch.py` 实时哨兵（耳朵）**：基于 wxengine Listener（1 秒轮询 + WAL 增量 + 自动发现新会话）监听 11 个监控群；关键词两级——高危（交期/延期/涨价/停产/缺货/催货等 24 个，命中即写通知发件箱）与一般（价格/库存/到货/进度等，仅登记事件）；`watch` 常驻 / `once --minutes N` 低频扫描 / `status` 状态。事件自动进「微信事件.csv」待确认，不自动写业务表。
- 🧠 **`workflows/alerts.py` 异常检测引擎（神经）**：A1 交期逼近（≤7天未完货）/ A2 项目已超期 / A3 逾期应收 / A4 采购在途 / A5 计划停滞（超2周）/ A6 行情异动（±10%）与 NRND/EOL / A7 数据体检（空状态、#VALUE!）。输出 `data/alerts.json` 供摘要和自动化消费。首跑即挖出 13 个高危（5 个超期项目 + 8 笔逾期应收，最长 133 天）。
- 📋 **`workflows/daily_brief.py` 站会摘要（嘴巴）**：合成异常+微信情报待确认+业务面（在产/待收/昨日发货）+行情异动，输出完整版 `daily_brief.md` 和 200 字精简版 `daily_brief_short.md`，`--push` 写发件箱。
- 📬 **`workflows/notify.py` 发件箱（进程解耦触达）**：生产者只写 `data/wechat_intake/notify_outbox.json`；AI 会话 `dump` 取件 → agent-mail 发送 → `mark-sent`。实测全链路闭环（邮件已发出）。
- 🤖 **每日 9 点自动化扩到 8 步**：同步 → 异常检测 → 站会摘要 → 驾驶舱 → 发布 → 邮件通知 → 播报（含高/中异常数）→ 口令清单。
- 🚀 **微信情报引擎A：微信 4.x 直读**（`wx/wa_db.py`，vendored 自 PyPI `wechatauto-replica`）：直接解密 `xwechat_files/db_storage` 的 SQLCipher4 加密库，主密钥从运行中 Weixin.exe 进程内存提取（Config.Cipher 扫描 + cfg 派生 + HMAC 强校验），微信保持登录即可，彻底告别只支持 3.x 的 win-wechat-summary（PyWxDump 系已因律师函全面下架）。主密钥缓存到 `data/wechat_intake/master_key.json`（已 gitignore），解密库缓存 + WAL 增量合并，二次拉取仅 ~8 秒。
- 🔄 **`wx/wechat_intake.py` 双引擎 pull**：A（4.x 直读，主路径）失败自动回退 B（merge_all.db）；书签按 sort_seq 毫秒续读；群成员昵称解析（1 万人映射，非好友也显示昵称）；`config.yaml` 新增 `wechat.db_dir` 配置项。
- 🐎 **实测**：379 群首拉 860 条（28 分钟，含全量解密 855MB），配置 `watch_groups` 盯 11 个生产群后日常拉取秒级完成。

### v1.3.2（2026-08-31）
- 🚀 **新增 `cockpit/publish.py` 驾驶舱发布器**：把本地生成的驾驶舱 HTML 覆盖发布到 WorkBuddy 团队资料库，固定链接 + 服务端协作者权限（owner/editor/reader）+ 自动版本历史。首次 `--setup --space-id <空间ID>` 发布并回写 `config.yaml` 的 `publish` 段（space_id/node_id/url，已 gitignore），日常一条 `cockpit/publish.py --token-stdin` 覆盖更新、链接不变；`--status` 查看目标；发布失败保留本地 HTML 兜底（退出码 2，自动化可识别为"仅发布失败"）。
- 🤖 **每日 9 点 / 每周一 9:20 两条自动化追加发布步骤**：驾驶舱重建后先取 open platform token（connect_open_platform, skill_id=library）再覆盖上传，播报含发布结果与固定链接。
- 🏗️ **混合架构定型**：生成在本地（凭证/数据源都在本机，快、可离线重跑），分发在库内（一个 URL 永远最新）；本地 HTML 降级为构建产物 + 断网兜底。

### v1.3.1（2026-08-31）
- 📐 **生产计划「一产品一行」规则**：同一合同的多个生产产品必须逐行拆开建生产计划，禁止堆在一行（此前遗漏的规则，正式固化进文档）。
- 💰 **交期以收款起算规则**：合同交货日期一律以收到款项之日起算，未收款前「交货时间」留空，收款当日回填并重算倒计时。
- 🐞 **工序列表勘误**：默认工序实为 `09测试`/`11 出货`（旧文档误写为 13/14），已在生产计划规则中修正。

### v1.3.0（2026-08-29）
- 🚀 **新增 `tools/deploy.py` 一键全自动部署**：用户资料给到任意一层（CLI 参数 / 环境变量 / `deploy.yaml` 资料文件 / 交互问答），自动完成装依赖 → 生成/更新配置 → 连通验证 → 云端数据同步 → 物料清单 → 驾驶舱 → 体检 → 部署报告。幂等可重跑，`--demo` 零资料 60 秒跑通全链路，`--dry-run` 只预览。
- 🔒 **`deploy.yaml`（含凭证）加入 `.gitignore`**，只提交 `deploy.yaml.example` 模板。
- 🐞 **修复云端直连驾驶舱崩溃**：SeaTable 链接/多选列返回 list/dict 导致 `unhashable type: 'list'`；`cockpit/cockpit.py` 新增 `_NormAdapter` 归一化代理与 `_text()`/`_num()` 压平逻辑（backend=seatable 直连场景，本地 CSV 模式不受影响）。
- 🐞 **修复 `sync/seatable_sync.py` 配置解析**：`server: "https://..."` 带引号写法导致 `unknown url type`，解析时统一剥引号。
- 📦 新增 `requirements.txt`（requests / pyyaml）。

### v1.1.0（2026-08-08）
- 🌙 **主题三态切换**：新增「主题」按钮（自动 / 暗色 / 亮色循环），覆盖系统设置，选择持久化到 localStorage，支持 `<head>` 无闪烁加载。
- 🔒 **角色写入口按职责裁剪**：老板视图移除「新建 / 补录」（老板只看数据）；仓库 / 采购移除「新建」；销售新建落「项目」表，生产经理新建落「生产计划」表（`domain/op.py` 新增 `_target` 分流，旧下载 JSON 向后兼容）。
- 🐞 **修正「产线实时流转」数据口径**：原统计工序目录（每工序恒为 1），改为按在产计划的「阶段」聚合（状态≠已交付），产能瓶颈预警同步修正。
- 🎨 **视觉设计系统重建**：板块强调条、字号阶梯、颜色对比、清单 / 表格斑马纹与间距、布局全面重做。
- 🔗 **修复「一键发起」协议唤起**：隐藏 iframe 跳 `workbuddy://` 被 Chrome/Edge 静默拦截，改为真实 `<a>` 链接触发；指引在系统浏览器打开本页再点（应用内预览面板可能不触发系统协议）。
- 📦 专家包 `production-cockpit` 同步升至 `1.1.0`。

### v1.1.1（2026-08-08）
- 🔀 **角色视图排序调整**：标签顺序改为「老板 → 生产经理 → 采购 → 仓库 → 销售」（`ROLE_ORDER`）。
- 👀 **管理员默认视角改为生产经理**：主口令解锁且无 `#role` 锚点时，首屏即生产经理（生产项目经理）视图（`currentRole()` 缺省值 boss → production）；非管理员仍被锁定自身角色。
- 🐞 **修复 SeaTable 单行更新接口字段名**：`update_row` 请求体字段由 `row` 改为 SeaTable 规范的 `updates`，否则单行更新操作无效（仅影响 seatable 后端）。
- 📦 专家包 `production-cockpit` 同步升至 `1.1.1`。

