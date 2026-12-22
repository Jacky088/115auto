"""TG Bot 优化回归测试：裸链接分类卡片、/ls fail、/archive 动态视图、备份恢复按钮与菜单精简。"""
import os
import tempfile
import time

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="autosave_tgbot_"))

import pytest

from backend import database as db
from backend.core import transfer_gate
from backend.worker.bot import backup_flow, link_flow, menu_flow, state


@pytest.fixture()
def isolated_env():
    db.init()
    transfer_gate.reset_for_tests()
    state._LINK_PENDING.clear()
    state._RESTORE_PENDING.clear()
    yield


def test_bare_link_card_uses_web_routes_and_skips_disabled(isolated_env):
    db.execute("DELETE FROM routes")
    db.execute("DELETE FROM transfers")
    db.execute("DELETE FROM messages")
    state._LINK_PENDING.clear()

    db.execute("INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,'电影','/电影','/云下载/电影')")
    db.execute("INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,'动漫','/动漫','skip')")

    # 1. 无论是否带旧指令头，直发分享链接均弹出分类卡片
    share = "https://115.com/s/sw123bare?password=ab12"
    share_card = link_flow.prepare_bare_link_card(f"转存 {share}", 1)
    assert share_card is not None and "转存" in share_card[0]

    # 2. 磁力裸链接：过滤掉 offline_dir='skip' 的「动漫」，只保留「电影」
    mag = "magnet:?xt=urn:btih:" + "e" * 40
    card = link_flow.prepare_bare_link_card(mag, 7001)
    assert card is not None
    text, kb = card
    assert "云下载" in text
    btn_texts = [b["text"] for row in kb["inline_keyboard"] for b in row]
    assert "电影" in btn_texts and "动漫" not in btn_texts
    assert "🤖 自动识别" in btn_texts and "❌ 取消" in btn_texts

    # 3. 点选「电影」→ 强制按「电影」分类入队到 /云下载/电影
    pick_cb = next(
        b["callback_data"]
        for row in kb["inline_keyboard"]
        for b in row
        if b["text"] == "电影"
    )
    reply = link_flow.handle_link_pick(pick_cb)
    assert "📂 分类：电影" in reply and "已入队 1 个云下载任务" in reply
    row = db.query("SELECT category, target_dir, kind FROM transfers WHERE message_id=7001", one=True)
    assert (row["category"], row["target_dir"], row["kind"]) == ("电影", "/云下载/电影", "offline")

    # 4. 重复点击同一按钮 → 已消费失效（防连点）
    assert "已过期" in link_flow.handle_link_pick(pick_cb)

    # 5. 分享链接取消
    _, kb2 = link_flow.prepare_bare_link_card(share, 7002)
    cancel_cb = next(
        b["callback_data"]
        for row in kb2["inline_keyboard"]
        for b in row
        if "取消" in b["text"]
    )
    assert link_flow.handle_link_pick(cancel_cb) == "已取消入队"


def test_ls_fail_and_archive_view_and_menu(isolated_env):
    db.execute("DELETE FROM transfers")
    db.execute(
        "INSERT INTO transfers(account_id,kind,share_code,share_url,title,status,error,created_at) "
        "VALUES(1,'share','sc_f1','https://115.com/s/f1','失效影片','failed','分享链接已失效',?)",
        (time.time(),),
    )
    out = menu_flow._handle_command("/ls fail", "123")
    assert "失效影片" in out and "分享链接已失效" in out

    # 菜单包含「自动归档」和「失败记录」
    kb = menu_flow._menu_keyboard()
    cbs = {b["callback_data"] for row in kb["inline_keyboard"] for b in row}
    assert "c:archive" in cbs and "c:ls fail" in cbs

    # BOT_MENU_COMMANDS 移除占位的 quota
    cmds = {c["command"] for c in state.BOT_MENU_COMMANDS}
    assert "quota" not in cmds and "archive" in cmds

    # /archive 视图根据门闸空闲/忙碌切换按钮
    db.set_account_setting(1, "auto_move_enabled", True)
    txt, akb = menu_flow._archive_view()
    acbs = {b["callback_data"] for row in akb["inline_keyboard"] for b in row}
    assert "📦 自动归档" in txt and "a:run" in acbs

    # 备份恢复确认键盘与取消
    rkb = backup_flow.restore_confirm_keyboard()
    rcbs = {b["callback_data"] for row in rkb["inline_keyboard"] for b in row}
    assert rcbs == {"rst:go", "rst:cancel"}
    state._RESTORE_PENDING["999"] = ({"settings": {}}, time.time())
    assert backup_flow.cancel_restore("999") == "已取消恢复"
    assert "999" not in state._RESTORE_PENDING
