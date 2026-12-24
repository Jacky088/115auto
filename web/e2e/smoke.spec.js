import { expect, test } from '@playwright/test'

test.describe('115AutoSave UI Smoke', () => {
  test('renders authenticated app views without console errors or horizontal overflow', async ({ page }) => {
    let currentPath = ''
    const errors = []
    page.on('pageerror', (err) => errors.push(`${currentPath}: ${err.stack || err.message}`))
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(`${currentPath}: ${msg.text()}`)
    })

    await page.addInitScript(() => localStorage.setItem('logged_in', '1'))
    if (typeof page.routeWebSocket === 'function') {
      await page.routeWebSocket('**/ws/**', () => {})
    }

    // Mock 后端核心接口以便纯前端构建产物独立完成冒烟巡检
    await page.route('**/api/**', async (route) => {
      const url = route.request().url()
      if (url.includes('/api/auth/me')) {
        return route.fulfill({ json: { authenticated: true, setup: false, username: 'admin' } })
      }
      if (url.includes('/api/wizard/status')) {
        return route.fulfill({ json: { completed: true, cookie_ok: true } })
      }
      if (url.includes('/api/system/state')) {
        return route.fulfill({
          json: {
            running: true,
            setup_completed: true,
            paused: false,
            auto_stop_reason: '',
            space_blocked: false,
            ready: true,
            reasons: [],
          },
        })
      }
      if (url.includes('/api/health')) {
        return route.fulfill({ json: { ok: true, version: '3.1.0' } })
      }
      if (url.includes('/api/version')) {
        return route.fulfill({ json: { version: '3.1.0' } })
      }
      if (url.includes('/api/dashboard/stats')) {
        return route.fulfill({
          json: {
            today_success: 12,
            today_failed: 1,
            quota: 12,
            daily_limit: 50,
            queue: 0,
            channels: 3,
            risk_115: { level: 0, max_level: 4, pace_factor: 1, cooling: false, cooldown_remaining_sec: 0 },
            categories: {
              all: { total: 0, total_size: 0, items: [] },
              '30d': { total: 0, total_size: 0, items: [] },
              '7d': { total: 0, total_size: 0, items: [] },
            },
            trend: [
              { date: '11-24', full_date: '2026-11-24', success: 8, failed: 0, blocked: 1, size_gb: 12.4 },
              { date: '11-25', full_date: '2026-11-25', success: 12, failed: 1, blocked: 0, size_gb: 18.2 },
            ],
          },
        })
      }
      if (url.includes('/api/dashboard/recent')) {
        return route.fulfill({ json: [] })
      }
      if (url.includes('/api/account/115/status')) {
        return route.fulfill({ json: { ok: true, space: { total: 1e12, use: 2e11, free: 8e11, ratio: 20 } } })
      }
      if (url.includes('/api/settings')) {
        return route.fulfill({
          json: {
            tg_mode: 'polling',
            enable_share_transfer: true,
            enable_offline_download: true,
            daily_limit: 50,
            poll_interval_min: 30,
            poll_interval_max: 120,
            transfer_interval_min: 60,
            transfer_interval_max: 180,
            retry_backoff: [60, 300, 1800],
            webhook_preset: 'wecom',
          },
        })
      }
      if (url.includes('/api/accounts')) {
        return route.fulfill({
          json: {
            accounts: [{ id: 1, name: '默认账户', enabled: true, is_default: true, cookie_ok: true }],
            default_account_id: 1,
          },
        })
      }
      if (url.includes('/api/rules')) {
        return route.fulfill({ json: { rules: [], routes: [], unclassified_action: 'skip' } })
      }
      if (url.includes('/api/channels') || url.includes('/api/blacklist') || url.includes('/api/subscriptions')) {
        return route.fulfill({ json: [] })
      }
      if (url.includes('/api/transfers')) {
        return route.fulfill({ json: { total: 0, items: [], status_counts: { all: 0 } } })
      }
      if (url.includes('/api/media/status')) {
        return route.fulfill({
          json: {
            running: true,
            tmdb_configured: true,
            strm_configured: true,
            enabled: { organize: true, scrape: true, strm: true, dedupe: true },
            gate: { busy: false, active_mode: 'none', state: 'idle' },
            counts: { need_confirm: 0, staged: 0, queued: 0, running: 0, done: 0, skipped: 0, failed: 0, ignored: 0 },
            last_run: {},
            schedule: {},
          },
        })
      }
      if (url.includes('/api/media/rules') || url.includes('/api/media/tasks') || url.includes('/dedupe/rules')) {
        return route.fulfill({ json: [] })
      }
      if (url.includes('/api/files/list')) {
        return route.fulfill({ json: { items: [], total: 0, cid: '0', path: [{ id: '0', name: '根目录' }] } })
      }
      if (url.includes('/api/logs/days')) {
        return route.fulfill({ json: [{ d: '2026-12-10', c: 1 }] })
      }
      if (url.includes('/api/logs')) {
        return route.fulfill({ json: { items: [], total: 0 } })
      }
      if (url.includes('/api/auto-move/rules')) {
        return route.fulfill({
          json: {
            system_running: true,
            rules: [],
            categories: [],
            route_dirs: [],
            mixed_sources: [],
            cloud_dirs: [],
            settings: { auto_move_enabled: false, auto_move_mode: 'library' },
            is_organizing: false,
            active_mode: 'none',
            exclusive_busy: false,
            gate_state: 'idle',
            drain_status: { unfinished: 0 },
            next_runs: [],
            last_result: {},
          },
        })
      }
      if (url.includes('/api/auto-move/settings')) {
        return route.fulfill({ json: { auto_move_enabled: false, auto_move_mode: 'library' } })
      }
      return route.fulfill({ json: {} })
    })

    const routesToCheck = [
      '/dashboard',
      '/transfers',
      '/dirs',
      '/match',
      '/media',
      '/subscriptions',
      '/files',
      '/account',
      '/history',
      '/settings',
    ]
    for (const path of routesToCheck) {
      currentPath = path
      await page.goto(`/#${path}`, { waitUntil: 'domcontentloaded' })
      await page.waitForTimeout(350)
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
      expect(overflow, `${path} horizontal overflow`).toBeLessThanOrEqual(2)
    }

    // 验证 /settings 页顶部搜索框 (ElAutocomplete) 正常渲染且切换暗黑模式无异常
    await expect(page.locator('.settings-page .el-autocomplete input')).toBeVisible()
    await page.evaluate(() => document.documentElement.classList.add('dark'))
    await page.waitForTimeout(150)
    await expect(page.locator('html')).toHaveClass(/dark/)

    expect(errors, `Console/Page errors: ${errors.join('; ')}`).toEqual([])
  })
})
