// Real Chromium, synthetic local documents only. No platform connection.
const assert = require('node:assert/strict')
const pw = require('playwright-core')
const { inspect, isWall, validId } = require('../works_radar/browser.cjs')
async function test() {
  const options = { headless: true, chromiumSandbox: true }
  if (process.env.RADAR_CHROME) options.executablePath = process.env.RADAR_CHROME
  const b = await pw.chromium.launch(options)
  try {
    const context = await b.newContext({ offline: true })
    const page = await context.newPage()
    const key = 'fictional_example',
      base = 'https://www.douyin.com'
    const surface = (mobile = false) => ({
      url: () => (mobile ? 'https://www.iesdouyin.com/share/user/' + key : base + '/user/' + key),
      evaluate: (fn, data) => page.evaluate(fn, data),
    })
    const doc = '<title>样例的主页 - 抖音</title><p>抖音号 sample_handle</p>'
    const listing =
      '<div>作品</div><div>1</div><main><div data-e2e="user-post-list"><a href="' +
      base +
      '/note/1000000000000000001"><span>没有更多了</span><div>置顶</div></a></div>'
    const footer = '</main><footer><a href="' + base + '/video/1000000000000000002">推荐</a></footer>'
    await page.setContent(doc + listing + footer)
    const first = await inspect(surface(), false, key)
    assert.deepEqual(
      [first.cards, first.displayed, first.end, first.links[0].kind, first.links[0].pinned],
      [1, 1, false, 'note', true],
    )
    await page.setContent(doc + listing + '<p>没有更多了</p>' + footer)
    assert.equal((await inspect(surface(), false, key)).end, true)
    await page.setContent(
      doc +
        '<p>作品</p><p>700+</p><div class="post-list-container"><div class="user-post-cover"></div></div><p>打开抖音看更多内容</p>',
    )
    const mobile = await inspect(surface(true), true, key)
    assert.deepEqual([mobile.cards, mobile.limited, mobile.displayed], [1, true, null])
    const script =
      '<script type="text/plain">window._ROUTER_DATA = {"user":{"sec_uid":"' +
      key +
      '","aweme_count":721}}</script>'
    await page.setContent(doc + script)
    assert.equal((await inspect(surface(true), true, key)).displayed, 721)
    await page.setContent(doc + '<p>请先登录</p>')
    await assert.rejects(inspect(surface(), false, key), (e) => e.safeCode === 'verification_required')
    await assert.rejects(inspect(surface(), false, 'other_author'), (e) => e.safeCode === 'wrong_author')
    assert.equal(isWall('安全验证'), true)
    assert.equal(validId(1000000000000000001), false)
    console.log('Offline browser fixtures OK')
  } finally {
    await b.close()
  }
}
test().catch((e) => {
  console.error(e.safeCode || e.message)
  process.exitCode = 1
})
