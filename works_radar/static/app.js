'use strict'
const $ = (id) => document.getElementById(id)
const el = (tag, txt = '', cls = '') => {
  const n = document.createElement(tag)
  n.textContent = txt
  if (cls) n.className = cls
  return n
}
const text = (id, value) => {
  $(id).textContent = value
}
const show = (id, active) => {
  $(id).hidden = !active
}
const link = (label, url, external = false) => {
  const n = el('a', label)
  n.href = url
  if (external) {
    n.target = '_blank'
    n.rel = 'noopener noreferrer'
  }
  return n
}
const reasons = {
  count_only: '本轮只读到主页计数，没有作品列表，保留此前已核对的链接',
  listing_unavailable: '连续三轮只读到计数，已暂停并保留上次有效目录',
  end: '来源明确返回末页',
  visible_window: '只显示分享页可见的一批作品，未到历史末页',
  mismatch: '本轮数据有差异，等待复核',
  wrong_author: '作者信息不一致，已暂停',
  unconfirmed_author: '作者身份未能核准',
  verification_required: '来源要求验证或提示风险，已停止读取',
  unmatched_grid: '作品卡片与页面数据未对齐',
  conflicting_item: '同一作品的类型或发布时间不一致，保留之前的归档',
  window_narrowed: '本轮可见作品突然减少，已暂停并保留上次清单',
  page_error: '主页返回异常',
  network_error: '网络中断，保留上轮结果',
  detail_unavailable: '详情页不可用',
  inbox_missing: '等待导入清单',
  manual: '手动暂停',
  empty_grid: '作品区未能加载',
  browser_start: '浏览器启动失败',
  browser_missing: '未安装页面读取组件',
  unsupported_feed: '管理员未配置授权来源',
  low_disk: '磁盘余量不足',
  quota: '视频已达到配额',
  asr_missing: '未配置语音转写',
  asr_failed: '转写待检查',
  file_too_large: '视频超出大小限制',
  cursor_cycle: '翻页游标重复',
  count_changed: '核对期间主页总数变化',
  feed_denied: '授权来源拒绝读取',
  page_limit: '已达到单轮页数限制',
  no_progress: '未检测到下一页',
  no_cursor: '未获得下一页标记',
  duplicate_page: '重复页，暂未到末页',
  invalid_page: '来源格式或作品标识有误',
  interrupted: '上次处理中断',
  running: '正在检查',
  browser_timeout: '页面读取超时',
  page_unavailable: '无法读取主页',
}
const reason = (r) => reasons[r] || r || '等待首次检查'
const source = { mobile: '公开分享页', desktop: '网页作品区', feed: '授权数据源', inbox: '授权清单' }
const category = {
  baseline: '首次建库',
  new: '新作',
  backfill: '旧作补录',
  unknown: '时间待核',
  changed: '文案变更',
}
const proof = {
  profile_grid: '主页作品区',
  card_author: '卡片作者 ID 一致',
  detail_id: '单条作品作者 ID 一致',
  detail_handle: '单条作品抖音号一致',
  authorized_feed: '授权来源',
  import: '手动导入',
}
const transcript = { subtitle: '原字幕', asr: '语音转写', manual: '人工整理', transcript: '来源正文' }
const stamp = (s) =>
  s
    ? new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
      }).format(new Date(s * 1000))
    : '待核'
const bytes = (v) =>
  v >= 1073741824 ? (v / 1073741824).toFixed(1) + ' GB' : (v / 1048576).toFixed(v ? 1 : 0) + ' MB'
const fmt = (x) => (x == null ? '—' : Number(x).toLocaleString('en-US'))
const mode = (p) => (p.mode === 'text' ? '只存文案' : '文案＋视频')
const pill = (s, kind = '') => el('span', s, 'pill ' + kind)
const query = (values) => new URLSearchParams(values).toString()
let state,
  current,
  view = 'items',
  offset = 0,
  search = '',
  timer,
  writing = false,
  newAuthor = false,
  sequence = 0
function toast(msg) {
  clearTimeout(timer)
  const node = $('toast')
  ;(document.querySelector('dialog[open]') || document.body).append(node)
  node.textContent = msg
  node.hidden = false
  timer = setTimeout(() => {
    node.hidden = true
  }, 4700)
}
async function api(path, body) {
  const opt = body
    ? {
        method: 'POST',
        body: JSON.stringify(body),
        headers: { 'Content-Type': 'application/json', 'X-Works-Radar': '1' },
      }
    : {}
  const r = await fetch('/api/' + path, { ...opt, cache: 'no-store' })
  const res = await r.json()
  if (r.status === 401 && path !== 'login') {
    document.querySelectorAll('dialog[open]').forEach((x) => x.close())
    show('gate', true)
    show('shell', false)
    state = null
    current = null
    return null
  }
  if (!r.ok) throw new Error(res.error || '操作未完成')
  return res
}
const safe =
  (fn) =>
  async (...args) => {
    try {
      await fn(...args)
    } catch (e) {
      toast(e.message || '连接中断')
    }
  }
function choose(key) {
  offset = 0
  search = ''
  $('filter').value = ''
  view = 'items'
  refresh(key)
}
const refresh = safe(async (key = current?.key || '') => {
  const id = ++sequence
  const d = await api('state?' + query({ author: key, q: search, offset }))
  if (!d || sequence !== id) return
  state = d
  current = d.profiles.find((p) => p.key === d.key)
  show('shell', true)
  show('gate', false)
  text('total', d.profiles.length)
  text(
    'service',
    d.issue ? '任务待检查' : d.worker === 'media' ? '正在转写' : d.worker ? '正在检查' : '服务在线',
  )
  $('service').classList.toggle('bad', !!d.issue)
  $('channels').replaceChildren()
  d.profiles.forEach((p) => {
    const button = el('button', '', 'channel' + (current === p ? ' active' : ''))
    const name = p.nickname || p.handle || p.key
    const label = el('div', name)
    label.append(el('small', p.paused ? '已暂停' : fmt(p.saved) + ' 条 · ' + mode(p)))
    button.append(el('span', Array.from(name)[0], 'badge'), label)
    button.title = name
    button.onclick = () => choose(p.key)
    $('channels').append(button)
  })
  const meter = $('meter')
  meter.max = Math.max(d.quota, 1)
  meter.value = d.used
  text('usage', bytes(d.used) + ' / ' + bytes(d.quota))
  text('free', '磁盘可用 ' + bytes(d.free))
  show('empty', !current)
  show('workspace', !!current)
  if (!current) return
  const p = current,
    r = p.summary,
    first = !r.run
  text('person', p.nickname || p.handle || '待核对作者')
  $('profile').href = p.url
  text(
    'sub',
    [
      p.handle ? '@' + p.handle : '身份待核',
      source[p.source],
      mode(p),
      p.consent ? '已授权媒体' : '只读取公开文字或已提供资料',
    ].join('　·　'),
  )
  text('check', p.paused ? '检查已暂停' : d.worker === 'sync' ? '检查中…' : '检查更新')
  $('check').disabled = !!(p.paused || d.worker || writing)
  const figures = $('figures')
  figures.replaceChildren()
  for (const [label, n, meta, cls] of [
    ['累计入库', p.saved, fmt(p.videos) + ' 条保留视频', ''],
    ['主页显示', r.displayed, '本轮精确作品数', ''],
    [
      '本轮唯一链接',
      r.scope === 'count' ? null : r.unique,
      r.videos_seen != null && r.scope !== 'count'
        ? '视频 ' + r.videos_seen + ' · 图文 ' + r.notes_seen
        : (r.end ? '已读到末页' : '末页未确认') + ' · 去重 ' + (r.duplicates || 0),
      '',
    ],
    ['本轮差额', r.gap, '主页数减本轮链接数', r.gap ? 'attention' : ''],
  ]) {
    const c = el('div', '', 'stat ' + cls)
    c.append(el('div', label), el('strong', fmt(n)), el('small', meta))
    figures.append(c)
  }
  let desc = first ? '订阅已保存，首次建库不会产生新作提醒。' : reason(r.reason) + '。'
  if (r.status === 'verified') desc = '已与独立清单逐条核对，作品 ID 一致。'
  if (r.status === 'traversed') desc = '已遍历来源的可见作品，尚未与独立清单逐条核对。'
  if (r.scope === 'window' && r.committed) {
    if (r.first) desc += '本轮作为后续检查的起点。'
    else if (r.uninterrupted == null) desc += '与上次重叠 ' + r.overlap + ' 条。'
    else {
      desc += '与上次重叠 ' + r.overlap + ' 条，排除已知置顶后连续重叠 ' + r.uninterrupted + ' 条。'
      if (!r.continuous) desc += '无法确认期间是否漏项。'
      if (r.unseen_growth) desc += '本轮可见链接尚不能解释 ' + r.unseen_growth + ' 条计数增长。'
    }
  }
  if (r.count_delta)
    desc += ' 主页计数变化 ' + (r.count_delta > 0 ? '+' : '') + r.count_delta + '，不直接等同于新增作品。'
  if (p.paused && p.paused !== r.reason) desc += ' ' + reason(p.paused) + '。'
  if (p.media_paused) desc += ' 媒体任务暂停，' + reason(p.media_paused) + '。'
  if (p.missing) desc += ' ' + p.missing + ' 条连续两轮未见，保留旧档。'
  text('stopReason', desc)
  $('stopReason').parentElement.classList.toggle(
    'ready',
    r.end && r.committed && !p.paused && !p.media_paused,
  )
  text(
    'timing',
    (first ? '待检查' : '上次检查 ' + stamp(r.stamp)) +
      '　·　' +
      (p.paused ? '暂停中' : '下次 ' + stamp(p.next_due)) +
      '（北京时间）　·　' +
      fmt(p.transcripts) +
      ' 条已有正文　·　' +
      fmt(p.queued) +
      ' 条待处理',
  )
  draw()
})

function draw() {
  const p = current,
    t = el('table'),
    head = el('thead'),
    body = el('tbody'),
    hr = el('tr')
  const tabs = {
    items: ['作品与发布说明', '首次发现', '口播正文', '视频', '原作'],
    events: ['作品', '变动', '发现时间', '原作'],
    logs: ['时间与来源', '主页数', '本轮链接', '本轮变化', '结束原因', '凭据'],
  }
  document.querySelectorAll('[data-view]').forEach((x) => {
    x.classList.toggle('active', x.dataset.view === view)
    x.setAttribute('aria-pressed', String(x.dataset.view === view))
  })
  show('filter', view === 'items')
  show('paging', view === 'items')
  tabs[view].forEach((s) => hr.append(el('th', s)))
  head.append(hr)
  t.append(head, body)
  const add = (values) => {
    const tr = el('tr')
    values.forEach((v, i) => {
      const td = el('td')
      if (!i && view !== 'logs') td.className = 'wide'
      if (v instanceof Node) td.append(v)
      else td.textContent = String(v)
      tr.append(td)
    })
    body.append(tr)
  }
  const title = (x) => {
    const box = el('div')
    const title = el('button', x.title || '这条作品暂无发布说明', 'title')
    title.onclick = safe(() => detail(x.id))
    title.title = '查看作品详情'
    box.append(
      title,
      el(
        'div',
        [
          x.pinned ? '置顶' : null,
          x.kind === 'note' ? '图文' : '视频',
          x.id,
          x.missing_streak >= 2 ? '连续未见' : null,
        ]
          .filter(Boolean)
          .join(' · '),
        'muted',
      ),
    )
    return box
  }
  if (view === 'items') {
    state.items.forEach((x) =>
      add([
        title(x),
        stamp(x.first_seen),
        x.has_transcript ? pill(transcript[x.transcript_source] || '已保存') : pill('暂无正文', 'gray'),
        x.has_media
          ? link('下载', '/api/video?' + query({ author: p.key, id: x.id }))
          : el('span', x.kind === 'note' ? '图文' : '未保存', 'muted'),
        link('打开 ↗', x.url, true),
      ]),
    )
    text(
      'pageLabel',
      state.items.length
        ? '第 ' +
            (offset + 1) +
            '–' +
            (offset + state.items.length) +
            ' 条' +
            (search ? ' · 已筛选' : ' / ' + fmt(p.saved))
        : '没有匹配作品',
    )
    $('prev').disabled = offset === 0
    $('next').disabled = !state.more
  } else if (view === 'events') {
    state.events.forEach((x) =>
      add([
        title(x),
        pill(category[x.event], x.event === 'unknown' ? 'warn' : ''),
        stamp(x.stamp),
        link('打开 ↗', 'https://www.douyin.com/' + x.kind + '/' + x.id, true),
      ]),
    )
  } else {
    state.reports.forEach((r) => {
      const first = el('div', stamp(r.stamp))
      first.append(el('div', source[r.source] + ' · ' + (r.pages || 0) + ' 页', 'muted'))
      const delta = el('div', '新作 ' + (r.new || 0) + ' · 补录 ' + (r.backfill || 0))
      delta.append(el('div', '待核 ' + (r.unknown || 0) + ' · 更新 ' + (r.changed || 0), 'muted'))
      const why = el('div', reason(r.reason || r.status))
      why.append(
        el('div', r.committed ? (r.end ? '已读到末页' : '已保存可见批次') : '未并入作品库', 'muted'),
      )
      add([
        first,
        fmt(r.displayed),
        fmt(r.scope === 'count' ? null : r.unique),
        delta,
        why,
        link('证据 ↓', '/api/evidence?' + query({ author: p.key, run: r.run })),
      ])
    })
  }
  const empty = {
    items: search ? '没有匹配的作品' : '还没有入库作品，请查看同步记录。',
    events: '还没有追更变化。首次建库会静默保存已有作品。',
    logs: '首次检查尚未开始。',
  }
  $('content').replaceChildren(body.childElementCount ? t : el('p', empty[view], 'blank'))
}

async function detail(id) {
  const author = current.key
  const x = await api('item?' + query({ author, id }))
  if (!x || author !== current.key) return
  const box = $('description')
  box.replaceChildren()
  box.append(
    el('small', x.id + '　·　' + proof[x.proof]),
    el('p', '发布于 ' + stamp(x.published) + '　·　首次发现 ' + stamp(x.first_seen), 'fine'),
    el('h3', '发布说明'),
    el('p', x.title || '暂无发布说明'),
    el('h3', '口播正文' + (x.transcript ? ' · ' + transcript[x.transcript_source] : '')),
    el('p', x.transcript || '该作品尚无可核对的字幕或转写文本。', x.transcript ? '' : 'hint'),
  )
  if (x.segments.length) {
    const d = el('details')
    d.append(el('summary', '按时间查看转写'))
    for (const seg of x.segments) d.append(el('p', seg.start + ' s　' + seg.text))
    box.append(d)
  }
  const end = el('div', '', 'end')
  if (x.has_media) end.append(link('下载视频', '/api/video?' + query({ author, id })))
  if (
    x.kind === 'video' &&
    current.consent &&
    !current.media_paused &&
    !current.paused &&
    (!x.transcript || (current.mode === 'text_video' && !x.has_media))
  ) {
    const button = el('button', '加入处理队列')
    button.onclick = safe(async () => {
      await api('queue', { author, id })
      $('detail').close()
      toast('已加入队列')
      await refresh()
    })
    end.append(button)
  }
  end.append(link('打开原作 ↗', x.url, true))
  box.append(end)
  $('detail').showModal()
}
function updateHint() {
  const f = $('editor').elements
  const v = f.mode.value === 'text_video'
  let hint = '发布说明与口播正文分栏。'
  if (!f.consent.checked) hint += '未授权时只归档可见文字和已有正文，不读取媒体。'
  else
    hint += v
      ? '授权后，新入库作品会排队转写并保留合规原视频，达到配额时暂停。'
      : '授权后，无正文的视频可临时处理音轨，转写后释放临时文件。'
  if (!state.model) hint += ' 当前服务器未配置语音模型，请提供字幕或正文。'
  if (f.source.value === 'feed' && !state.feed) hint += ' 请先由管理员配置授权数据源。'
  if (f.source.value === 'inbox') hint += ' 读取数据目录 inbox 下以主页标识命名的 JSON 清单。'
  text('rules', hint + ' 已有文件不会自动删除。')
  show('weeklyRow', f.source.value === 'mobile')
}
function edit(add) {
  newAuthor = add
  const f = $('editor').elements,
    p = add ? {} : current
  $('editor').reset()
  text('editTitle', add ? '添加博主' : '订阅设置')
  show('urlLabel', add)
  show('handleLabel', add)
  f.url.required = add
  show('pauseRow', !add)
  show('mediaRow', !add)
  f.mode.value = p.mode || 'text'
  f.minutes.value = (p.interval_s || 21600) / 60
  f.source.value = p.source || 'mobile'
  f.consent.checked = !!p.consent
  f.pause.checked = !!p.paused
  f.media_pause.checked = !!p.media_paused
  f.weekly.checked = !!p.weekly
  const stop = [p.paused, p.media_paused].filter(Boolean)
  show('recovery', !!stop.length)
  if (stop.length) text('recovery', stop.map(reason).join('，') + '。请在核实原因并解决后再取消暂停。')
  updateHint()
  $('edit').showModal()
}
function compareSheet() {
  const p = current
  const dlg = $('compareSheet'),
    select = $('listFile'),
    result = $('compareResult')
  text('compareOwner', (p.nickname || p.key) + ' · 将与该作者的累计入库 ID 对照。清单需由你独立核实来源。')
  select.value = ''
  result.replaceChildren()
  const urls = []
  const release = () => {
    while (urls.length) URL.revokeObjectURL(urls.pop())
  }
  dlg.onclose = () => {
    release()
    select.value = ''
    result.replaceChildren()
  }
  const download = (name, values) => {
    if (!values.length) return
    const url = URL.createObjectURL(
      new Blob([values.join('\n') + '\n'], { type: 'text/plain;charset=utf-8' }),
    )
    urls.push(url)
    const a = link(name + ' ↓', url)
    a.download = name + '.txt'
    const row = el('p')
    row.append(a)
    result.append(row)
  }
  select.onchange = safe(async () => {
    release()
    result.replaceChildren()
    const file = select.files[0]
    if (!file) return
    if (file.size > 16 * 1024 * 1024) throw new Error('文件超过 16 MB')
    const rows = (await file.text()).split(/\r?\n/)
    if (rows.length > 150001) throw new Error('清单超过 150,000 行')
    const ref = new Set()
    let lines = 0
    for (const [i, line] of rows.entries()) {
      const s = line.trim()
      if (!s) continue
      const match = s.match(/^(?:https:\/\/www\.douyin\.com\/(?:video|note)\/)?([0-9]{16,22})$/)
      if (!match) throw new Error('第 ' + (i + 1) + ' 行需要作品 ID 或无参数的标准作品链接')
      if (++lines > 150000) throw new Error('清单超过 150,000 行')
      ref.add(match[1])
    }
    if (!ref.size) throw new Error('清单为空')
    const response = await fetch('/api/export?' + query({ author: p.key, format: 'txt' }), {
      cache: 'no-store',
    })
    if (!response.ok) throw new Error('读取归档失败，请重新登录后再试')
    const saved = new Set(
      (await response.text())
        .split('\n')
        .filter(Boolean)
        .map((l) => l.split('/').pop()),
    )
    if (!dlg.open || select.files[0] !== file) return
    const missing = [...ref].filter((id) => !saved.has(id)),
      extra = [...saved].filter((id) => !ref.has(id))
    result.append(
      el('h3', '共同收录 ' + (ref.size - missing.length) + ' 条'),
      el(
        'p',
        '参照 ' + ref.size + ' 条（重复 ' + (lines - ref.size) + ' 条） · 归档 ' + saved.size + ' 条',
        'fine',
      ),
      el('p', '仅参照有 ' + missing.length + ' 条 · 仅归档有 ' + extra.length + ' 条'),
      el(
        'p',
        missing.length || extra.length
          ? '两份目录存在差异。请分别核对作者、日期和来源。'
          : '两份 ID 集合一致。能否覆盖全部作品取决于参照范围。',
        'fine',
      ),
    )
    download('仅参照有的ID', missing)
    download('仅归档有的ID', extra)
  })
  dlg.showModal()
}
function exportView() {
  $('exportScope').value = view === 'events' ? 'updates' : 'all'
  renderFormats()
  $('exports').showModal()
}
function renderFormats() {
  const scope = $('exportScope').value
  const term = view === 'items' ? search : ''
  const names = {
    xlsx: 'Excel 作品表',
    txt: '纯链接清单',
    md: '发布说明和正文',
    jsonl: '完整作品数据',
    csv: '通用表格',
  }
  const box = $('formats')
  box.replaceChildren()
  text(
    'exportHint',
    (term ? '同时应用作品库搜索条件。' : '按作品 ID 去重。') + '媒体文件需在详情中单独下载。',
  )
  for (const [fmt, title] of Object.entries(names)) {
    const a = link(title, '/api/export?' + query({ author: current.key, format: fmt, scope, q: term }))
    a.append(el('small', fmt.toUpperCase() + ' ↓'))
    box.append(a)
  }
}
$('exportScope').onchange = renderFormats
$('compare').onclick = compareSheet
$('editor').onchange = updateHint
$('editor').onsubmit = safe(async (event) => {
  event.preventDefault()
  if (writing) return
  const f = $('editor').elements,
    add = newAuthor
  const body = {
    mode: f.mode.value,
    minutes: Number(f.minutes.value),
    source: f.source.value,
    consent: f.consent.checked,
    weekly: f.source.value === 'mobile' && f.weekly.checked,
  }
  if (body.mode === 'text_video' && !body.consent) {
    toast('保存视频需要确认你有媒体处理权限。')
    return
  }
  if (body.source === 'feed' && !state.feed) {
    toast('请先由管理员配置 HTTPS 数据源。')
    return
  }
  if (add) {
    body.url = f.url.value.trim()
    body.handle = f.handle.value.trim()
  } else {
    body.author = current.key
    body.pause = f.pause.checked
    body.media_pause = f.media_pause.checked
  }
  writing = true
  try {
    const data = await api(add ? 'add' : 'configure', body)
    if (!data) return
    $('edit').close()
    choose(data.key)
    toast(data.existed ? '已订阅此博主，原设置保持不变' : add ? '已添加，正在排队检查' : '订阅设置已保存')
  } finally {
    writing = false
  }
})
$('login').onsubmit = safe(async (event) => {
  event.preventDefault()
  const key = $('pass').value.trim()
  $('pass').value = ''
  if (await api('login', { key })) await refresh('')
})
$('logout').onclick = safe(async () => {
  await api('logout', {})
  location.reload()
})
$('new').onclick = $('first').onclick = () => edit(true)
$('settings').onclick = () => edit(false)
$('proof').onclick = () => {
  view = 'logs'
  draw()
}
$('export').onclick = exportView
$('check').onclick = safe(async () => {
  $('check').disabled = true
  try {
    if (await api('check', { author: current.key })) {
      toast('已提交检查')
      setTimeout(() => refresh(), 1200)
    }
  } finally {
    $('check').disabled = false
  }
})
let filterTimer
$('filter').oninput = () => {
  clearTimeout(filterTimer)
  filterTimer = setTimeout(() => {
    offset = 0
    search = $('filter').value.trim()
    refresh()
  }, 300)
}
$('next').onclick = () => {
  offset += 25
  refresh()
}
$('prev').onclick = () => {
  offset = Math.max(0, offset - 25)
  refresh()
}
document.querySelectorAll('[data-view]').forEach(
  (x) =>
    (x.onclick = () => {
      view = x.dataset.view
      draw()
    }),
)
document.querySelectorAll('[data-close]').forEach((x) => (x.onclick = () => x.closest('dialog').close()))
document.querySelectorAll('dialog').forEach(
  (x) =>
    (x.onclose = () => {
      if (x.contains($('toast'))) {
        show('toast', false)
        document.body.append($('toast'))
      }
    }),
)
refresh('')
setInterval(() => {
  if (
    state &&
    current &&
    !document.hidden &&
    !document.querySelector('dialog[open]') &&
    !writing &&
    (state.worker || (!current.paused && current.next_due <= Date.now() / 1000) || current.queued)
  )
    refresh()
}, 8000)
