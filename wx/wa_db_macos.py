# -*- coding: utf-8 -*-
"""macOS 微信 4.x 本地库只读读取引擎（wechat4-db-decrypt 适配层）

与 `wx/wa_db.py`（Windows）同一目标：只读读取微信 4.x 本地 SQLCipher 加密库。
区别只在**密钥与解密方式**：

  · Windows：`WeChatDB` 直接读 `Weixin.exe` 进程内存里的主密钥 / Config.Cipher
    对象，再逐页解密（本仓库 `wa_db.py` 已覆盖）。
  · macOS：微信在容器沙盒内运行、且进程有平台保护，无法照搬 Windows 的
    内存扫描路径。可行路径是外部工具 `fangtimmy/wechat4-db-decrypt`
    （https://github.com/fangtimmy/wechat4-db-decrypt）：
      1. 复制一份微信到 `.runtime/WeChat-SIP.app`，内嵌 Frida Gadget；
      2. 调试副本启动时拦截 CommonCrypto，抓出各库 raw key（`all_keys.json`）；
      3. 用这些 key 把官方 `db_storage` 的只读副本整库解密到 `decrypted/`。
    密钥一次捕获后长期有效（微信升级 / 换号 / 清登录态后需重抓）。

本模块**不重复实现抓密钥**，只做两件事：
  1. 可选地调用上述工具刷新 `decrypted/`（`python -m wxexport.decrypt`）；
  2. 用工具产出的明文库，对上 `WeChatDB` 的读取接口
     （get_groups / get_messages / get_new_messages / get_nickname /
      get_sessions / Listener …），让 `wx/wechat_intake.py` 等上层在 macOS 上
     原样可用。

只读约束：本模块只 SELECT，不写微信原始数据与解密副本。

环境变量 / 配置：
  WECHAT4_TOOL_DIR        wechat4-db-decrypt 目录（默认 ~/.workbuddy/tools/wechat4-db-decrypt
                          或 <repo>/.workbuddy/tools/wechat4-db-decrypt 或 config.yaml wechat.macos_tool_dir）
  WECHAT4_DECRYPTED_DIR   直接指定已解密目录（<工具>/decrypted）
  WECHAT4_DECRYPT_REFRESH 设为 0 关闭初始化时的自动刷新解密

依赖：默认只用标准库；消息正文若为 zstd 压缩帧（微信 4.x 常态，WCDB_CT=4），
需要 `zstandard`（或 `zstd`）包，会一并尝试从外部工具 venv 的 site-packages 加载。
缺 zstd 时文本消息会被跳过（不会输出乱码）。
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from typing import Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_HERE)

DEFAULT_TOOL_CANDIDATES = (
    os.path.expanduser("~/.workbuddy/tools/wechat4-db-decrypt"),
    os.path.join(_REPO_ROOT, ".workbuddy", "tools", "wechat4-db-decrypt"),
)

BASE_TYPES = {
    1: "文本", 3: "图片", 34: "语音", 42: "名片", 43: "视频", 47: "表情",
    48: "位置", 49: "应用消息", 50: "语音/视频通话", 66: "企业微信联系人",
    67: "企业微信客服", 10000: "系统提示", 10002: "撤回消息", 11000: "系统通知",
}
APP_TYPES = {
    1: "链接", 3: "音乐", 4: "链接", 5: "文章", 6: "文件", 8: "图片",
    17: "实时位置共享", 19: "聊天记录", 24: "笔记", 33: "小程序", 36: "小程序",
    40: "聊天记录", 51: "视频号", 53: "接龙", 57: "引用回复", 62: "拍一拍",
    63: "视频号直播", 68: "文章", 74: "文件", 76: "音乐", 87: "群公告",
    115: "微信礼物", 116: "微信礼物", 124: "微信礼物", 2000: "转账", 2001: "红包",
}
_ZDICT_MAGIC = b"\x28\xb5\x2f\xfd"
_ZSTD_MODULE = None


# ---------------------------------------------------------------- 工具 / 目录定位
def _wechat_cfg_from_repo() -> dict:
    """尽量复用上层 config.yaml 的 wechat 段；读不到返回空 dict（不抛错）。"""
    try:
        sys.path.insert(0, _HERE)
        from adapters.factory import load_config  # noqa: E402
        cfg = load_config() or {}
        return dict(cfg.get("wechat") or {})
    except Exception:
        return {}


def find_tool_dir(override: Optional[str] = None) -> Optional[str]:
    """定位 wechat4-db-decrypt 目录（含 config.json 或 src/wxexport）。"""
    cfg = _wechat_cfg_from_repo()
    cands: List[str] = []
    for c in (override, os.environ.get("WECHAT4_TOOL_DIR"),
              cfg.get("macos_tool_dir")):
        if c:
            cands.append(os.path.expanduser(str(c).strip()))
    cands.extend(DEFAULT_TOOL_CANDIDATES)
    for d in cands:
        if d and (os.path.isfile(os.path.join(d, "config.json"))
                  or os.path.isdir(os.path.join(d, "src", "wxexport"))):
            return d
    return None


def _resolve_decrypted_dir(tool_dir: Optional[str], override: Optional[str] = None) -> Optional[str]:
    cfg = _wechat_cfg_from_repo()
    for c in (override, os.environ.get("WECHAT4_DECRYPTED_DIR"),
              os.environ.get("WXEXPORT_DECRYPTED_DIR"), cfg.get("macos_decrypted_dir")):
        if c:
            return os.path.expanduser(str(c).strip())
    if not tool_dir:
        return None
    rel = "decrypted"
    try:
        with open(os.path.join(tool_dir, "config.json"), "r", encoding="utf-8") as f:
            rel = (json.load(f).get("decrypted_dir") or rel).strip()
    except Exception:
        pass
    if not os.path.isabs(rel):
        rel = os.path.join(tool_dir, rel)
    return rel


def refresh_decrypt(tool_dir: Optional[str], timeout: int = 240) -> Tuple[bool, str]:
    """调用外部工具重新把官方 db_storage 解密到 decrypted/（只读官方库的副本）。"""
    if not tool_dir or not os.path.isfile(os.path.join(tool_dir, "src", "wxexport", "decrypt.py")):
        return False, "未找到 wechat4-db-decrypt（%s）" % (tool_dir or "未配置工具目录")
    py = os.path.join(tool_dir, ".venv", "bin", "python")
    if not os.path.isfile(py):
        py = sys.executable
    env = dict(os.environ)
    env.setdefault("WXEXPORT_NONINTERACTIVE", "1")
    try:
        r = subprocess.run(
            [py, "-m", "wxexport.decrypt"], cwd=tool_dir, env=env,
            capture_output=True, text=True, timeout=timeout)
        tail = ((r.stdout or "") + (r.stderr or "")).strip()[-300:]
        return r.returncode == 0, tail
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


# ---------------------------------------------------------------- zstd 惰性加载
def _load_zstd(extra_site: Optional[str] = None):
    """加载 zstandard / zstd；缺失时尝试从外部工具 venv 的 site-packages 补路径。"""
    global _ZSTD_MODULE
    if _ZSTD_MODULE is not None:
        return _ZSTD_MODULE or None
    for mod_name in ("zstandard", "zstd"):
        try:
            _ZSTD_MODULE = __import__(mod_name)
            return _ZSTD_MODULE
        except Exception:
            continue
    if extra_site and os.path.isdir(extra_site):
        for root in (extra_site, os.path.join(extra_site, ".venv")):
            for pat in ("lib/python*/site-packages", "lib64/python*/site-packages"):
                for sp in sorted(glob.glob(os.path.join(root, pat))):
                    if sp not in sys.path:
                        sys.path.insert(0, sp)
    for mod_name in ("zstandard", "zstd"):
        try:
            _ZSTD_MODULE = __import__(mod_name)
            return _ZSTD_MODULE
        except Exception:
            continue
    _ZSTD_MODULE = False
    return None


def _zstd_decompress(zstd_mod, content: bytes) -> Optional[str]:
    if not content:
        return None
    try:
        try:
            dctx = zstd_mod.ZstdDecompressor()
            out = dctx.decompress(content, max_output_size=200000)
        except TypeError:
            out = zstd_mod.ZstdDecompressor().decompress(content, 200000)
        if not out:
            return None
        text = out.decode("utf-8", "ignore")
        return text if text else None
    except Exception:
        return None


def _type_name(local_type: int) -> str:
    base = local_type & 0xFFFFFFFF
    sub = local_type >> 32
    if base == 49:
        return APP_TYPES.get(sub, "应用消息(%d)" % sub)
    return BASE_TYPES.get(base, "未知消息(%d)" % local_type)


def _is_text_type(local_type: int) -> bool:
    return (local_type & 0xFFFFFFFF) == 1 and (local_type >> 32) == 0


def _md5_hex(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _ro_conn(path: str) -> sqlite3.Connection:
    try:
        from urllib.parse import quote
        conn = sqlite3.connect("file:%s?mode=ro" % quote(path), uri=True, timeout=30)
    except Exception:
        conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


class MacWeChatDB:
    """macOS 微信 4.x 已解密库读取器（接口对齐 `wa_db.WeChatDB` 的常用子集）。"""

    def __init__(
        self,
        db_dir: Optional[str] = None,
        keys_file: Optional[str] = None,
        workdir: Optional[str] = None,
        account: Optional[str] = None,
        master_key: Optional[str] = None,
        decrypted_dir: Optional[str] = None,
        tool_dir: Optional[str] = None,
        refresh: Optional[bool] = None,
        timeout: int = 240,
    ):
        self.refresh_log = ""
        self.tool_dir = find_tool_dir(tool_dir)
        explicit = decrypted_dir
        if not explicit and db_dir and os.path.isdir(os.path.join(db_dir, "message")):
            explicit = db_dir
        if not explicit:
            env_r = os.environ.get("WECHAT4_DECRYPT_REFRESH", "1").strip() != "0"
            do_refresh = env_r if refresh is None else bool(refresh)
            if do_refresh and self.tool_dir:
                ok, msg = refresh_decrypt(self.tool_dir, timeout=timeout)
                self.refresh_log = "ok" if ok else msg[-200:]
        dec = _resolve_decrypted_dir(self.tool_dir, explicit)
        if not dec or not os.path.isdir(dec):
            raise RuntimeError(
                "未找到微信已解密目录（%s）。macOS 需先用 wechat4-db-decrypt 完成一次"
                "抓密钥+解密，见 docs/wechat-macos.md" % (dec or "未配置"))
        self.account_dir = dec
        self.db_dir = dec
        self._explicit_account = account
        self._wxid: Optional[str] = None
        self.workdir = workdir or ""
        self.keys_file = keys_file or ""
        self.master_key: Optional[str] = None  # macOS 密钥由外部工具持有，此处不落盘
        self.cfg_dword: Optional[int] = None
        self._keys: Dict[str, bytes] = {}
        self._db_files: List[Tuple[str, str, int]] = []
        self._tindex: Optional[Dict[str, Tuple[str, str]]] = None
        self._zstd_missing = False
        self.unkeyed: List[str] = []
        self._scan_db_files()

    # ------------------------------------------------------------------ 目录扫描
    def _scan_db_files(self) -> None:
        files: List[Tuple[str, str, int]] = []
        base = self.account_dir
        for root, _, names in os.walk(base):
            for name in names:
                if not name.endswith(".db") or name.endswith(("-wal", "-shm")):
                    continue
                path = os.path.join(root, name)
                try:
                    size = os.path.getsize(path)
                except OSError:
                    continue
                files.append((os.path.relpath(path, base), path, size))
        files.sort()
        self._db_files = files
        # 视为全部已解密：doctor 的「已解密 N 个」据此显示
        self._keys = {rel: b"macos-external" for rel, _, _ in files}

    @property
    def wxid(self) -> str:
        if self._wxid is None:
            self._wxid = self._detect_self_wxid() or ""
        return self._wxid

    @property
    def account(self) -> str:
        return self._explicit_account or self.wxid or os.path.basename(self.account_dir.rstrip("/"))

    def _detect_self_wxid(self) -> Optional[str]:
        """账号主人 = 在最多不同 Msg 表中作为发送者出现的 wxid（与外部工具同口径）。"""
        counter: Counter = Counter()
        for db in self._message_dbs():
            try:
                conn = _ro_conn(db)
                name2id = dict(conn.execute("SELECT rowid, user_name FROM Name2Id").fetchall())
                tabs = [r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'")]
            except Exception:
                continue
            try:
                for t in tabs:
                    try:
                        senders = {name2id.get(r[0]) for r in
                                   conn.execute("SELECT DISTINCT real_sender_id FROM %s" % t)}
                    except Exception:
                        continue
                    senders.discard(None)
                    senders.discard("")
                    for s in senders:
                        counter[s] += 1
            finally:
                conn.close()
        if not counter:
            return None
        return counter.most_common(1)[0][0]

    def _message_dbs(self) -> List[str]:
        msg_dir = os.path.join(self.account_dir, "message")
        out = []
        try:
            for f in sorted(os.listdir(msg_dir)):
                if re.fullmatch(r"message_\d+\.db", f):
                    out.append(os.path.join(msg_dir, f))
        except OSError:
            pass
        return out

    def _contact_db(self) -> Optional[str]:
        p = os.path.join(self.account_dir, "contact", "contact.db")
        return p if os.path.isfile(p) else None

    # ------------------------------------------------------------------ 联系人 / 群
    def get_nickname(self, user: str) -> str:
        p = self._contact_db()
        if not p or not user:
            return ""
        try:
            conn = _ro_conn(p)
            try:
                row = conn.execute(
                    "SELECT remark, nick_name FROM contact WHERE username=? LIMIT 1",
                    (user,)).fetchone()
            finally:
                conn.close()
            if row:
                return (row["remark"] or "").strip() or (row["nick_name"] or "").strip()
        except Exception:
            pass
        return ""

    def get_self_info(self) -> dict:
        p = self._contact_db()
        if p:
            try:
                conn = _ro_conn(p)
                try:
                    row = conn.execute(
                        "SELECT username, nick_name, remark FROM contact WHERE username=? LIMIT 1",
                        (self.wxid,)).fetchone()
                finally:
                    conn.close()
                if row:
                    return {"username": row["username"], "nick_name": row["nick_name"],
                            "remark": row["remark"]}
            except Exception:
                pass
        return {"username": self.wxid, "nick_name": "", "remark": ""}

    def get_groups(self) -> List[dict]:
        p = self._contact_db()
        if not p:
            return []
        conn = _ro_conn(p)
        try:
            rooms = conn.execute("SELECT id, username, owner FROM chat_room").fetchall()
            room_by_id = {r["id"]: r for r in rooms}
            if not room_by_id:
                return []
            placeholders = ",".join("?" * len(room_by_id))
            member_rows = conn.execute(
                "SELECT room_id, member_id FROM chatroom_member WHERE room_id IN (%s)"
                % placeholders, tuple(room_by_id.keys())).fetchall()
            member_ids = sorted({m["member_id"] for m in member_rows})
            contact = {}
            if member_ids:
                mp = ",".join("?" * len(member_ids))
                rows = conn.execute(
                    "SELECT id, username, nick_name, remark FROM contact WHERE id IN (%s)"
                    % mp, tuple(member_ids)).fetchall()
                contact = {r["id"]: r for r in rows}
            room_names = {}
            for r in conn.execute(
                    "SELECT username, nick_name FROM contact WHERE username LIKE '%@chatroom'"):
                room_names[r["username"]] = r["nick_name"] or r["username"]
        finally:
            conn.close()
        groups = []
        for rid, room in room_by_id.items():
            ms = []
            for m in member_rows:
                if m["room_id"] != rid:
                    continue
                c = contact.get(m["member_id"])
                if c is None:
                    continue
                ms.append({
                    "username": c["username"],
                    "nick_name": c["nick_name"],
                    "remark": c["remark"],
                    "is_owner": c["username"] == room["owner"],
                })
            groups.append({
                "username": room["username"],
                "name": room_names.get(room["username"], room["username"]),
                "owner": room["owner"],
                "member_count": len(ms),
                "members": ms,
            })
        return groups

    def get_group_members(self, chatroom_wxid: str) -> List[dict]:
        for g in self.get_groups():
            if g["username"] == chatroom_wxid:
                return g["members"]
        return []

    # ------------------------------------------------------------------ 会话 / 消息
    def get_sessions(self, limit: int = 100) -> List[dict]:
        p = os.path.join(self.account_dir, "session", "session.db")
        if not os.path.isfile(p):
            return []
        try:
            conn = _ro_conn(p)
            try:
                rows = conn.execute(
                    "SELECT username, summary, last_timestamp, last_msg_type "
                    "FROM SessionTable ORDER BY last_timestamp DESC LIMIT ?",
                    (int(limit),)).fetchall()
            finally:
                conn.close()
        except Exception:
            return []
        return [{"username": r["username"], "summary": r["summary"],
                 "last_timestamp": r["last_timestamp"], "last_msg_type": r["last_msg_type"]}
                for r in rows]

    def _table_index(self) -> Dict[str, Tuple[str, str]]:
        if self._tindex is None:
            idx: Dict[str, Tuple[str, str]] = {}
            for db in self._message_dbs():
                try:
                    conn = _ro_conn(db)
                    try:
                        tabs = [r[0] for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'")]
                    finally:
                        conn.close()
                except Exception:
                    continue
                for t in tabs:
                    idx.setdefault(t[4:].lower(), (db, t))
            self._tindex = idx
        return self._tindex

    def _find_table(self, user: str) -> Optional[Tuple[str, str]]:
        return self._table_index().get(_md5_hex(user).lower())

    def _decode_text(self, raw, ct) -> str:
        if raw is None:
            return ""
        if not isinstance(raw, bytes):
            return str(raw)
        zstd_mod = None
        if ct == 4 or raw[:4] == _ZDICT_MAGIC:
            zstd_mod = _load_zstd(getattr(self, "tool_dir", None))
            if zstd_mod is None:
                self._zstd_missing = True
                return ""
            text = _zstd_decompress(zstd_mod, raw)
            if text is not None:
                return text
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("utf-8", "replace")

    def _row_to_dict(self, row, sender_username: str, local_type: Optional[int] = None) -> dict:
        lt = local_type if local_type is not None else row["local_type"]
        tname = _type_name(lt)
        if _is_text_type(lt):
            content = self._decode_text(row["message_content"], row["WCDB_CT_message_content"])
        else:
            content = "[%s]" % tname
        sender_id = row["real_sender_id"]
        if not sender_username and sender_id:
            sender_username = self.get_nickname(str(sender_id))
        return {
            "local_id": row["local_id"],
            "type": tname,
            "sender_id": sender_id,
            "sender_username": sender_username or "",
            "create_time": row["create_time"],
            "content": content,
            "sort_seq": row["sort_seq"],
        }

    def _query_rows(self, user: str, where: str, params: tuple, order: str, limit: int,
                    offset: int = 0) -> List[dict]:
        hit = self._find_table(user)
        if not hit:
            return []
        db, table = hit
        try:
            conn = _ro_conn(db)
            try:
                n2i = dict(conn.execute("SELECT rowid, user_name FROM Name2Id").fetchall())
            except Exception:
                n2i = {}
            try:
                rows = conn.execute(
                    "SELECT local_id, local_type, real_sender_id, create_time, message_content, "
                    "WCDB_CT_message_content, sort_seq FROM %s %s ORDER BY %s LIMIT ? OFFSET ?"
                    % (table, where, order), tuple(params) + (int(limit), int(offset))).fetchall()
            finally:
                conn.close()
        except Exception:
            return []
        out = []
        for r in rows:
            su = n2i.get(r["real_sender_id"], "") or ""
            out.append(self._row_to_dict(r, su))
        return out

    def get_messages(self, user: str, limit: int = 20, offset: int = 0) -> List[dict]:
        """最近 N 条消息（sort_seq 降序）。"""
        return self._query_rows(user, "", (), "sort_seq DESC", limit, offset)

    def get_new_messages(self, user: str, since_seq: int = 0, limit: int = 200) -> List[dict]:
        """sort_seq > since_seq 的新消息（升序）。"""
        return self._query_rows(user, "WHERE sort_seq > ?", (since_seq,), "sort_seq ASC", limit)

    # ------------------------------------------------------------------ 调试
    def diagnostics(self) -> dict:
        zstd_mod = _load_zstd(getattr(self, "tool_dir", None))
        return {
            "engine": "macos(wechat4-db-decrypt)",
            "decrypted_dir": self.account_dir,
            "tool_dir": self.tool_dir,
            "db_files": len(self._db_files),
            "message_dbs": len(self._message_dbs()),
            "zstd": bool(zstd_mod),
            "refresh": self.refresh_log or "skipped",
        }


# 与 wa_db.WeChatDB 同名，供 wechat_intake._load_wx4 直接按引擎接口调用
WeChatDB = MacWeChatDB


# ---------------------------------------------------------------- 轮询监听器
class Listener:
    """新消息轮询监听器（macOS 版，只读）。

    接口对齐 `wa_db.Listener`：`add_listener(user, cb)` / `add_all(cb, discover=True)`
    / `start()` / `stop()` / `watermark`，回调签名 `callback(msg, listener)`。
    简化点：回调在轮询线程内串行执行（Windows 版每会话一条工作线程）；
    对 `wxwatch.py` 这类低频轻量回调足够。
    """

    def __init__(self, db: "MacWeChatDB", interval: float = 1.0,
                 watermark: Optional[Dict[str, int]] = None):
        self.db = db
        self.interval = interval
        self._watermark: Dict[str, int] = dict(watermark or {})
        self._callbacks: Dict[str, List[callable]] = {}
        self._all_callback = None
        self._discover_new = False
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def add_listener(self, user: str, callback: callable) -> None:
        self._callbacks.setdefault(user, []).append(callback)
        if user not in self._watermark:
            msgs = self.db.get_messages(user, limit=1)
            self._watermark[user] = msgs[0]["sort_seq"] if msgs else 0

    def remove_listener(self, user: str, callback: callable) -> None:
        try:
            self._callbacks[user].remove(callback)
        except (KeyError, ValueError):
            pass

    def add_all(self, callback: callable, discover: bool = True) -> None:
        self._all_callback = callback
        self._discover_new = discover
        for s in self.db.get_sessions(limit=500):
            if s["username"] not in self._callbacks:
                self.add_listener(s["username"], callback)

    @property
    def watermark(self) -> Dict[str, int]:
        return dict(self._watermark)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wxdb-macos-listener", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._poll_once()
            except Exception as exc:
                sys.stderr.write("listener poll error: %r\n" % (exc,))
            self._stop.wait(self.interval)

    def _poll_once(self) -> None:
        if self._discover_new and self._all_callback:
            try:
                for s in self.db.get_sessions(limit=500):
                    if s["username"] not in self._callbacks:
                        self.add_listener(s["username"], self._all_callback)
            except Exception:
                pass
        for user, callbacks in list(self._callbacks.items()):
            if not callbacks:
                continue
            since = self._watermark.get(user, 0)
            msgs = self.db.get_new_messages(user, since_seq=since)
            if not msgs:
                continue
            self._watermark[user] = msgs[-1]["sort_seq"]
            for m in msgs:
                m2 = dict(m)
                m2["username"] = user
                for cb in list(callbacks):
                    try:
                        cb(m2, self)
                    except Exception:
                        pass


# ---------------------------------------------------------------- CLI
def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="macOS 微信 4.x 已解密库读取引擎（只读）")
    ap.add_argument("cmd", nargs="?", default="doctor", choices=["doctor", "refresh"])
    ap.add_argument("--decrypted-dir", default=None)
    ap.add_argument("--tool-dir", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "refresh":
        ok, msg = refresh_decrypt(find_tool_dir(a.tool_dir))
        print(("[ok] " if ok else "[!] ") + (msg or ""))
        return 0 if ok else 1
    try:
        db = MacWeChatDB(decrypted_dir=a.decrypted_dir, tool_dir=a.tool_dir)
    except Exception as e:
        print("[!] %s" % e, flush=True)
        return 1
    d = db.diagnostics()
    print("[ok] 引擎：%s" % d["engine"])
    print("     账号：%s" % db.account)
    print("     解密目录：%s" % d["decrypted_dir"])
    print("     数据库：%d 个（全部已解密）· 消息库 %d 个" % (d["db_files"], d["message_dbs"]))
    print("     zstd：%s" % ("可用" if d["zstd"] else "缺失（文本消息会被跳过，请安装 zstandard）"))
    print("     群聊：%d 个" % len(db.get_groups()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
