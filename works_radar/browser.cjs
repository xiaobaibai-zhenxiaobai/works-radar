'use strict'
// Visit a public page in a disposable browser. No profile import, API replay or login.
const key = process.argv[2],
  mode = process.argv[3] || 'mobile'
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const diagnostics = { cards: 0, rows: 0, batches: 0, displayed: null }
const fail = (code) => {
  throw Object.assign(new Error(), { safeCode: code })
}
const validId = (s) => typeof s === 'string' && /^\d{16,22}$/.test(s)
const emit = (value) => process.stdout.write(JSON.stringify(value) + '\n')
const isWall = (s) =>
  /验证码|安全验证|验证后继续|登录后(?:才|可|看|浏览|查看)|请先登录|点击登录后|登录查看更多|访问[过于]*频繁|操作[过于]*频繁|风险提示|访问受限|请完成[下列]*验证|向右拖动滑块|拖动滑块完成|网络环境存在风险/.test(
    s,
  )
const idFor = (row) => (typeof row.aweme_id === 'string' ? row.aweme_id : '')
const clean = (row, proof) => ({
  id: idFor(row),
  kind: row.images?.length || [68, 150].includes(row.aweme_type) ? 'note' : 'video',
  title: typeof row.desc === 'string' ? row.desc.slice(0, 30000) : '',
  published: Number.isInteger(row.create_time) && row.create_time > 0 ? row.create_time : null,
  pinned: row.is_top === true || row.is_top === 1,
  proof,
  author: key,
})

async function inspect(page, mobile, profileKey = key) {
  const key = profileKey
  const url = new URL(page.url())
  if (
    mobile
      ? url.hostname !== 'www.iesdouyin.com' || url.pathname.replace(/\/$/, '') !== '/share/user/' + key
      : url.hostname !== 'www.douyin.com' || url.pathname.replace(/\/$/, '') !== '/user/' + key
  )
    fail('wrong_author')
  const data = await page.evaluate(
    ({ mobile, key }) => {
      const text = document.body.innerText,
        title = document.title
      const nickname = title.match(/^(.+?)的(?:主页|抖音)(?:\s*-\s*抖音)?$/)?.[1] || ''
      const handle = text.match(/抖音号[\s：:]+([a-zA-Z0-9._-]{1,64})/)?.[1] || ''
      const visible = text.match(/(?:^|\n)作品\s*(\d+)(?=\s|$)/)?.[1]
      let advertised = visible === undefined ? null : Number(visible)
      const state = [...document.scripts].find((s) =>
        /^\s*window\._ROUTER_DATA\s*=/.test(s.textContent),
      )?.textContent
      if (mobile && state) {
        const authors = [...state.matchAll(/"sec_uid"\s*:\s*"([^"]+)"/g)].map((m) => m[1])
        const count = state.match(/"aweme_count"\s*:\s*(\d+)/)?.[1]
        if (authors.includes(key) && count && Number.isSafeInteger(Number(count)))
          advertised = Number(count)
      }
      // Only the author's own Works grid qualifies. Footer, search and recommendation links are excluded.
      const grid = document.querySelector(mobile ? '.post-list-container' : '[data-e2e="user-post-list"]')
      const links = grid
        ? Array.from(grid.querySelectorAll('a[href]')).flatMap((a) => {
            const m = a.href.match(/^https:\/\/www\.douyin\.com\/(video|note)\/(\d{16,22})(?:[/?#]|$)/)
            if (!m) return []
            return [
              {
                kind: m[1],
                id: m[2],
                pinned: /置顶/.test(a.innerText),
                title: (a.querySelector('img')?.alt || '').slice(0, 2000),
              },
            ]
          })
        : []
      const cards = mobile ? grid?.querySelectorAll('.user-post-cover')?.length || 0 : links.length
      const gate = Array.from(document.querySelectorAll('iframe')).some(
        (el) =>
          /captcha|verifycenter/.test(el.src) &&
          el.getBoundingClientRect().width > 0 &&
          el.getBoundingClientRect().height > 0,
      )
      return {
        title,
        nickname,
        handle,
        displayed: advertised,
        links,
        cards,
        gate,
        notice: text.slice(0, 2400) + ' ' + text.slice(-700) + ' ' + title,
        limited: /打开抖音看更多内容|打开抖音查看更多|打开APP看更多/i.test(text),
        end: [...(grid?.parentElement?.querySelectorAll('div,span,p') || [])].some(
          (node) =>
            !node.children.length &&
            node.getClientRects().length > 0 &&
            !node.closest('a,.user-post-cover,[data-e2e="user-post-item"],[role="button"]') &&
            /^(暂时没有更多了|没有更多作品了|已经到底了|到底啦|没有更多了)[~～。！!]*$/.test(
              node.innerText.trim(),
            ),
        ),
      }
    },
    { mobile, key },
  )
  if (data.gate || isWall(data.notice)) fail('verification_required')
  if (/服务异常|加载失败|网络异常|重新刷新拉取数据/.test(data.notice)) fail('page_error')
  if (!data.handle || !data.nickname) fail('unconfirmed_author')
  return data
}

async function run() {
  if (!/^[a-z0-9_-]{6,128}$/i.test(key) || !['mobile', 'desktop'].includes(mode)) fail('bad_input')
  const mobile = mode === 'mobile'
  let pw
  try {
    pw = require('playwright-core')
  } catch {
    fail('browser_missing')
  }
  const options = { headless: true, chromiumSandbox: true }
  if (process.env.RADAR_CHROME) options.executablePath = process.env.RADAR_CHROME
  let browser
  try {
    browser = await pw.chromium.launch(options)
  } catch {
    fail('browser_start')
  }
  try {
    const page = await browser.newPage({
      ...(mobile ? pw.devices['Pixel 7'] : { viewport: { width: 1280, height: 850 } }),
      locale: 'zh-CN',
      acceptDownloads: false,
      permissions: [],
      serviceWorkers: 'block',
    })
    page.on('popup', (p) => p.close().catch(() => {}))
    let pending = [],
      batches = [],
      rejected = false
    // Only match profile cards already presented by this page. Never request hidden pages or log headers.
    if (mobile)
      page.on('response', (r) => {
        const domain = new URL(r.url()).hostname
        if (
          !['www.iesdouyin.com', 'www.douyin.com'].includes(domain) ||
          !['fetch', 'xhr'].includes(r.request().resourceType()) ||
          !r.headers()['content-type']?.includes('json')
        )
          return
        pending.push(
          (async () => {
            if ([401, 403, 429].includes(r.status())) {
              rejected = true
              return
            }
            const d = await r.json()
            if (!Array.isArray(d?.aweme_list)) return
            if (d.status_code != null && d.status_code !== 0) {
              rejected = true
              return
            }
            if (!d.aweme_list.length) return
            const rows = d.aweme_list
            if (rows.length > 100 || rows.some((x) => !x || !validId(idFor(x)))) return
            if (rows.some((x) => (x.author?.sec_uid && x.author.sec_uid !== key) || x.risk_infos?.warn)) {
              rejected = true
              return
            }
            const batch = rows.map((x) =>
              clean(x, x.author?.sec_uid === key ? 'card_author' : 'profile_grid'),
            )
            // A framework may render the same list twice on hydration.
            if (!batches.some((b) => b.length === batch.length && b.every((x, j) => x.id === batch[j].id)))
              batches.push(batch)
          })().catch(() => {}),
        )
      })
    const res = await page.goto(
      (mobile ? 'https://www.iesdouyin.com/share/user/' : 'https://www.douyin.com/user/') + key,
      { waitUntil: 'domcontentloaded', timeout: 30000 },
    )
    if (!res || res.status() !== 200)
      fail([401, 403, 429].includes(res?.status()) ? 'verification_required' : 'page_error')
    // Wait on the current document. A slow page must never trigger a second navigation.
    const readyUntil = Date.now() + 22000
    let stableSince = 0,
      stableCount = 0
    while (Date.now() < readyUntil) {
      await sleep(550)
      const v = await page.evaluate((m) => {
        const text = document.body.innerText
        return {
          notice: document.title + ' ' + text.slice(0, 2300) + ' ' + text.slice(-520),
          author: /抖音号[\s：:]+[a-zA-Z0-9._-]/.test(text),
          count: document.querySelectorAll(
            m ? '.post-list-container .user-post-cover' : '[data-e2e="user-post-list"] a[href]',
          ).length,
        }
      }, mobile)
      if (isWall(v.notice) || rejected) fail('verification_required')
      if (/服务异常|加载失败|网络异常|重新刷新拉取数据/.test(v.notice)) fail('page_error')
      const ready = v.author && v.count > 0 && (!mobile || v.count === batches.flat().length)
      if (!ready || v.count !== stableCount) {
        stableSince = Date.now()
        stableCount = v.count
        continue
      }
      if (Date.now() - stableSince >= 1000) break
    }
    let rows = new Map(),
      idle = 0,
      first,
      cap = Math.max(1, Math.min(120, parseInt(process.env.RADAR_SCROLLS || '60') || 60))
    for (let step = 0; step < cap; step++) {
      const d = await inspect(page, mobile)
      if (!first) first = d
      if (first.handle !== d.handle) fail('wrong_author')
      await Promise.all(pending)
      if (rejected) fail('verification_required')
      const before = rows.size
      if (mobile) {
        const cards = batches.flat()
        Object.assign(diagnostics, {
          cards: d.cards,
          rows: cards.length,
          batches: batches.length,
          displayed: d.displayed,
        })
        if (d.cards === 0 && cards.length === 0 && d.displayed !== null) {
          // An authenticated identity is not needed here: an exact author and a public total have been observed.
          // This says nothing about the IDs. Leave the catalogue and the last usable cursor untouched.
          emit({
            author: key,
            handle: d.handle,
            nickname: d.nickname,
            displayed: d.displayed,
            items: [],
            scope: 'count',
            end: false,
            next: null,
            reason: 'count_only',
            observed: Math.floor(Date.now() / 1000),
          })
          return
        }
        if (!d.cards || d.cards !== cards.length) fail('unmatched_grid')
        for (const item of cards) rows.set(item.id, item)
      } else {
        for (const item of d.links)
          rows.set(item.id, { ...item, author: key, proof: 'profile_grid', published: null })
      }
      if (rows.size === 0) fail('empty_grid')
      idle = before === rows.size ? idle + 1 : 0
      const end = d.end && !d.limited
      if (d.limited || end || idle >= 2 || step + 1 >= cap) {
        const reason = end ? 'end' : d.limited ? 'visible_window' : idle >= 2 ? 'no_progress' : 'page_limit'
        emit({
          author: key,
          handle: d.handle,
          nickname: d.nickname,
          displayed: d.displayed,
          items: [...rows.values()],
          end,
          reason,
          scope: d.limited ? 'window' : 'history',
          next: null,
          observed: Math.floor(Date.now() / 1000),
        })
        return
      }
      const last = page
        .locator(mobile ? '.post-list-container .user-post-cover' : '[data-e2e="user-post-list"] a[href]')
        .last()
      await last.scrollIntoViewIfNeeded({ timeout: 3500 })
      await sleep(2400)
    }
  } finally {
    await browser.close()
  }
}
module.exports = { inspect, isWall, validId }
if (require.main === module)
  run().catch((e) => {
    emit({ error: e.safeCode || 'page_unavailable', diagnostics })
    process.exitCode = 1
  })
