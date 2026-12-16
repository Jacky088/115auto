"""测试 OpenList 账户与存储显式映射校验。"""
from unittest.mock import MagicMock

from backend import database as db
from backend.openlist.mapping import check_account_mapping, derive_play_mount, normalize_fs_mount


def test_mount_normalization_and_derive():
    assert normalize_fs_mount("115-acc1/") == "/115-acc1"
    assert derive_play_mount("/115-acc1") == "/d/115-acc1"
    assert derive_play_mount("") == "/d"


def test_check_mapping_states(monkeypatch):
    db.init()
    db.set_account_setting(1, "media_openlist_storage_id", "st-1")
    db.set_account_setting(1, "media_openlist_fs_mount", "/115-acc1")
    db.set_account_setting(1, "media_strm_pan_root", "/媒体库")

    cli = MagicMock()
    cli.storage_list.return_value = [
        {"id": "st-1", "mount_path": "/115-acc1", "driver": "115 Open", "status": "work"}
    ]
    cli.fs_list.return_value = {"total": 1, "content": [{"name": "电影", "is_dir": True}]}
    cli.fs_get.return_value = {"name": "a.mkv", "is_dir": False, "size": 1024}
    cli.probe_direct_link.return_value = "302"

    monkeypatch.setattr(
        "backend.openlist.mapping._latest_strm_rel_path",
        lambda aid, root: "电影/a.mkv",
    )
    res = check_account_mapping(1, client=cli)
    assert res["mapping"] == "ok"
    assert res["direct_link"] == "302"

    # 非 115 驱动
    cli.storage_list.return_value = [
        {"id": "st-1", "mount_path": "/115-acc1", "driver": "AliyundriveOpen", "status": "work"}
    ]
    assert check_account_mapping(1, client=cli)["mapping"] == "driver_mismatch"

    # 存储非 work
    cli.storage_list.return_value = [
        {"id": "st-1", "mount_path": "/115-acc1", "driver": "115 Open", "status": "disabled"}
    ]
    assert check_account_mapping(1, client=cli)["mapping"] == "storage_not_work"

    # 空目录
    cli.storage_list.return_value = [
        {"id": "st-1", "mount_path": "/115-acc1", "driver": "115 Open", "status": "work"}
    ]
    cli.fs_list.return_value = {"total": 0, "content": []}
    assert check_account_mapping(1, client=cli)["mapping"] == "empty_mount"

    # 清理
    db.set_account_setting(1, "media_openlist_storage_id", "")
    db.set_account_setting(1, "media_openlist_fs_mount", "")
    db.set_account_setting(1, "media_strm_pan_root", "")


def test_latest_strm_rel_path_from_url():
    """映射校验必须从 strm_url 还原相对路径，而不是误用本地 strm_path。"""
    db.init()
    db.set_account_setting(1, "media_strm_openlist_mount", "/d/115-acc1")
    db.execute("DELETE FROM media_strm_logs WHERE account_id=1", ())

    def _insert(url):
        db.execute(
            "INSERT INTO media_strm_logs"
            " (account_id, action, title, strm_path, strm_url, created_at)"
            " VALUES (1, 'generate', '测试', 'C:/local/meta/测试.strm', ?, 1)",
            (url,),
        )

    from backend.openlist.mapping import _latest_strm_rel_path

    _insert("https://ol.example.com/d/115-acc1/%E7%94%B5%E5%BD%B1/a%20b.mkv")
    assert _latest_strm_rel_path(1, "/媒体库") == "电影/a b.mkv"

    # 反向代理挂在子路径（/openlist/d/...）时也要能正确剥离
    db.execute("DELETE FROM media_strm_logs WHERE account_id=1", ())
    _insert("https://example.com/openlist/d/115-acc1/剧集/S01E01.mkv")
    assert _latest_strm_rel_path(1, "/媒体库") == "剧集/S01E01.mkv"

    db.execute("DELETE FROM media_strm_logs WHERE account_id=1", ())
    db.set_account_setting(1, "media_strm_openlist_mount", "")


def test_check_mapping_accepts_unsaved_candidate(monkeypatch):
    """前端保存前校验时，应按表单候选值判断，而不是读取数据库旧值。"""
    db.init()
    db.set_account_setting(1, "media_openlist_storage_id", "")
    db.set_account_setting(1, "media_openlist_fs_mount", "")

    cli = MagicMock()
    cli.storage_list.return_value = [
        {"id": "st-9", "mount_path": "/115-new", "driver": "115 Cloud", "status": "work"}
    ]
    cli.fs_list.return_value = {"total": 1, "content": [{"name": "电影", "is_dir": True}]}
    cli.probe_direct_link.return_value = "302"
    monkeypatch.setattr("backend.openlist.mapping._latest_strm_rel_path", lambda *a: "")
    monkeypatch.setattr("backend.openlist.mapping._top_names_from_pan115", lambda *a: None)

    res = check_account_mapping(1, client=cli, storage_id="st-9", fs_mount="/115-new")
    assert res["mapping"] == "ok"
    assert res["storage_id"] == "st-9"
    assert res["fs_mount"] == "/115-new"
    cli.fs_list.assert_called_with("/115-new", page=1, per_page=20)


def test_check_mapping_name_fallback(monkeypatch):
    db.init()
    db.set_account_setting(1, "media_openlist_storage_id", "st-1")
    db.set_account_setting(1, "media_openlist_fs_mount", "/115-acc1")
    db.set_account_setting(1, "media_strm_pan_root", "/媒体库")
    db.set_account_setting(1, "media_strm_openlist_mount", "/d/other")

    cli = MagicMock()
    cli.storage_list.return_value = [
        {"id": "st-1", "mount_path": "/115-acc1", "driver": "115 Open", "status": "work"}
    ]
    cli.fs_list.return_value = {"total": 1, "content": [{"name": "电影", "is_dir": True}]}
    cli.probe_direct_link.return_value = "302"
    monkeypatch.setattr("backend.openlist.mapping._latest_strm_rel_path", lambda aid, root: "")

    # 无网盘 cookie：无法比对，ok 但标记 guessed
    monkeypatch.setattr("backend.openlist.mapping._top_names_from_pan115", lambda aid, root: None)
    res = check_account_mapping(1, client=cli)
    assert res["mapping"] == "ok" and res["guessed"] is True
    assert res["play_mount"] == "/d/115-acc1" and res["play_mount_ok"] is False

    # 名称有交集：ok 但 guessed；保存的挂载前缀一致时 play_mount_ok 为真
    db.set_account_setting(1, "media_strm_openlist_mount", "/d/115-acc1")
    monkeypatch.setattr("backend.openlist.mapping._top_names_from_pan115", lambda aid, root: {"电影", "剧集"})
    res = check_account_mapping(1, client=cli)
    assert res["mapping"] == "ok" and res["guessed"] is True
    assert res["play_mount_ok"] is True

    # 名称完全无交集：name_mismatch 告警，不能误判 ok
    db.set_account_setting(1, "media_strm_openlist_mount", "/d/other")
    monkeypatch.setattr("backend.openlist.mapping._top_names_from_pan115", lambda aid, root: {"其他目录"})
    res = check_account_mapping(1, client=cli)
    assert res["mapping"] == "name_mismatch"
    assert res["play_mount_ok"] is False

    for k in (
        "media_openlist_storage_id",
        "media_openlist_fs_mount",
        "media_strm_pan_root",
        "media_strm_openlist_mount",
    ):
        db.set_account_setting(1, k, "")
