<template>
  <div>
  <div v-if="dirty" class="cfg-dirty-bar mb12">
    <el-tag type="danger" effect="plain" size="small">● 有未保存的更改</el-tag>
    <el-button size="small" :disabled="savingCfg" :loading="cancelingCfg" @click="cancelSettings">取消</el-button>
    <el-button type="primary" size="small" :loading="savingCfg" :disabled="cancelingCfg" @click="saveSettings">保存设置</el-button>
  </div>
  <el-form
    :model="cfg"
    label-position="top"
    class="cfg-form-full cfg-settings-form"
  >
    <div class="tip-box" style="margin-bottom: 12px">
      <strong>作用域提示：</strong>目录整理/媒体刮削/重复清理开关、模板、命名策略、定时整理、通知与 TMDB Key 为<strong>全局共享</strong>；目录规则、STRM 开关与前缀、Emby 联动（含自动刷新）及本地元数据目录（<code>{{ localMetaRelDir }}</code>）按当前工作区「<strong>{{ currentAccount?.name || '默认账户' }}</strong>」独立生效。
    </div>
    <div class="cfg-cards-grid">
    <!-- 四大模块功能总开关与自动化调度 -->
    <MediaModuleScheduleCard
      :cfg="cfg"
      :status="status"
      :next-runs="nextRuns"
      :can-org-schedule="canOrgSchedule"
      :org-schedule-hint="orgScheduleHint"
      :can-scrape-auto="canScrapeAuto"
      :scrape-auto-hint="scrapeAutoHint"
      :can-strm-auto="canStrmAuto"
      :strm-auto-hint="strmAutoHint"
      :switch-tab="switchTab"
    />

    <!-- 规范命名与路径模板 -->
    <div class="section-card">
      <div class="section-title">规范命名与路径模板</div>

      <div class="cfg-card-body">
        <el-form-item label="目录拼接 [tmdbid=xxx]">
          <div class="switch-row">
            <el-switch v-model="cfg.media_append_tmdb_tag" />
            <span class="tip-inline">Emby / Jellyfin / Infuse 零误识核心开关（例：<code>狂飙 (2023) [tmdbid=215403]</code>）</span>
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

    <!-- 刮削精准度与本地元数据 -->
    <div class="section-card">
      <div class="section-title">刮削精准度与本地元数据</div>

      <div class="cfg-card-body">
        <el-form-item label="自动锁定置信度阈值">
          <div class="slider-row">
            <el-slider v-model="cfg.media_scrape_confidence_threshold" :min="50" :max="99" show-input />
          </div>
          <div class="tip-block">≥ 此分数且领先第 2 候选分差 ≥ {{ cfg.media_scrape_margin_threshold }} 分才全自动改名；否则先挂起该条并等待人工确认</div>
        </el-form-item>

        <el-form-item label="一二名领先分差阈值">
          <el-input-number v-model="cfg.media_scrape_margin_threshold" :min="0" :max="40" :precision="0" :value-on-clear="0" />
          <span class="tip-inline">分（第 1 候选得分比第 2 候选高出此分差时才自动确认，防止同名翻拍影视误伤）</span>
        </el-form-item>

        <el-form-item label="TG 交互审批">
          <div class="feature-switches-grid" style="width: 100%">
            <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_scrape_tg_confirm }">
              <div class="feature-meta">
                <span class="feature-name">TG Bot 待确认快捷审批</span>
                <span class="feature-hint">低置信度待确认条目将附带候选按钮推送到 Telegram，点选即可确认并入队</span>
              </div>
              <el-switch v-model="cfg.media_scrape_tg_confirm" />
            </div>
          </div>
        </el-form-item>

        <el-form-item label="本地元数据与海报">
          <div class="meta-desc-box">
            <div class="mdb-head">
              <el-tag type="success" effect="plain" size="small">✔ 本地默认常驻开启</el-tag>
              <span class="mdb-title">自动生成标准 .nfo 元数据与海报/背景高清封面</span>
            </div>
            <div class="mdb-text">
              刮削成功后将在本地生成符合 Kodi / Emby / Jellyfin 规范的 <code>.nfo</code> 与海报，<b>绝不上传至 115 网盘</b>。
            </div>
          </div>
        </el-form-item>

        <el-form-item label="本地元数据存储目录">
          <div class="meta-desc-box">
            <div class="mdb-head">
              <el-tag type="info" effect="plain" size="small">🔒 系统自动隔离</el-tag>
              <code class="path-code">{{ localMetaRelDir }}</code>
            </div>
            <div class="mdb-text">
              默认工作区存于 <code>data/media_meta/</code>，其它工作区自动隔离于 <code>data/media_meta/acc_&lt;工作区ID&gt;/</code>（不可手动改写），以便整机迁移包按工作区统一打包备份。
            </div>
          </div>
        </el-form-item>
      </div>
    </div>

    <!-- STRM 直链与 Emby 联动 -->
    <MediaStrmCard :cfg="cfg" :dirty="dirty" />
    <MediaOpenListMountCard :cfg="cfg" />

    <!-- 115 防风控节流 -->
    <div class="section-card">
      <div class="section-title">115 防风控节流</div>

      <div class="cfg-card-body">
        <!-- 单次写操作随机延时 -->
        <el-form-item label="单次写操作随机延时">
          <div class="delay-inputs">
            <el-input-number v-model="cfg.media_op_delay_min" :min="0.3" :max="30" :step="0.2" :precision="1" :value-on-clear="0.8" />
            <span class="mx8">至</span>
            <el-input-number v-model="cfg.media_op_delay_max" :min="0.5" :max="60" :step="0.2" :precision="1" :value-on-clear="2.0" />
            <span class="tip-inline">秒（如遇 115 限流提示会自动退避拉长间隔）</span>
          </div>
        </el-form-item>

        <el-form-item label="全局防风控时段联动">
          <div class="tip-box is-warn" style="width: 100%">
            <div style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 6px">
              <span class="schedule-risk-badge" style="margin-left: 0">
                <el-icon><Lock /></el-icon> 受全局防风控时段保护
              </span>
              <el-button link type="primary" size="small" @click="$router.push('/settings?tab=schedule')">
                前往风控管理调整 →
              </el-button>
            </div>
            <div>
              当前全局防风控：
              <template v-if="cfg.risk_schedule_enabled">
                <b>允许时段 {{ cfg.risk_schedule_start }} ~ {{ cfg.risk_schedule_end }}</b>
                <template v-if="cfg.risk_jitter_min > 0">｜开工随机扰动 0~{{ cfg.risk_jitter_min }} 分钟</template>
              </template>
              <template v-else><b>全天候运行（未限制时段）</b></template>
              ｜拟人化连存小憩：{{ cfg.risk_batch_rest_enabled ? '已开启' : '未开启' }}
            </div>
          </div>
        </el-form-item>
      </div>
    </div>
    </div>

    <!-- 保存控制台操作栏 -->
    <div class="cfg-actions-card">
      <span v-if="dirty" class="tip-text">修改需点击「保存设置」后生效</span>
      <el-button size="large" :disabled="!dirty || savingCfg" :loading="cancelingCfg" @click="cancelSettings">
        取消更改
      </el-button>
      <el-button type="primary" size="large" :disabled="!dirty || cancelingCfg" :loading="savingCfg" @click="saveSettings">
        保存设置
      </el-button>
    </div>
  </el-form>

  <Teleport to="body">
    <SaveDock
      :visible="dirty"
      :loading="savingCfg"
      :canceling="cancelingCfg"
      @save="saveSettings"
      @cancel="cancelSettings"
    />
  </Teleport>
  </div>
</template>

<script setup>
import { computed, inject, nextTick, ref, watch } from 'vue'
import { Lock } from '@element-plus/icons-vue'
import { api, errMsg, toast } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import { useUnsavedGuard } from '../../composables/unsavedGuard'
import { useAccountStore } from '../../composables/accountStore'
import SaveDock from '../SaveDock.vue'
import MediaStrmCard from './MediaStrmCard.vue'
import MediaOpenListMountCard from './MediaOpenListMountCard.vue'
import MediaModuleScheduleCard from './MediaModuleScheduleCard.vue'

const { status, activeOrganizeRules, activeScrapeRules, loadStatus, switchTab } = inject('mediaCtx', {})
const { currentAccount, currentAccountId } = useAccountStore()
const localMetaRelDir = computed(() => {
  const aid = Number(cfg.value.account_id || currentAccountId.value || 1)
  return aid > 1 ? `data/media_meta/acc_${aid}/` : 'data/media_meta/'
})

const canOrgSchedule = computed(() =>
  !!cfg.value.media_organize_enabled && (activeOrganizeRules?.value?.length || 0) > 0,
)
const orgScheduleHint = computed(() => {
  if (!cfg.value.media_organize_enabled) return '需先开启顶部「目录整理」总开关'
  if ((activeOrganizeRules?.value?.length || 0) === 0) return '需先在「目录整理」添加并启用至少 1 条整理规则'
  return ''
})

const canScrapeAuto = computed(() =>
  !!cfg.value.media_scrape_enabled && !!status?.value?.tmdb_configured && (activeScrapeRules?.value?.length || 0) > 0,
)
const scrapeAutoHint = computed(() => {
  if (!cfg.value.media_scrape_enabled) return '需先开启顶部「媒体刮削」总开关'
  if (!status?.value?.tmdb_configured) return '需先在「订阅追剧」配置 TMDB API Key'
  if ((activeScrapeRules?.value?.length || 0) === 0) return '需先在「媒体刮削」添加并启用至少 1 条刮削目录'
  return ''
})

const strmFormReady = computed(() =>
  /^https?:\/\/\S+/i.test(String(cfg.value.media_strm_openlist_url || '').trim())
  && !!String(cfg.value.media_strm_openlist_mount || '').trim(),
)
const canStrmAuto = computed(() =>
  !!cfg.value.media_strm_enabled
  && strmFormReady.value
  && !!cfg.value.media_scrape_enabled
  && !!status?.value?.tmdb_configured
  && (activeScrapeRules?.value?.length || 0) > 0,
)
const strmAutoHint = computed(() => {
  if (!cfg.value.media_strm_enabled) return '需先开启顶部「STRM 生成」总开关'
  if (!strmFormReady.value) return '需先在下方填写有效的 OpenList 地址与挂载路径'
  if (!cfg.value.media_scrape_enabled) return '需先开启顶部「媒体刮削」总开关（增量 STRM 跟随刮削触发）'
  if (!status?.value?.tmdb_configured) return '需先在「订阅追剧」配置 TMDB API Key'
  if ((activeScrapeRules?.value?.length || 0) === 0) return '需先在「媒体刮削」添加并启用至少 1 条刮削目录'
  return ''
})

const DEFAULT_MOVIE_TPL = '{title} ({year}){tmdb_tag}/{title} ({year}){part_tag}{res_tag}{ext}'
const DEFAULT_TV_TPL = '{title} ({year}){tmdb_tag}/Season {season_00}/{title} - S{season_00}E{episode_00}{part_tag}{ext}'

function resetTemplate(kind) {
  if (kind === 'movie') {
    cfg.value.media_organize_template_movie = DEFAULT_MOVIE_TPL
    toast.info('已恢复电影默认路径模板（请点击「保存设置」生效）')
  } else {
    cfg.value.media_organize_template_tv = DEFAULT_TV_TPL
    toast.info('已恢复剧集默认路径模板（请点击「保存设置」生效）')
  }
}

const savingCfg = ref(false)
const cancelingCfg = ref(false)
const dirty = ref(false)
let suppressWatch = false
let baselineSnapshot = ''
const cfg = ref({
  media_organize_enabled: false,
  media_scrape_enabled: false,
  media_dedupe_enabled: false,
  media_organize_notify: true,
  media_scrape_notify: true,
  media_strm_notify: true,
  media_dedupe_notify: true,
  media_append_tmdb_tag: true,
  media_organize_template_movie: '{title} ({year}){tmdb_tag}/{title} ({year}){part_tag}{res_tag}{ext}',
  media_organize_template_tv: '{title} ({year}){tmdb_tag}/Season {season_00}/{title} - S{season_00}E{episode_00}{part_tag}{ext}',
  media_conflict_policy: 'skip',
  media_bdmv_prefer_best: false,
  wash_archive_dir: '',
  media_move_subtitles: true,
  media_skip_extras: true,
  media_extra_min_mb: 50,
  media_clean_empty_dirs: true,
  media_scrape_confidence_threshold: 85,
  media_scrape_margin_threshold: 12,
  media_scrape_write_local_nfo: true,
  media_scrape_download_poster: true,
  media_strm_enabled: false,
  media_strm_auto_on_scrape: false,
  media_strm_openlist_url: '',
  media_strm_openlist_mount: '',
  media_strm_pan_root: '',
  media_emby_url: '',
  media_emby_api_key: '',
  media_emby_api_key_configured: false,
  media_emby_auto_refresh: false,
  media_scrape_tg_confirm: false,
  media_local_meta_dir: '',
  media_op_delay_min: 0.8,
  media_op_delay_max: 2.0,
  media_organize_schedule_enabled: false,
  media_scrape_schedule_enabled: false,
  media_scrape_auto_on_new: false,
  media_organize_schedule_type: 'interval',
  media_organize_schedule_hours: 12,
  media_organize_fixed_times: ['06:00', '12:00', '18:00'],
  risk_schedule_enabled: false,
  risk_schedule_start: '22:00',
  risk_schedule_end: '08:00',
  risk_jitter_min: 0,
  risk_batch_rest_enabled: true,
})

const nextRuns = ref([])

const READONLY_SNAPSHOT_KEYS = [
  'wash_archive_dir',
  'risk_schedule_enabled',
  'risk_schedule_start',
  'risk_schedule_end',
  'risk_jitter_min',
  'risk_batch_rest_enabled',
  'media_emby_api_key_configured',
]

function takePolicySnapshot() {
  const snap = {}
  for (const [k, v] of Object.entries(cfg.value)) {
    if (!READONLY_SNAPSHOT_KEYS.includes(k)) snap[k] = v
  }
  return JSON.stringify(snap)
}

function lockBaseline() {
  baselineSnapshot = takePolicySnapshot()
  dirty.value = false
}

watch(cfg, () => {
  if (suppressWatch || !baselineSnapshot) return
  dirty.value = takePolicySnapshot() !== baselineSnapshot
}, { deep: true })

useUnsavedGuard(dirty, () => {
  dirty.value = false
})

async function loadSettings() {
  suppressWatch = true
  try {
    const { data } = await api.get('/api/media/settings')
    Object.assign(cfg.value, data)
    if (data && data.next_runs) {
      nextRuns.value = data.next_runs
    }
    await nextTick()
    lockBaseline()
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    suppressWatch = false
  }
}

const isValidHttpUrl = (val) => {
  try {
    const u = new URL(String(val || '').trim())
    return (u.protocol === 'http:' || u.protocol === 'https:') && Boolean(u.hostname)
  } catch {
    return false
  }
}

// 前端仅做明显不合规地址的快速拦截；真正的 SSRF 校验（含 DNS 解析结果检查）以后端
// backend/core/url_safety.py::validate_outbound_http_url 为准，两处规则需保持同步。
const isMetadataOrUnspecifiedHost = (val) => {
  try {
    const h = new URL(String(val || '').trim()).hostname.replace(/^\[|\]$/g, '').toLowerCase()
    return h === '0.0.0.0' || h === '::' || /^169\.254\./.test(h)
  } catch {
    return false
  }
}

const hasBadPathSegments = (val) => {
  const s = String(val || '')
  if (!s.trim()) return false
  if (s.includes('\\') || s.includes('\0')) return true
  return s.split('/').some((seg) => seg === '.' || seg === '..')
}

async function cancelSettings() {
  const ok = await confirmAction({
    title: '放弃未保存的更改？',
    message: '将丢弃当前在「媒体中心 → 策略与设置」中尚未保存的所有修改，并还原为上次已保存的配置。',
    confirmText: '放弃更改',
    cancelText: '继续编辑',
    type: 'warning',
    danger: true,
  })
  if (!ok) return
  cancelingCfg.value = true
  try {
    await loadSettings()
    toast.success('已取消更改，已还原为上次保存的配置')
  } finally {
    cancelingCfg.value = false
  }
}

async function saveSettings() {
  if (cfg.value.media_conflict_policy === 'replace_if_better' && !String(cfg.value.wash_archive_dir || '').trim()) {
    cfg.value.media_conflict_policy = 'skip'
    await alertWarning({ title: '无法保存设置', message: '启用「高画质替换」时，请先前往「系统设置 → 洗版升级」配置旧版归档目录。' })
    return
  }
  if (Number(cfg.value.media_op_delay_min) > Number(cfg.value.media_op_delay_max)) {
    cfg.value.media_op_delay_max = cfg.value.media_op_delay_min
    await alertWarning({ title: '延时参数不合规', message: '单次写操作随机延时的最小值不能大于最大值，已自动对齐，请确认后重试。' })
    return
  }
  if (cfg.value.media_organize_schedule_enabled && !canOrgSchedule.value) {
    cfg.value.media_organize_schedule_enabled = false
    await alertWarning({ title: '无法开启「定时整理」', message: orgScheduleHint.value })
    return
  }
  if (cfg.value.media_organize_schedule_enabled && cfg.value.media_organize_schedule_type === 'fixed_times') {
    const fixedTimes = Array.isArray(cfg.value.media_organize_fixed_times) ? cfg.value.media_organize_fixed_times.filter(Boolean) : []
    if (!fixedTimes.length) {
      cfg.value.media_organize_schedule_enabled = false
      await alertWarning({ title: '缺少定时整理时间点', message: '已选择「每天固定时间点」，请至少保留或添加一个执行时间点（如 04:00）。' })
      return
    }
  }
  if (cfg.value.media_scrape_auto_on_new && !canScrapeAuto.value) {
    cfg.value.media_scrape_auto_on_new = false
  }
  if (cfg.value.media_strm_auto_on_scrape && !canStrmAuto.value) {
    cfg.value.media_strm_auto_on_scrape = false
  }
  const scrollToStrm = () => document.getElementById('media-strm-card')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  const olUrl = String(cfg.value.media_strm_openlist_url || '').trim()
  const olMount = String(cfg.value.media_strm_openlist_mount || '').trim()
  const panRoot = String(cfg.value.media_strm_pan_root || '').trim()
  const wasStrmEnabled = Boolean(cfg.value.media_strm_enabled)
  if (cfg.value.media_strm_enabled || olUrl) {
    if (!isValidHttpUrl(olUrl)) {
      await alertWarning({
        title: wasStrmEnabled ? '无法开启「STRM 生成」' : 'OpenList 公网地址不合规',
        message: '请填写有效的 OpenList 公网地址（以 http:// 或 https:// 开头，例如 https://ol.example.com）。',
      })
      scrollToStrm()
      return
    }
    if (/^https?:\/\/(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])(?::|\/|$)/i.test(olUrl)) {
      await alertWarning({
        title: 'OpenList 地址不合规',
        message: 'OpenList 地址不能填写 127.0.0.1 或 localhost，否则手机/电视播放器 302 跳转后无法访问。',
      })
      scrollToStrm()
      return
    }
    if (isMetadataOrUnspecifiedHost(olUrl)) {
      await alertWarning({
        title: 'OpenList 地址不合规',
        message: 'OpenList 公网地址不能填写内网元数据或未指定地址（如 169.254.169.254 / 0.0.0.0）。',
      })
      scrollToStrm()
      return
    }
  }
  if (hasBadPathSegments(olMount)) {
    await alertWarning({
      title: 'OpenList 挂载路径不合规',
      message: '挂载路径前缀不能包含反斜杠、空字符或 . / .. 路径穿越段。',
    })
    scrollToStrm()
    return
  }
  if (hasBadPathSegments(panRoot)) {
    await alertWarning({
      title: '115 根路径剥离不合规',
      message: '根路径剥离不能包含反斜杠、空字符或 . / .. 路径穿越段。',
    })
    scrollToStrm()
    return
  }
  if (cfg.value.media_strm_enabled && !olMount) {
    await alertWarning({
      title: '无法开启「STRM 生成」',
      message: '请先在下方「STRM 直链与 Emby 联动」填写 OpenList 挂载路径前缀（如 /d/115媒体库），再保存设置。',
    })
    scrollToStrm()
    return
  }
  const embyUrl = String(cfg.value.media_emby_url || '').trim()
  if (cfg.value.media_emby_auto_refresh || embyUrl) {
    if (!isValidHttpUrl(embyUrl) || isMetadataOrUnspecifiedHost(embyUrl)) {
      await alertWarning({
        title: 'Emby 服务地址不合规',
        message: '请填写有效的 Emby 服务地址（以 http:// 或 https:// 开头，不能为元数据或 0.0.0.0 地址）。',
      })
      scrollToStrm()
      return
    }
    if (!cfg.value.media_emby_api_key_configured && !String(cfg.value.media_emby_api_key || '').trim()) {
      await alertWarning({
        title: '缺少 Emby API Key',
        message: '填写 Emby 服务地址或开启自动刷新时，请先在下方填写 Emby API Key 并点击「保存」。',
      })
      scrollToStrm()
      return
    }
  }
  savingCfg.value = true
  try {
    cfg.value.media_scrape_write_local_nfo = true
    cfg.value.media_scrape_download_poster = true
    cfg.value.media_local_meta_dir = ''
    const { data } = await api.put('/api/media/settings', cfg.value)
    suppressWatch = true
    if (data && data.normalized && typeof data.normalized === 'object') {
      Object.assign(cfg.value, data.normalized)
    }
    if (data && data.next_runs) {
      nextRuns.value = data.next_runs
    }
    await nextTick()
    lockBaseline()
    suppressWatch = false
    await loadStatus?.()
    toast.success('策略与设置已保存')
  } catch (e) {
    toast.error(errMsg(e))
  }
  finally { savingCfg.value = false }
}

defineExpose({
  loadSettings,
  isDirty: () => dirty.value,
})
</script>

<style scoped>
.cfg-sub-divider {
  margin: 16px 0 12px;
  padding-top: 14px;
  border-top: 1px dashed var(--saas-line, rgba(148, 163, 184, 0.35));
  font-size: 13.5px;
  font-weight: 600;
  color: var(--saas-text-main);
}
</style>
