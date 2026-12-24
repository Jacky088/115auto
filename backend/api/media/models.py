"""媒体模块 Pydantic 请求模型与海报鉴权依赖。"""
from __future__ import annotations

from fastapi import Cookie, Header, HTTPException
from typing import Literal

from pydantic import BaseModel, Field

from ... import auth


def _require_poster_or_user(
    authorization: str | None = Header(default=None),
    sa_poster: str | None = Cookie(default=None),
    sa_auth: str | None = Cookie(default=None),
):
    """兼容 `<img>` 标签鉴权：Bearer Token / 海报专用 Cookie / 登录态 Cookie 任一有效即可。"""
    candidates = []
    if authorization and authorization.lower().startswith("bearer "):
        candidates.append(authorization.split(None, 1)[1].strip())
    if sa_poster:
        candidates.append(sa_poster.strip())
    if sa_auth:
        candidates.append(sa_auth.strip())
    if not any(auth.check_token(tok) for tok in candidates if tok):
        raise HTTPException(401, "未登录或海报访问凭证已过期")


class RuleIn(BaseModel):
    name: str = ""
    source_dir: str
    target_dir: str = ""
    media_type: str = "auto"   # auto | movie | tv
    organize_enabled: bool = True
    scrape_enabled: bool = True
    enabled: bool = True


class RuleIdsIn(BaseModel):
    rule_ids: list[int] | None = Field(default=None, max_length=500)
    include_ids: list[str] | None = Field(default=None, max_length=10000)
    confirm_large: bool = False  # 预估目录超过 2 万时，前端确认后置 true 再发起预览


class MediaSettingsIn(BaseModel):
    media_organize_enabled: bool | None = None
    media_scrape_enabled: bool | None = None
    media_dedupe_enabled: bool | None = None
    media_organize_notify: bool | None = None
    media_scrape_notify: bool | None = None
    media_strm_notify: bool | None = None
    media_dedupe_notify: bool | None = None
    media_append_tmdb_tag: bool | None = None
    media_organize_template_movie: str | None = None
    media_organize_template_tv: str | None = None
    media_conflict_policy: str | None = None
    media_bdmv_prefer_best: bool | None = None
    media_move_subtitles: bool | None = None
    media_skip_extras: bool | None = None
    media_extra_min_mb: int | None = None
    media_clean_empty_dirs: bool | None = None
    media_scrape_confidence_threshold: int | None = None
    media_scrape_margin_threshold: int | None = None
    media_scrape_write_local_nfo: bool | None = None
    media_scrape_download_poster: bool | None = None
    media_strm_enabled: bool | None = None
    media_strm_auto_on_scrape: bool | None = None
    media_strm_deploy_region: Literal["domestic", "overseas"] | None = None
    media_strm_mode: Literal["gateway", "openlist"] | None = None
    media_strm_gateway_url: str | None = None
    media_strm_gateway_allow_loopback: bool | None = None
    media_strm_link_channel: Literal["p115_cookie", "openlist", "p115_open"] | None = None
    media_strm_cache_ttl_min: int | None = None
    media_strm_cookie_app: str | None = None
    media_strm_sync_subtitles: bool | None = None
    media_strm_openlist_url: str | None = None
    media_strm_openlist_mount: str | None = None
    media_strm_pan_root: str | None = None
    media_strm_acl_mode: Literal["blacklist", "whitelist"] | None = None
    media_strm_acl_block_empty_ua: bool | None = None
    media_strm_acl_preset_downloaders: bool | None = None
    media_strm_acl_preset_browsers: bool | None = None
    media_strm_acl_preset_probes: bool | None = None
    media_strm_acl_selected_presets: list[str] | None = None
    media_strm_acl_rules: list[dict] | None = None
    media_openlist_storage_id: str | None = None
    media_openlist_fs_mount: str | None = None
    media_emby_url: str | None = None
    media_emby_api_key: str | None = None
    media_emby_auto_refresh: bool | None = None
    media_strm_emby_local_prefix: str | None = None
    media_strm_emby_container_prefix: str | None = None
    media_scrape_tg_confirm: bool | None = None
    media_scrape_wait_seconds: int | None = None
    media_local_meta_dir: str | None = None
    media_op_delay_min: float | None = None
    media_op_delay_max: float | None = None
    media_organize_schedule_enabled: bool | None = None
    media_scrape_schedule_enabled: bool | None = None
    media_scrape_auto_on_new: bool | None = None
    media_organize_schedule_type: str | None = None
    media_organize_schedule_hours: int | None = None
    media_organize_fixed_times: list[str] | str | None = None


class SelectTaskIn(BaseModel):
    cand_idx: int | None = None
    tmdb_id: int | None = None
    kind: Literal["movie", "tv"] = "movie"


class RebindTaskIn(BaseModel):
    tmdb_id: int
    kind: Literal["movie", "tv"] = "movie"


class BatchStageIn(BaseModel):
    mode: Literal["auto_top1", "ignore_all"] = "auto_top1"
    min_score: float = 0.0


class BatchApplyTmdbIn(BaseModel):
    parsed_title: str
    tmdb_id: int
    kind: Literal["movie", "tv"] = "tv"


class CommitIn(BaseModel):
    task_ids: list[int] | None = Field(default=None, max_length=500)
    tg_batch_id: str = Field(default="", max_length=64)


class UndoIn(BaseModel):
    record_id: int = 0
    batch_id: str = ""
