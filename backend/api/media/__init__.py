"""整理刮削 REST API 薄门面：聚合子域路由并保留全部符号重导出。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ..manage import require_user
from ..media_strm import router as _media_strm_router
from ..strm_gateway import manage_router as _strm_gateway_manage_router
from .openlist import router as _openlist_router
from .models import (
    BatchApplyTmdbIn,
    BatchStageIn,
    CommitIn,
    MediaSettingsIn,
    RebindTaskIn,
    RuleIdsIn,
    RuleIn,
    SelectTaskIn,
    UndoIn,
    _require_poster_or_user,
)
from .ops import (
    organize_preview,
    organize_preview_cancel,
    organize_preview_start,
    organize_preview_status,
    organize_run,
    router as _ops_router,
    scrape_run,
    stop_active_media,
)
from .records_meta import (
    _resolve_task_meta_dir,
    get_local_poster,
    inspect_local_meta,
    list_records,
    poster_router,
    router as _records_router,
    undo_records,
)
from .rules_settings import (
    create_rule,
    delete_rule,
    get_settings,
    list_rules,
    media_status,
    router as _rules_router,
    save_settings,
    update_rule,
)
from .tasks import (
    batch_apply_tmdb,
    batch_stage,
    clear_finished_tasks,
    commit_tasks,
    ignore_task,
    list_tasks,
    rebind_task,
    retry_task,
    router as _tasks_router,
    search_tmdb_manual,
    select_task_candidate,
    unstage_task,
)

router = APIRouter(prefix="/api/media", dependencies=[Depends(require_user)])
router.include_router(_rules_router)
router.include_router(_ops_router)
router.include_router(_tasks_router)
router.include_router(_records_router)
router.include_router(_media_strm_router)
router.include_router(_strm_gateway_manage_router)
router.include_router(_openlist_router)

__all__ = [
    "router",
    "poster_router",
    "_require_poster_or_user",
    "RuleIn",
    "RuleIdsIn",
    "MediaSettingsIn",
    "SelectTaskIn",
    "RebindTaskIn",
    "BatchStageIn",
    "BatchApplyTmdbIn",
    "CommitIn",
    "UndoIn",
    "media_status",
    "list_rules",
    "create_rule",
    "update_rule",
    "delete_rule",
    "get_settings",
    "save_settings",
    "organize_preview",
    "organize_preview_start",
    "organize_preview_status",
    "organize_preview_cancel",
    "organize_run",
    "scrape_run",
    "stop_active_media",
    "list_tasks",
    "select_task_candidate",
    "unstage_task",
    "ignore_task",
    "retry_task",
    "rebind_task",
    "batch_stage",
    "batch_apply_tmdb",
    "commit_tasks",
    "clear_finished_tasks",
    "search_tmdb_manual",
    "list_records",
    "undo_records",
    "_resolve_task_meta_dir",
    "inspect_local_meta",
    "get_local_poster",
]
