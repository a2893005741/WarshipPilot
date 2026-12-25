import { expect, test, type Page } from '@playwright/test'

const subscriptions = new WeakMap<Page, string[][]>()

test.beforeEach(async ({page}) => {
  const topics: string[][] = []
  subscriptions.set(page, topics)
  page.on('websocket', socket => socket.on('framesent', frame => {
    const message = JSON.parse(frame.payload.toString())
    if (message.method === 'events.subscribe') topics.push(message.params.topics)
  }))
  await page.goto('/#key=mobile-e2e')
  await expect(page.locator('.mobile-bottom-nav')).toBeVisible()
  await expect(page.locator('.scheduler-toggle').first()).toBeEnabled()
  await page.screenshot({path: test.info().outputPath('mobile-overview.png'), animations: 'disabled'})
})

test('手机导航、任务抽屉与全局页面间返回', async ({page}) => {
  await page.getByRole('button', {name: '选择任务', exact: true}).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  await page.screenshot({path: test.info().outputPath('mobile-tasks.png'), animations: 'disabled'})
  await dialog.getByRole('textbox', {name: '搜索任务', exact: true}).fill('远征')
  await dialog.locator('.task-submenu-item').first().click()
  await expect(dialog).not.toBeVisible()
  await expect(page).toHaveURL(/\/task\/expedition$/)
  await expect(page.locator('.task-config-modern')).toBeVisible()
  await page.getByRole('button', {name: '更多功能', exact: true}).click()
  await page.getByRole('dialog').getByRole('link', {name: '界面设置', exact: true}).click()
  await expect(page).toHaveURL(/\/interface$/)
  await page.getByRole('button', {name: '选择任务', exact: true}).click()
  await page.getByRole('dialog').getByRole('textbox', {name: '搜索任务', exact: true}).fill('远征')
  await page.getByRole('dialog').locator('.task-submenu-item').first().click()
  await expect(page).toHaveURL(/\/i\/[^/]+\/task\/expedition$/)
})

test('抽屉可点击遮罩关闭且键盘焦点不进入背景', async ({page}) => {
  await page.getByRole('button', {name: '更多功能', exact: true}).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Shift+Tab')
  expect(await page.getByRole('dialog').evaluate(node => node.contains(document.activeElement))).toBe(true)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).not.toBeVisible()
  await page.getByRole('button', {name: '更多功能', exact: true}).click()
  await page.locator('.mobile-menu-backdrop').click({position: {x: 10, y: 10}})
  await expect(page.getByRole('dialog')).not.toBeVisible()
})

test('调度器可启停，日志与画面可切换', async ({page}) => {
  await page.locator('.scheduler-toggle').click()
  await expect(page.locator('[data-apu-component="scheduler"]')).toHaveAttribute('data-state', 'running')
  await page.locator('.scheduler-toggle').click()
  await expect(page.locator('[data-apu-component="scheduler"]')).toHaveAttribute('data-state', 'stopped')
  await page.getByRole('button', {name: '日志与画面', exact: true}).click()
  await expect(page.locator('.monitor-panel')).toBeVisible()
  await expect(page.locator('.instance-page-rail-wrap')).not.toBeVisible()
  await page.locator('.monitor-tabs button').nth(1).click()
  await expect(page.locator('.preview-stage')).toBeVisible()
  await expect.poll(() => subscriptions.get(page)?.at(-1)).toContain('preview')
  await page.getByRole('button', {name: '运行与任务', exact: true}).click()
  await expect.poll(() => subscriptions.get(page)?.at(-1)).not.toContain('preview')
  await page.getByRole('button', {name: '日志与画面', exact: true}).click()
  await expect.poll(() => subscriptions.get(page)?.at(-1)).toContain('preview')
})

test('运行日志默认保留告警，切换完整日志才显示坐标', async ({page}) => {
  await page.getByRole('button', {name: '日志与画面', exact: true}).click()
  const panel = page.locator('.log-content')
  await expect(panel.locator('.banner-title-text')).toHaveText('出征方案 C')
  await expect(panel.locator('.stage-title')).toHaveText('第 1 战')
  await expect(panel.locator('.error-title')).toHaveText('「出征方案 C」执行失败')
  await expect(panel.locator('.error-body')).toContainText('检查游戏是否卡住或有弹窗遮挡')
  await expect(panel).toContainText('10 分钟后重试')
  await expect(panel).not.toContainText('123,456')
  await expect(panel).toContainText('[舰队] 第二舰队')
  await expect.poll(() => panel.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
  await panel.screenshot({path: test.info().outputPath('mobile-task-log.png'), animations: 'disabled'})
  await page.getByRole('button', {name: '展开日志筛选'}).click()
  const level = page.getByRole('combobox', {name: '日志级别'})
  await expect(level).toContainText('运行日志')
  await level.click()
  await page.getByRole('option', {name: '完整日志'}).click()
  await expect(panel).toContainText('123,456')
  await expect(panel).toContainText('10 分钟后重试')
  await level.click()
  await page.getByRole('option', {name: '运行日志'}).click()
  await expect(panel).not.toContainText('123,456')
})

test('小屏页面不横向溢出，参数可保存并重新读取', async ({page}) => {
  const base = new URL(page.url()).hash.slice(1).replace(/\/overview$/, '')
  await page.goto(`/#${base}/task/expedition`)
  const interval = page.locator('input[id="expedition.Scheduler.IntervalMinutes"]')
  await expect(interval).toBeVisible()
  await page.screenshot({path: test.info().outputPath('mobile-config.png'), animations: 'disabled'})
  await interval.fill('37')
  await interval.blur()
  await expect(page.locator('.edit-error')).toHaveCount(0)
  await expect.poll(async () => {
    const response = await page.request.get('/api/config?task=expedition', {headers: {Authorization: 'Bearer mobile-e2e'}})
    return (await response.json()).values.Scheduler.IntervalMinutes
  }).toBe(37)
  await page.reload()
  await expect(interval).toHaveValue('37')
  for (const width of [320, 390, 768, 950]) {
    await page.setViewportSize({width, height: 844})
    for (const path of ['/overview', '/statistics', '/task/expedition', '/task/general', '/task/sortie', '/task/decisive', '/device', '/tools/capture', '/tools/rules', '/tools/samples', '/tools/import']) {
      await page.goto(`/#${base}${path}`)
      await expect(page.locator(path === '/overview' ? '.instance-page-grid' : path.startsWith('/task/') ? '.task-config-modern' : '.warship-page')).toBeVisible()
      await expect(page.locator('[data-slot="loading"]')).toHaveCount(0)
      expect(await page.locator('main').evaluate(node => node.scrollWidth <= node.clientWidth + 1), `${width}px ${path}`).toBe(true)
    }
  }
})

test('手机端资源统计页面可正常下滑查看各视图', async ({page}) => {
  const base = new URL(page.url()).hash.slice(1).replace(/\/overview$/, '')
  await page.setViewportSize({width: 390, height: 844})
  await page.goto(`/#${base}/statistics`)
  await expect(page.locator('.ws-stats-page')).toBeVisible()
  await expect(page.locator('[data-slot="loading"]')).toHaveCount(0)

  const assertScrollable = async (label: string) => {
    const main = page.locator('main')
    const metrics = await main.evaluate(el => {
      el.scrollTop = 0
      const cs = getComputedStyle(el)
      return {
        overflowY: cs.overflowY,
        clientH: el.clientHeight,
        scrollH: el.scrollHeight,
        scrollW: el.scrollWidth,
        clientW: el.clientWidth,
      }
    })
    expect(metrics.overflowY, `${label} overflowY`).toBe('auto')
    expect(metrics.scrollW, `${label} 横向不溢出`).toBeLessThanOrEqual(metrics.clientW + 1)
    expect(metrics.scrollH, `${label} 内容应超出视口可滚动`).toBeGreaterThan(metrics.clientH)
    await main.evaluate(el => { el.scrollTop = 260 })
    const afterScroll = await main.evaluate(el => el.scrollTop)
    expect(afterScroll, `${label} 应能向下滚动`).toBeGreaterThan(0)
  }

  await assertScrollable('库存走势与概览')
  await page.getByRole('tab', {name: '各远征 24h 总收益'}).click()
  await expect(page.locator('.ws-squad-panel')).toBeVisible()
  await assertScrollable('各远征 24h 总收益')
  await page.getByRole('tab', {name: '远征规划与排行'}).click()
  await expect(page.locator('.ws-planner-wrap')).toBeVisible()
  await assertScrollable('远征规划与排行')
})

test('出征预设下拉选择后立即应用，通用多选区默认折叠并支持批量操作', async ({page}) => {
  const base = new URL(page.url()).hash.slice(1).replace(/\/overview$/, '')
  await page.goto(`/#${base}/task/sortie`)
  const presetTrigger = page.getByRole('combobox', {name: '出征预设', exact: true})
  await expect(presetTrigger).toBeVisible()
  await presetTrigger.click()
  await page.getByRole('option', {name: '2-1胖次', exact: true}).click()
  await expect.poll(async () => {
    const response = await page.request.get('/api/config?task=sortie', {headers: {Authorization: 'Bearer mobile-e2e'}})
    const values = (await response.json()).values
    return [values.Map['2-1胖次C'], values.Map.章C, values.Battle.一战罗盘C]
  }).toEqual([true, 1, 2])

  await presetTrigger.click()
  await page.getByRole('option', {name: '自定义', exact: true}).click()
  await expect.poll(async () => {
    const response = await page.request.get('/api/config?task=sortie', {headers: {Authorization: 'Bearer mobile-e2e'}})
    return (await response.json()).values.Map.自定义C
  }).toBe(true)

  await page.goto(`/#${base}/task/general`)
  const dropSection = page.locator('[id="compact:general.Drop.ships"]')
  await expect(dropSection).toBeVisible()
  await expect(dropSection.getByRole('checkbox', {name: '捞U1206', exact: true})).toHaveCount(0)
  await dropSection.getByRole('button', {name: '展开选择', exact: true}).click()
  const u1206 = dropSection.getByRole('checkbox', {name: '捞U1206', exact: true})
  await expect(u1206).toBeVisible()
  await u1206.click()
  await expect.poll(async () => {
    const response = await page.request.get('/api/config?task=general', {headers: {Authorization: 'Bearer mobile-e2e'}})
    return (await response.json()).values.Drop.捞U1206
  }).toBe(true)
  await dropSection.getByRole('button', {name: '清空', exact: true}).click()
  await expect.poll(async () => {
    const response = await page.request.get('/api/config?task=general', {headers: {Authorization: 'Bearer mobile-e2e'}})
    return (await response.json()).values.Drop.捞U1206
  }).toBe(false)
})

test('桌面显示侧栏及双列总览', async ({page}) => {
  await page.setViewportSize({width: 1440, height: 1000})
  await expect(page.locator('.mobile-bottom-nav')).not.toBeVisible()
  await expect(page.locator('.sidebar')).toBeVisible()
  await expect(page.locator('.instance-page-rail-wrap')).toBeVisible()
  await expect(page.locator('.monitor-panel')).toBeVisible()
})

test('演习参数可保存，显示真实执行策略并可安排立刻运行', async ({page}) => {
  const base = new URL(page.url()).hash.slice(1).replace(/\/overview$/, '')
  await page.goto(`/#${base}/task/exercise`)
  const enabled = page.getByRole('switch', {name: '启用任务', exact: true})
  await expect(enabled).toBeEnabled()
  await enabled.click()
  await page.getByRole('combobox', {name: '演习舰队', exact: true}).click()
  await page.getByRole('option', {name: '第四舰队', exact: true}).click()
  await page.getByRole('combobox', {name: '演习阵型', exact: true}).click()
  await page.getByRole('option', {name: '单横', exact: true}).click()
  await expect(page.locator('[id="exercise.Scheduler.Runs"]')).toHaveCount(0)
  await expect(page.locator('[id="exercise.Exercise.演习夜战"]')).toHaveCount(0)
  await expect(page.locator('[id="exercise.Exercise.NightBattle"]')).toHaveValue('继续夜战')
  await expect(page.locator('[id="exercise.Exercise.Repair"]')).toHaveValue('沿用原演习快修')
  await expect.poll(async () => {
    const response = await page.request.get('/api/config?task=exercise', {headers: {Authorization: 'Bearer mobile-e2e'}})
    const values = (await response.json()).values
    return [values.Scheduler.Enable, values.Exercise.演习舰队, values.Exercise.演习阵型]
  }).toEqual([true, 3, 4])
  await page.reload()
  await expect(enabled).toBeChecked()
  await expect(page.getByRole('combobox', {name: '演习舰队', exact: true})).toHaveText('第四舰队')
  await page.getByRole('button', {name: '立刻运行', exact: true}).click()
  await expect.poll(async () => {
    const response = await page.request.get('/api/config?task=exercise', {headers: {Authorization: 'Bearer mobile-e2e'}})
    return (await response.json()).values.Scheduler.NextRun
  }).not.toBe('')
  await expect(page.locator('.edit-error')).toHaveCount(0)
  await page.screenshot({path: test.info().outputPath('exercise-config.png'), animations: 'disabled', fullPage: true})
})

test('手机可阅读全局设置和故障记录', async ({page}) => {
  await page.setViewportSize({width: 320, height: 740})
  for (const path of ['/settings', '/interface', '/updater', '/errors']) {
    await page.goto(`/#${path}`)
    await expect(page.locator('.modern-topbar-title')).toHaveText({
      '/settings': '系统设置', '/interface': '界面设置', '/updater': '更新器', '/errors': '故障记录',
    }[path]!)
    await expect(page.locator('[data-slot="loading"]')).toHaveCount(0)
    expect(await page.locator('main').evaluate(node => node.scrollWidth <= node.clientWidth + 1), path).toBe(true)
  }
})
