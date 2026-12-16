"""回归测试：多集剧集云下载完成校验时返回整包任务体积而非单集体积。"""
import asyncio
from unittest.mock import patch

from backend.worker.jobs import offline


def test_verify_offline_media_keeps_full_task_size():
    episode_1_size = int(2.46 * (1 << 30))
    full_pack_size = int(30.3 * (1 << 30))
    task = {
        "name": "信号[全16集]",
        "file_id": "dir_cid_1",
        "size": full_pack_size,
    }
    fake_entries = [
        {"id": "f1", "name": "Signal.S01E01.mkv", "is_dir": False, "size": episode_1_size},
        {"id": "f2", "name": "Signal.S01E02.mkv", "is_dir": False, "size": episode_1_size},
    ]

    async def _fake_pan_thread(fn, *args, **kwargs):
        return fake_entries

    with patch("backend.worker.jobs.offline.pan.run_pan_thread", side_effect=_fake_pan_thread):
        ok, valid_size, reason = asyncio.run(
            offline._verify_offline_media(1, task, 50 * 1024 * 1024)
        )

    assert ok is True
    assert reason == ""
    assert valid_size == full_pack_size
