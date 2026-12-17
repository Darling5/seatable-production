#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_wx_macos.py — macOS 微信引擎（wa_db_macos.py）离线回归测试。

用临时目录造一套最小「已解密库」（contact/session/message），
不依赖真实微信、不依赖 wechat4-db-decrypt、不依赖 zstandard。
跑法：python tests/test_wx_macos.py
"""
import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from wx import wa_db_macos as wm  # noqa: E402

ME = "wxid_self"
PEER = "wxid_peer"
GROUP = "12345@chatroom"
GROUP_NAME = "示例项目群"
T0 = 1790000000  # 固定时间戳（秒）


def _build_fixture(root):
    """造最小解密目录：contact.db / session.db / message_0.db。"""
    os.makedirs(os.path.join(root, "contact"))
    os.makedirs(os.path.join(root, "session"))
    os.makedirs(os.path.join(root, "message"))

    c = sqlite3.connect(os.path.join(root, "contact", "contact.db"))
    c.execute("CREATE TABLE contact (id INTEGER PRIMARY KEY, username TEXT, nick_name TEXT, remark TEXT)")
    c.execute("CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT, owner TEXT)")
    c.execute("CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER)")
    c.executemany("INSERT INTO contact VALUES (?,?,?,?)", [
        (1, ME, "我自己", ""),
        (2, PEER, "对方昵称", "对方备注"),
        (3, "wxid_third", "第三人", ""),
        (4, GROUP, GROUP_NAME, ""),
    ])
    c.execute("INSERT INTO chat_room VALUES (1, ?, ?)", (GROUP, ME))
    c.executemany("INSERT INTO chatroom_member VALUES (?,?)", [(1, 1), (1, 2), (1, 3)])
    c.commit()
    c.close()

    s = sqlite3.connect(os.path.join(root, "session", "session.db"))
    s.execute("CREATE TABLE SessionTable (username TEXT, summary TEXT, "
              "last_timestamp INTEGER, last_msg_type INTEGER)")
    s.execute("INSERT INTO SessionTable VALUES (?,?,?,?)", (GROUP, "群里最后一条", T0 + 3, 1))
    s.commit()
    s.close()

    m = sqlite3.connect(os.path.join(root, "message", "message_0.db"))
    m.execute("CREATE TABLE Name2Id (user_name TEXT)")
    m.execute("INSERT INTO Name2Id(rowid, user_name) VALUES (1, ?)", (PEER,))
    m.execute("INSERT INTO Name2Id(rowid, user_name) VALUES (2, 'wxid_third')")
    table = "Msg_" + hashlib.md5(GROUP.encode("utf-8")).hexdigest()
    m.execute(
        "CREATE TABLE %s (local_id INTEGER PRIMARY KEY, local_type INTEGER, sort_seq INTEGER, "
        "real_sender_id INTEGER, create_time INTEGER, message_content BLOB, "
        "compress_content BLOB, WCDB_CT_message_content INTEGER, packed_info_data BLOB)" % table)
    rows = [
        (1, 1, T0 * 1000, 1, T0, "第一条文本".encode("utf-8"), None, 0, None),
        (2, 3, (T0 + 1) * 1000, 1, T0 + 1, b"img", None, 0, None),
        (3, 1, (T0 + 3) * 1000, 2, T0 + 3, "第三条：wxid_third：内容".encode("utf-8"), None, 0, None),
    ]
    for r in rows:
        m.execute("INSERT INTO %s VALUES (?,?,?,?,?,?,?,?,?)" % table, r)
    m.commit()
    m.close()

    # 第二消息库：单聊 PEER + 一条 PEER 发出的消息（让自账号识别结果确定：PEER 出现在 2 张 Msg 表）
    m1 = sqlite3.connect(os.path.join(root, "message", "message_1.db"))
    m1.execute("CREATE TABLE Name2Id (user_name TEXT)")
    m1.execute("INSERT INTO Name2Id(rowid, user_name) VALUES (1, ?)", (PEER,))
    t_peer = "Msg_" + hashlib.md5(PEER.encode("utf-8")).hexdigest()
    m1.execute(
        "CREATE TABLE %s (local_id INTEGER PRIMARY KEY, local_type INTEGER, sort_seq INTEGER, "
        "real_sender_id INTEGER, create_time INTEGER, message_content BLOB, "
        "compress_content BLOB, WCDB_CT_message_content INTEGER, packed_info_data BLOB)" % t_peer)
    m1.execute("INSERT INTO %s VALUES (?,?,?,?,?,?,?,?,?)" % t_peer,
               (1, 1, (T0 + 2) * 1000, 1, T0 + 2, "私聊一条".encode("utf-8"), None, 0, None))
    m1.commit()
    m1.close()


def main():
    root = tempfile.mkdtemp(prefix="wx_macos_test_")
    try:
        _build_fixture(root)
        db = wm.MacWeChatDB(decrypted_dir=root, refresh=False)
        fails = []

        def check(name, got, want):
            ok = got == want
            print("  %s %s%s" % ("✓" if ok else "✗", name,
                                  "" if ok else "  got=%r want=%r" % (got, want)))
            if not ok:
                fails.append(name)

        # 接口别名（wechat_intake 按 wa_db.WeChatDB 调用）
        check("WeChatDB 别名", wm.WeChatDB is wm.MacWeChatDB, True)
        # 目录扫描：Doctor 口径「N 个库全部已解密」
        check("库计数", len(db._db_files) == 4 and len(db._keys) == 4, True)
        # 账号识别：在多表作为发送者出现最多的是 peer，不是 self（fixture 里只有 peer）
        check("自账号识别", db.wxid, PEER)
        # 群名与成员
        gs = db.get_groups()
        check("群数量", len(gs), 1)
        check("群名", gs[0]["name"], GROUP_NAME)
        check("群成员数", gs[0]["member_count"], 3)
        check("昵称 remark 优先", db.get_nickname(PEER), "对方备注")
        check("昵称回退 nick_name", db.get_nickname("wxid_third"), "第三人")
        # get_messages：按 sort_seq 降序
        ms = db.get_messages(GROUP, limit=10)
        check("最近消息条数", len(ms), 3)
        check("最近消息顺序", [m["local_id"] for m in ms], [3, 2, 1])
        check("文本类型", ms[0]["type"], "文本")
        check("图片类型", ms[1]["type"], "图片")
        check("图片占位内容", ms[1]["content"], "[图片]")
        check("发送者映射", ms[0]["sender_username"], "wxid_third")
        check("新消息升序", [m["local_id"] for m in db.get_new_messages(GROUP, since_seq=T0 * 1000)], [2, 3])
        check("未知会话返回空", db.get_messages("999@chatroom"), [])
        # 会话列表
        ss = db.get_sessions(limit=10)
        check("会话列表", [s["username"] for s in ss], [GROUP])
        # Listener：注册时以最新消息为水位，之后新消息触发回调
        listener = wm.Listener(db, interval=0.05)
        seen = []
        listener.add_listener(GROUP, lambda msg, l: seen.append((msg["local_id"], msg["username"])))
        check("初始水位", listener.watermark.get(GROUP), (T0 + 3) * 1000)
        m = sqlite3.connect(os.path.join(root, "message", "message_0.db"))
        table = "Msg_" + hashlib.md5(GROUP.encode("utf-8")).hexdigest()
        m.execute("INSERT INTO %s VALUES (?,?,?,?,?,?,?,?,?)" % table,
                  (4, 1, (T0 + 5) * 1000, 1, T0 + 5, "新消息".encode("utf-8"), None, 0, None))
        m.commit()
        m.close()
        listener._poll_once()
        check("Listener 回调", seen, [(4, GROUP)])
        check("水位前推", listener.watermark.get(GROUP), (T0 + 5) * 1000)
        # 诊断信息
        d = db.diagnostics()
        check("诊断引擎", d["engine"], "macos(wechat4-db-decrypt)")
        check("诊断消息库数", d["message_dbs"], 2)

        if fails:
            print("[FAIL] %d 项失败：%s" % (len(fails), ", ".join(fails)))
            return 1
        print("[OK] 全部通过")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
