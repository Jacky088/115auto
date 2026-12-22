<template>
  <!-- 规范命名与路径模板 -->
  <div class="section-card">
    <div class="section-title">规范命名与路径模板</div>

    <div class="cfg-card-body">
      <el-form-item label="目录拼接 TMDB 标签">
        <div class="feature-switches-grid" style="width: 100%">
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_append_tmdb_tag }">
            <div class="feature-meta">
              <span class="feature-name">目录名附加 [tmdbid=xxx]</span>
              <span class="feature-hint">Emby / Jellyfin / Infuse 零误识核心开关（例：狂飙 (2023) [tmdbid=215403]）</span>
            </div>
            <el-switch v-model="cfg.media_append_tmdb_tag" />
          </div>
        </div>
      </el-form-item>

      <el-form-item label="电影目标路径模板">
        <div style="display: flex; align-items: center; gap: 8px; width: 100%">
          <el-input v-model="cfg.media_organize_template_movie" style="flex: 1; min-width: 0" />
          <el-button
            size="small"
            plain
            :disabled="cfg.media_organize_template_movie === DEFAULT_MOVIE_TPL"
            @click="resetTemplate('movie')"
          >
            恢复默认
          </el-button>
        </div>
        <div class="tip-block">可用变量：<code>{title} {year} {year_tag} {tmdb_id} {tmdb_tag} {part_tag} {res_tag} {resolution} {ext}</code></div>
      </el-form-item>

      <el-form-item label="剧集目标路径模板">
        <div style="display: flex; align-items: center; gap: 8px; width: 100%">
          <el-input v-model="cfg.media_organize_template_tv" style="flex: 1; min-width: 0" />
          <el-button
            size="small"
            plain
            :disabled="cfg.media_organize_template_tv === DEFAULT_TV_TPL"
            @click="resetTemplate('tv')"
          >
            恢复默认
          </el-button>
        </div>
        <div class="tip-block">可用变量：<code>{title} {year} {year_tag} {tmdb_id} {tmdb_tag} {season} {season_00} {episode} {episode_00} {part_tag} {res_tag} {resolution} {ext}</code></div>
      </el-form-item>
    </div>
  </div>

  <!-- 洗版冲突与附件净化 -->
  <div class="section-card">
    <div class="section-title">洗版冲突与附件净化</div>

    <div class="cfg-card-body">
      <el-form-item label="重名冲突策略">
        <el-radio-group v-model="cfg.media_conflict_policy">
          <el-radio-button value="skip">安全跳过</el-radio-button>
          <el-radio-button value="replace_if_better">高画质替换（旧版移至归档目录）</el-radio-button>
          <el-radio-button value="keep_both">保留双版本</el-radio-button>
        </el-radio-group>
      </el-form-item>

      <el-form-item v-if="cfg.media_conflict_policy === 'replace_if_better'" label="原盘优先策略">
        <div class="feature-switches-grid" style="width: 100%">
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_bdmv_prefer_best }">
            <div class="feature-meta">
              <span class="feature-name">BDMV 蓝光原盘优先</span>
              <span class="feature-hint">默认以 BDMV 原盘为最优版本，自动替换普通视频且不被普通视频覆盖</span>
            </div>
            <el-switch v-model="cfg.media_bdmv_prefer_best" />
          </div>
        </div>
      </el-form-item>

      <el-form-item v-if="cfg.media_conflict_policy === 'replace_if_better'" label="旧版归档目录">
        <div v-if="cfg.wash_archive_dir" style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap; width: 100%">
          <el-tag type="info" effect="plain" size="default">
            📁 {{ cfg.wash_archive_dir }}
          </el-tag>
          <el-button link type="primary" size="small" @click="$router.push('/settings?tab=wash')">
            前往「系统设置 → 洗版升级」修改 →
          </el-button>
        </div>
        <div v-else class="tip-box is-warn" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; width: 100%">
          <span>⚠️ 尚未在「系统设置 → 洗版升级」配置旧版归档目录，当前无法启用高画质替换。</span>
          <el-button type="primary" plain size="small" @click="$router.push('/settings?tab=wash')">
            前往配置归档目录 →
          </el-button>
        </div>
        <div class="tip-block">
          旧版归档目录统一在「系统设置 → 洗版升级」配置；替换时旧版将移入此目录，不直接删除。
        </div>
      </el-form-item>

      <el-form-item label="附件与目录净化">
        <div class="feature-switches-grid">
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_move_subtitles }">
            <div class="feature-meta">
              <span class="feature-name">配套字幕随动</span>
              <span class="feature-hint">随主视频自动重命名并移动</span>
            </div>
            <el-switch v-model="cfg.media_move_subtitles" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_skip_extras }">
            <div class="feature-meta">
              <span class="feature-name">过滤非正片杂项</span>
              <span class="feature-hint">自动跳过预告/样片/花絮</span>
            </div>
            <el-switch v-model="cfg.media_skip_extras" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_clean_empty_dirs }">
            <div class="feature-meta">
              <span class="feature-name">清理旧空子目录</span>
              <span class="feature-hint">批末自动删除已搬空的旧目录</span>
            </div>
            <el-switch v-model="cfg.media_clean_empty_dirs" />
          </div>
        </div>
      </el-form-item>

      <el-form-item v-if="cfg.media_skip_extras" label="电影最小正片体积">
        <el-input-number v-model="cfg.media_extra_min_mb" :min="0" :max="2048" :step="10" :precision="0" :value-on-clear="0" />
        <span class="tip-inline">MB（小于该值的非 ISO 电影视作预告样片跳过；剧集不受此限）</span>
      </el-form-item>
    </div>
  </div>
</template>

<script setup>
import { toast } from '../../api'

const props = defineProps({
  cfg: { type: Object, required: true },
})

const DEFAULT_MOVIE_TPL = '{title} ({year}){tmdb_tag}/{title} ({year}){part_tag}{res_tag}{ext}'
const DEFAULT_TV_TPL = '{title} ({year}){tmdb_tag}/Season {season_00}/{title} - S{season_00}E{episode_00}{part_tag}{ext}'

function resetTemplate(kind) {
  if (kind === 'movie') {
    props.cfg.media_organize_template_movie = DEFAULT_MOVIE_TPL
    toast.info('已恢复电影默认路径模板（请点击「保存设置」生效）')
  } else {
    props.cfg.media_organize_template_tv = DEFAULT_TV_TPL
    toast.info('已恢复剧集默认路径模板（请点击「保存设置」生效）')
  }
}
</script>
