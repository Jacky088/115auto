<template>
  <div>
    <!-- 规则表格工具栏：紧贴列表上方，便于直观管理与添加 -->
    <div class="rules-table-toolbar">
      <div class="rules-toolbar-left">
        <span class="rules-toolbar-title">归档规则列表</span>
        <el-tag v-if="rules.length" size="small" class="count-tag">共 {{ rules.length }} 条规则</el-tag>
        <span class="rules-toolbar-tip">按由上至下顺序依次扫描与移动</span>
      </div>
      <div class="rules-toolbar-right">
        <el-button type="primary" size="small" @click="$emit('add')">
          <el-icon><Plus /></el-icon>
          <span>添加归档规则</span>
        </el-button>
      </div>
    </div>

    <!-- 规则表格（桌面端） -->
    <div class="table-responsive-wrapper pc-only-table">
      <el-table :data="rules" size="small">
        <template #empty>
          <div class="rules-empty-box">
            <p>暂无归档规则，点击下方或上方「添加归档规则」配置对应关系</p>
            <el-button type="primary" plain size="small" style="margin-top: 6px" @click="$emit('add')">
              <el-icon><Plus /></el-icon>
              <span>添加归档规则</span>
            </el-button>
          </div>
        </template>
        <el-table-column label="归档模式" width="125">
          <template #default="{ row }">
            <el-tag
              :type="isLibraryMode(row) ? 'success' : 'primary'"
              effect="plain"
              size="small"
            >
              {{ isLibraryMode(row) ? '总库智能分流' : '一对一精确匹配' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="源目录（扫描位置）" min-width="190">
          <template #default="{ row }">
            <div style="display: flex; align-items: center; gap: 4px">
              <el-button class="dir-btn" style="flex: 1; min-width: 0" @click="$emit('pick-dir', { row, kind: 'move_source' })">
                <el-icon><FolderOpened /></el-icon>
                <span>{{ row.source_dir || '请选择源目录' }}</span>
              </el-button>
              <el-tooltip v-if="!sourceInRoutes(row)" placement="top" effect="dark"
                          content="该源目录不是任何分类的转存/云下载目录（分类路由未把文件落盘到这里）：按分类限定的规则可能匹配不到转存记录，请核对分类路由目录">
                <el-icon style="color: var(--el-color-warning); flex-shrink: 0">
                  <WarningFilled />
                </el-icon>
              </el-tooltip>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="目标目录（移入位置）" min-width="190">
          <template #default="{ row }">
            <el-button class="dir-btn" @click="$emit('pick-dir', { row, kind: 'move_target' })">
              <el-icon><FolderOpened /></el-icon>
              <span>{{ row.target_dir || '请选择目标目录' }}</span>
            </el-button>
          </template>
        </el-table-column>
        <el-table-column label="匹配关键词" width="130">
          <template #default="{ row }">
            <span v-if="isLibraryMode(row)">
              <el-tag type="info" size="small">自动识别总库子剧</el-tag>
            </span>
            <span v-else>
              <el-tag type="primary" effect="plain" size="small">
                {{ row.keyword || extractKeyword(row.target_dir) || '未设定' }}
              </el-tag>
            </span>
          </template>
        </el-table-column>
        <el-table-column width="118">
          <template #header>
            <span class="info-tip-label">
              <span>转存分类</span>
              <el-tooltip placement="top" effect="dark">
                <template #content>
                  按转存记录的分类限定本规则只认领该分类的文件（如 动漫 / 电视剧），用于同名剧跨库区分：<br />
                  · 同一源目录下多条规则建议都设置分类，避免同名剧集被排在前面的总库误认领；<br />
                  · 未限定分类的规则会自动避开已被其他规则按分类认领的文件；<br />
                  · 分类来自成功转存/云下载记录的落盘条目匹配，来源不明或历史无落盘记录的文件不会被限定分类的规则移动。
                </template>
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <template #default="{ row }">
            <div style="display: flex; align-items: center; gap: 2px">
              <el-tooltip placement="top" :disabled="!isStaleCategory(row)"
                          :content="`转存分类「${row.category}」已不在分类路由中（可能已改名或删除）：本规则将不会认领任何文件，请重新选择分类或清空`">
                <el-select
                  v-model="row.category"
                  size="small"
                  clearable
                  placeholder="不限"
                  style="width: 100px"
                  @change="$emit('save-rule', row)"
                >
                  <el-option v-for="c in categories" :key="c" :label="c" :value="c" />
                  <el-option v-if="isStaleCategory(row)" :label="`${row.category}（已失效）`" :value="row.category" />
                </el-select>
              </el-tooltip>
              <el-icon v-if="isStaleCategory(row)" style="color: var(--el-color-warning); flex-shrink: 0">
                <WarningFilled />
              </el-icon>
            </div>
          </template>
        </el-table-column>
        <el-table-column width="120">
          <template #header>
            <span class="info-tip-label">
              <span>媒体类型</span>
              <el-tooltip placement="top" effect="dark">
                <template #content>
                  按标题匹配时的文件归属判别（配合两库同名场景）：<br />
                  · 电影库：跳过带集数标识（S01E01/第1集）的文件，剧集交给剧集规则；<br />
                  · 剧集库：正常认领（含剧场版/特别篇）；<br />
                  · 自动：不区分，与历史行为一致。<br />
                  与规则顺序无关，无论哪条规则先执行结果一致。
                </template>
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <template #default="{ row }">
            <el-tooltip placement="top" :disabled="row.media_type !== 'movie'"
                        content="电影库规则会跳过带集数标识（S01E01/第1集）的文件，避免重名影片错位归档">
              <el-select v-model="row.media_type" size="small" style="width: 104px"
                         @change="$emit('save-rule', row)">
                <el-option label="自动" value="auto" />
                <el-option label="电影库" value="movie" />
                <el-option label="剧集库" value="tv" />
              </el-select>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column width="88">
          <template #header>
            <span class="info-tip-label">
              <span>云下载</span>
              <el-tooltip placement="top" effect="dark">
                <template #content>
                  云下载专用：按任务子目录名匹配（保留纯英文正片），自动过滤广告与 &lt;10MB 小文件，散落单文件与字幕不移动；仅限源目录为云下载目录时可用。
                </template>
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <template #default="{ row }">
            <el-tooltip placement="top" :disabled="!(row.dir_match && !cloudValid(row))"
                        content="源目录已不是当前配置的云下载目录，云下载模式不会生效，请修改源目录或关闭此开关">
              <div style="display: flex; align-items: center; gap: 4px">
                <el-switch v-model="row.dir_match" :active-value="1" :inactive-value="0"
                           :disabled="!row.dir_match && !cloudValid(row)"
                           @change="$emit('toggle-dir-match', row)" />
                <el-icon v-if="row.dir_match && !cloudValid(row)" style="color: var(--el-color-warning)">
                  <WarningFilled />
                </el-icon>
              </div>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column width="84">
          <template #header>
            <span class="info-tip-label">
              <span>英文片名</span>
              <el-tooltip placement="top" effect="dark" content="开启后允许纯英文文件名及英文库目录参与整理（默认仅处理含汉字资源）">
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <template #default="{ row }">
            <el-switch v-model="row.allow_english" :active-value="1" :inactive-value="0"
                       @change="$emit('save-rule', row)" />
          </template>
        </el-table-column>
        <el-table-column label="上次整理状态" width="140">
          <template #default="{ row }">
            <span v-if="row.last_run_at" style="font-size: var(--fs-caption); color: var(--saas-text-main)">
              {{ row.last_moved_count > 0 ? `移动 ${row.last_moved_count} 个文件` : '无新匹配文件' }}
            </span>
            <span v-else style="color: var(--saas-text-sub); font-size: var(--fs-caption)">尚未执行</span>
          </template>
        </el-table-column>
        <el-table-column label="启用" width="70">
          <template #default="{ row }">
            <el-tooltip placement="top" :disabled="!(row.dir_match && !cloudValid(row))"
                        content="云下载模式未生效（源目录已不是云下载目录）：请改回云下载目录，或关闭云下载开关回落基本规则后再启用">
              <span>
                <el-switch
                  v-model="row.enabled"
                  :active-value="1"
                  :inactive-value="0"
                  :disabled="!!(row.dir_match && !cloudValid(row) && !row.enabled)"
                  @change="$emit('save-rule', row)"
                />
              </span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="116" align="center" fixed="right">
          <template #default="{ row }">
            <div class="table-actions">
              <el-tooltip
                effect="dark"
                placement="top"
                :disabled="Boolean(row.enabled) && canPreview"
                :content="!row.enabled ? '请先启用该规则后再预览' : '请确保系统运行中、总开关已开启且无互斥任务执行中'"
              >
                <span>
                  <el-button type="primary" text size="small" :disabled="!row.enabled || !canPreview" @click="$emit('preview-rule', row)">预览</el-button>
                </span>
              </el-tooltip>
              <el-button type="danger" text size="small" @click="$emit('delete-rule', row.id)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 规则卡片列表（移动端 <=768px） -->
    <div class="mobile-card-list">
      <div v-if="!rules.length" class="rules-empty-box">
        <p>暂无归档规则，点击下方或上方「添加归档规则」配置对应关系</p>
        <el-button type="primary" plain size="small" style="margin-top: 6px" @click="$emit('add')">
          <el-icon><Plus /></el-icon>
          <span>添加归档规则</span>
        </el-button>
      </div>
      <div v-for="row in rules" :key="row.id" class="m-card-item am-m-card">
        <div class="m-card-head am-m-head">
          <div class="am-m-tags">
            <el-tag :type="isLibraryMode(row) ? 'success' : 'primary'" effect="plain" size="small">
              {{ isLibraryMode(row) ? '总库智能分流' : '一对一匹配' }}
            </el-tag>
            <template v-if="row.category">
              <CategoryTag :category="row.category" size="sm" />
              <span v-if="isStaleCategory(row)" style="font-size: var(--fs-caption); color: var(--el-color-warning); margin-left: 4px">已失效</span>
            </template>
            <el-tag v-if="row.media_type && row.media_type !== 'auto'" size="small" effect="plain">
              {{ row.media_type === 'movie' ? '电影库' : '剧集库' }}
            </el-tag>
            <el-tag v-if="!isLibraryMode(row)" size="small" type="primary" effect="plain">
              {{ row.keyword || extractKeyword(row.target_dir) || '未设定' }}
            </el-tag>
          </div>
          <el-switch
            v-model="row.enabled"
            size="small"
            :active-value="1"
            :inactive-value="0"
            :disabled="!!(row.dir_match && !cloudValid(row) && !row.enabled)"
            @change="$emit('save-rule', row)"
          />
        </div>

        <div class="am-m-paths">
          <button type="button" class="am-m-dir-btn" @click="$emit('pick-dir', { row, kind: 'move_source' })">
            <el-icon><FolderOpened /></el-icon>
            <span>{{ row.source_dir || '选择源目录' }}</span>
          </button>
          <span class="am-m-arrow" aria-hidden="true">→</span>
          <button type="button" class="am-m-dir-btn" @click="$emit('pick-dir', { row, kind: 'move_target' })">
            <el-icon><FolderOpened /></el-icon>
            <span>{{ row.target_dir || '选择目标目录' }}</span>
          </button>
        </div>

        <div v-if="!sourceInRoutes(row) || isStaleCategory(row) || (row.dir_match && !cloudValid(row))" class="am-m-warn">
          <el-icon><WarningFilled /></el-icon>
          <span v-if="row.dir_match && !cloudValid(row)">源目录已不是云下载目录，云下载模式未生效</span>
          <span v-else-if="isStaleCategory(row)">分类「{{ row.category }}」已不在分类路由中</span>
          <span v-else>源目录不是任何分类的转存/云下载目录</span>
        </div>

        <div class="m-card-meta">
          <span v-if="row.last_run_at">
            上次：{{ row.last_moved_count > 0 ? `移动 ${row.last_moved_count} 个文件` : '无新匹配文件' }}
          </span>
          <span v-else>上次：尚未执行</span>
          <span v-if="row.dir_match" class="am-m-flag">云下载模式</span>
          <span v-if="row.allow_english" class="am-m-flag">含英文片名</span>
        </div>

        <div class="m-card-actions am-m-actions">
          <el-button size="small" plain @click="openMobileConfig(row)">配置选项</el-button>
          <el-button size="small" type="primary" text :disabled="!row.enabled || !canPreview" @click="$emit('preview-rule', row)">
            预览
          </el-button>
          <el-button size="small" type="danger" text @click="$emit('delete-rule', row.id)">删除</el-button>
        </div>
      </div>
    </div>

    <!-- 移动端规则细项配置弹窗 -->
    <el-dialog
      v-model="cfgDialogVisible"
      title="规则匹配选项"
      width="min(520px, calc(100vw - 48px))"
      align-center
      destroy-on-close
    >
      <el-form v-if="cfgRow" label-position="top">
        <el-form-item label="转存分类">
          <el-select
            v-model="cfgRow.category"
            clearable
            placeholder="不限分类"
            style="width: 100%"
            @change="$emit('save-rule', cfgRow)"
          >
            <el-option v-for="c in categories" :key="c" :label="c" :value="c" />
            <el-option v-if="isStaleCategory(cfgRow)" :label="`${cfgRow.category}（已失效）`" :value="cfgRow.category" />
          </el-select>
        </el-form-item>
        <el-form-item label="媒体类型">
          <el-select v-model="cfgRow.media_type" style="width: 100%" @change="$emit('save-rule', cfgRow)">
            <el-option label="自动" value="auto" />
            <el-option label="电影库" value="movie" />
            <el-option label="剧集库" value="tv" />
          </el-select>
        </el-form-item>
        <div class="feature-switches-grid">
          <div class="feature-switch-pill" :class="{ 'is-active': !!cfgRow.dir_match, 'is-disabled': !cfgRow.dir_match && !cloudValid(cfgRow) }">
            <div class="feature-meta">
              <div class="feature-name">云下载目录模式</div>
              <div class="feature-hint">按任务子目录名匹配并过滤广告小文件</div>
            </div>
            <el-switch
              v-model="cfgRow.dir_match"
              :active-value="1"
              :inactive-value="0"
              :disabled="!cfgRow.dir_match && !cloudValid(cfgRow)"
              @change="$emit('toggle-dir-match', cfgRow)"
            />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': !!cfgRow.allow_english }">
            <div class="feature-meta">
              <div class="feature-name">允许英文片名</div>
              <div class="feature-hint">允许纯英文文件名及英文库目录参与整理</div>
            </div>
            <el-switch
              v-model="cfgRow.allow_english"
              :active-value="1"
              :inactive-value="0"
              @change="$emit('save-rule', cfgRow)"
            />
          </div>
        </div>
      </el-form>
      <template #footer>
        <el-button type="primary" @click="cfgDialogVisible = false">完成</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { extractKeyword, normPath } from './autoMoveUtils'

const props = defineProps({
  rules: {
    type: Array,
    default: () => []
  },
  moveSettings: {
    type: Object,
    default: () => ({})
  },
  cloudDirs: {
    type: Array,
    default: () => []
  },
  categories: {
    type: Array,
    default: () => []
  },
  routeDirs: {
    type: Array,
    default: () => []
  },
  canPreview: {
    type: Boolean,
    default: false
  }
})

defineEmits(['add', 'pick-dir', 'save-rule', 'delete-rule', 'toggle-dir-match', 'preview-rule'])

const isLibraryMode = (row) => row.mode === 'library' || ((!row.mode || row.mode === 'default') && props.moveSettings.auto_move_mode === 'library')
const cloudValid = (row) => (props.cloudDirs || []).includes(normPath(row.source_dir))
const isStaleCategory = (row) => !!row.category && !(props.categories || []).includes(row.category)
const sourceInRoutes = (row) => !row.source_dir || (props.routeDirs || []).includes(normPath(row.source_dir))

const cfgDialogVisible = ref(false)
const cfgRow = ref(null)
const openMobileConfig = (row) => {
  cfgRow.value = row
  cfgDialogVisible.value = true
}
</script>
