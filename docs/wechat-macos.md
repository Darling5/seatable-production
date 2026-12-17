# macOS 微信 4.x 本地库读取（wechat4-db-decrypt 适配）

> 对应代码：`wx/wa_db_macos.py`（引擎）· `wx/wechat_intake.py::_load_wx4`（平台分流）·
> `wx/wxwatch.py::cmd_watch`（监听器分流）· `tests/test_wx_macos.py`（离线回归）
>
> 一句话：**Windows 直接读进程内存拿密钥；macOS 走「调试副本抓一次密钥 → 解密只读副本 → 同一套引擎接口读明文库」**。

---

## 1. 为什么 macOS 要单独一条路

`wx/wa_db.py` 的取密钥路径依赖 `Weixin.exe` 的进程内存（扫描 `com.Tencent.WCDB.Config.Cipher`
对象 / `cfg` 主密钥），并要求能 `OpenProcess` / `ReadProcessMemory`。macOS 上：

- 微信运行在沙盒容器里，进程受平台保护（SIP / hardened runtime），**不能照搬 Windows 的内存扫描**；
- 数据仍在 `~/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/<wxid_*>/db_storage/`，
  且同样是 SQLCipher 4 加密库（`message_*.db` / `contact.db` / `session.db` …）。

macOS 的可行路径是外部工具 **[fangtimmy/wechat4-db-decrypt](https://github.com/fangtimmy/wechat4-db-decrypt)**：

1. 把官方 `WeChat.app` 复制到工具目录 `.runtime/WeChat-SIP.app`，内嵌 Frida Gadget；
2. 用调试副本扫码登录一次，Gadget 钩住 `CommonCrypto`（`CCCryptorCreate` 等），
   在库打开时把各库 **raw key** 吐出到 `all_keys.json`（同时 `hunted_keys.txt` 留底）；
3. 用这些 key 把官方 `db_storage` 的**只读副本**逐页解密到 `decrypted/`（24 个库）。

本仓库的 `wx/wa_db_macos.py` 不重复实现抓密钥/解密，只做适配：
- 初始化时可选地调用外部工具 `python -m wxexport.decrypt` **刷新解密副本**；
- 用 `decrypted/` 里的明文库实现与 `wa_db.WeChatDB` 对齐的读取接口；
- `wechat_intake` / `wxwatch` 在 `sys.platform == "darwin"` 时自动切到它。

```text
官方 WeChat.app（只读，不动）
   │ 复制一份 → 调试副本 .runtime/WeChat-SIP.app（扫码一次）
   ▼
all_keys.json（各库 raw key，本地保存，不入库）
   │ wxexport.decrypt → decrypted/（24 个明文库，只读副本）
   ▼
wx/wa_db_macos.py  ── 同接口 ──▶  wx/wechat_intake.py（doctor / groups / pull / summary）
（MacWeChatDB / Listener）        wx/wxwatch.py（once / watch 哨兵）
```

**与 Windows 的能力对照**

| 能力 | Windows (`wx/wa_db.py`) | macOS (`wx/wa_db_macos.py`) |
|---|---|---|
| 取密钥 | 读 `Weixin.exe` 进程内存（主密钥 / Config.Cipher） | 外部工具调试副本抓取一次，长期缓存 |
| 解密 | 引擎内逐页解密 + 合并 WAL | 外部工具解密到 `decrypted/`；引擎读明文 |
| `get_groups / get_messages / get_new_messages / get_nickname / get_sessions` | ✅ | ✅ |
| `Listener` 轮询监听（`wxwatch watch`） | 1 秒轮询 + 每会话工作线程 | 1 秒轮询（回调在轮询线程内串行） |
| 图片解密（`wxmedia` 的 `.dat`）/ `export_history` 等扩展接口 | ✅ | ❌ 未迁移（用到时再补） |
| 运行前提 | 微信在线、能读进程内存 | 首次需**手机扫码一次**；之后离线可解密（密钥未轮换时） |

---

## 2. 一次性准备（首次）

前置：macOS、已安装并登录过的微信 4.x、[`uv`](https://docs.astral.sh/uv/)、Git、
可给终端「完全磁盘访问权限」（读取微信容器目录用）。

```bash
# 1) 部署解密工具（推荐放用户级目录；也可放仓库下 .workbuddy/tools/ 并设 WECHAT4_TOOL_DIR）
mkdir -p ~/.workbuddy/tools && cd ~/.workbuddy/tools
git clone https://github.com/fangtimmy/wechat4-db-decrypt.git
cd wechat4-db-decrypt
uv sync --frozen

# 2) 首次检查配置（config.json 默认指向本机微信容器；macOS 自动探测）
.venv/bin/python -m wxexport.sip.prepare   # 构建内嵌 Gadget 的调试副本到 .runtime/WeChat-SIP.app

# 3) 抓密钥：勾选前先正常退出官方微信；脚本会起调试副本，窗口弹出后用手机扫码登录一次
.venv/bin/python -m wxexport.keys.hunt --restart --timeout 360 --quiet 60
#    抓取进程会在识别到新密钥后静默约 60 秒自动结束；结束后可正常打开官方微信

# 4) 校验密钥逐库匹配（页 1 HMAC）并解密
.venv/bin/python -m wxexport.keys.map
.venv/bin/python -m wxexport.decrypt        # → decrypted/{message,contact,session,...}

# 5) （可选）导出全量文本留档
.venv/bin/python -m wxexport.export.all --output ./exp
```

成功后目录形如（`decrypted/` 内含 `contact/contact.db`、`session/session.db`、`message/message_0..N.db` 等）：

```text
wechat4-db-decrypt/
├── all_keys.json          # 各库 raw key（敏感，勿提交/勿外发）
├── hunted_keys.txt        # 抓到的 key 留底
├── config.json            # db_dir / decrypted_dir 等
└── decrypted/             # 明文库（只读使用）
```

然后告诉本仓库工具在哪（任选其一，优先 `config.yaml`，它与其余微信配置同处）：

```yaml
# config.yaml
wechat:
  macos_tool_dir: ~/.workbuddy/tools/wechat4-db-decrypt   # 解密工具目录（含 config.json）
  # macos_decrypted_dir: ~/.workbuddy/tools/wechat4-db-decrypt/decrypted   # 可选，直接用现成明文目录
```

或环境变量 `WECHAT4_TOOL_DIR` / `WECHAT4_DECRYPTED_DIR`（优先级更高）。
仓库下 `.workbuddy/tools/wechat4-db-decrypt` 与 `~/.workbuddy/tools/wechat4-db-decrypt` 也会自动探测。

**运行 seatable 的解释器补一个包**（消息正文为 zstd 压缩帧）：

```bash
python -m pip install zstandard     # 或 pyproject/venv 对应的包管理命令
```

> 缺 `zstandard` 不会崩溃：`doctor` 会显示 `zstd：缺失`，文本消息被跳过（不输出乱码）。

---

## 3. 日常使用（与 Windows 完全同命令）

```bash
python wx/wa_db_macos.py doctor        # 引擎自检（等价于 wechat_intake doctor 的引擎A部分）
python wx/wechat_intake.py doctor      # 账号 / 数据库 24 个已解密 24 个 / 群聊 371 个
python wx/wechat_intake.py groups      # 列出全部群
python wx/wechat_intake.py pull        # 按书签增量拉取监控群 → 微信事件（待确认）
python wx/wxwatch.py once --minutes 60 # 近 60 分钟扫描一次
python wx/wxwatch.py watch             # 常驻轮询监听（Ctrl+C 退出）
```

- `wechat_intake._load_wx4()` 在 macOS 上自动 import `wa_db_macos as wa_db`，无需改上层调用；
- 每次初始化 `MacWeChatDB` 会先让外部工具刷新一次解密副本（工具存在且未设
  `WECHAT4_DECRYPT_REFRESH=0` 时）；只用现成明文目录可直接传 `decrypted_dir=` 或设环境变量跳过刷新；
- `doctor` 的「数据库：N 个，已解密 N 个」按 `decrypted/` 实有 `.db` 计数。

---

## 4. 密钥轮换与失效（何时要重新扫码）

| 场景 | 影响 | 处理 |
|---|---|---|
| 日常重启微信 / 重启电脑 | `all_keys.json` 仍有效 | 无需重抓，直接 `decrypt` |
| 微信大版本升级（4.x → 新版本） | 密钥派生/存储可能变化 | 重新 `prepare` → `hunt` 扫码一次 |
| 切换账号 / 退出登录后重新登录 | 账号态变化，旧 key 可能不匹配 | 重新 `hunt` 扫码一次 |
| 新增/修复微信目录位置 | 读不到 `db_storage` | 检查工具 `config.json` 的 `db_dir` |

> 抓密钥是**一次性人工步骤**（需手机扫码）；解密、读取、情报采集都是纯本地只读。

---

## 5. 只读与敏感数据边界

- 官方 `WeChat.app` 与其 `db_storage` 不被修改；调试副本与解密产物都在工具目录内。
- `all_keys.json`、`decrypted/`、`exp/` **均属敏感数据**：不要提交到 git、不要外发；
  本仓库只保存适配代码与文档，不保存任何密钥或聊天数据。
- 读取消息仅 SELECT（`mode=ro`），不写库；业务表写入仍走 `wechat_intake` 的「待确认 → 授权」链路。

---

## 6. 故障排查

| 症状 | 原因 | 处理 |
|---|---|---|
| `未找到微信已解密目录` | 未配置工具目录/未完成首次解密 | 按 §2 完成 `prepare → hunt → decrypt`，或设 `WECHAT4_TOOL_DIR` / `macos_tool_dir` |
| `zstd：缺失（文本消息会被跳过）` | 解释器缺 `zstandard` | 在运行 seatable 的解释器里 `pip install zstandard` |
| `抓密钥脚本没出结果` | 未扫码 / 官方微信未退出 / 窗口被挡 | 重跑 `hunt --restart`，确认调试副本窗口扫码完成 |
| `数据库 N 个已解密，但消息为空` | 解密副本未刷新（新消息未写入） | 重跑 `python -m wxexport.decrypt`，或不要设 `WECHAT4_DECRYPT_REFRESH=0` |
| `获取群列表为空` | `contact/contact.db` 缺失或解密不完整 | 重跑 `decrypt`；确认 `decrypted/contact/contact.db` 存在 |
| 测试 `tests/test_wx_macos.py` | 用临时造库，不碰真实微信 | `python tests/test_wx_macos.py` 应全绿 |
