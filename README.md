# 作品雷达 · Works Radar

把一个抖音主页变成可核对、可搜索、可导出的作品目录。一个常驻进程负责定时检查和私有面板，SQLite 保存每轮清单和变化。可以部署在一台 Linux 云服务器上，本地电脑关机后仍可工作。

**先看能收多少。** 公开分享页可能只显示最近一批作品，甚至只显示总数。遇到这种情况，作品雷达保留有效链接，标出覆盖缺口。没有到达末页的证据，就不会把这次检查标成完整历史。要核实历史覆盖，建议同时准备有权限使用的完整作品清单。

[单机部署](docs/deployment.md) · [接入清单或 HTTPS 数据源](docs/sources.md) · [查询、导出与备份](docs/operations.md) · [Skill](skills/works-radar/SKILL.md) · [安全说明](SECURITY.md)

## 一分钟离线体验

使用 Python 3.10 或更新版，在源码根目录运行。演示库只含虚构资料，默认暂停订阅，不会访问平台。

```sh
python -m works_radar --data ./trial demo
python -m works_radar --data ./trial init
python -m works_radar --data ./trial serve
```

从 `init` 打印的位置读取密钥，在同一台电脑打开 [本机面板](http://127.0.0.1:18747/)。密钥只用于登录自己的面板。试着搜索“河岸”，打开作品查看发布说明与口播正文，然后在“追更动态”里导出建库后发现的链接。按 Ctrl+C 停止本地体验。正式使用请另选数据目录。

## 从主页开始

1. [配置浏览器组件](docs/deployment.md#browser)后，在面板点“＋”，粘贴一个主页链接或含单个分享短链的名片。如果知道抖音号，填上它用于防止同名混淆。
2. 选择来源、存储方式与检查间隔。首次成功读取只建立基线。常驻进程默认每 6 小时检查一次。运行间隔服从数据来源的许可和限制。
3. 看“主页显示”“本轮唯一链接”和“累计入库”。首轮可能只看到一个窗口。点击“同步记录”可下载各页 ID、摘要、停止原因及差额。
4. 在“追更动态”查看新作、旧作补录、发布时间待核和文案变化。后续有了发布时间，会把待核作品重新归类。增量导出按作品 ID 去重。
5. 有独立目录时，点“对照清单”，选每行一个作品 ID 或标准作品链接的 TXT。浏览器就地比较两边的集合，分别导出缺项，不把参照文件发给服务器。

| 来源 | 需要什么 | 可以判定的范围 |
| --- | --- | --- |
| 公开分享页 | Node.js、Playwright Core、支持沙箱的 Chrome 或 Chromium | 页面实际展示的作品卡片。有时只返回计数 |
| 网页版作品区 | 同上，网页允许阅读且能滚动到末页 | 只纳入作者的作品区，排除页脚和推荐区 |
| 授权清单 | 由本人或授权方提供的 JSON | 对照独立 ID 表时可逐条列出差异，可定期读取更新文件 |
| 授权 HTTPS 数据源 | 自有或获准使用的分页接口 | 根据来源提供的游标和末页标记同步，可从断点继续 |

如果只需要归档和核对独立清单，Python 标准库已经足够。无需数据库服务、GPU、云端大模型或知识库账号。

## 两种保存方式

| 模式 | 保存的内容 | 授权处理媒体后 |
| --- | --- | --- |
| 只存文案 `text` | 作品链接、发布说明、可用的正文及其来源 | 没有正文时，可用临时文件提取语音，转写完成后释放临时文件 |
| 文案＋视频 `text_video` | 同上，加上通过校验的获准保存的 MP4 | 在配额内保留视频，记录字节数及 SHA-256 |

发布说明可以很长，仍单独存放。只有来源提供的正文、字幕、人工整理或成功转写才进入“口播正文”。图文有自己的 `/note/` 链接。媒体授权默认关闭，切换模式不会自动删除之前的视频。自动排队只作用于授权开启后首次入库的视频，历史作品可手动选取。详见[媒体处理](docs/operations.md#media)。

## 怎么判断覆盖情况

例如一个虚构主页显示 200 条，只展示了 15 条，页面引导去客户端查看更多。面板会显示本轮差额 185，保存可核对的 15 条。下次读到相同 ID，新增数为零。若只读到总数，记录本轮计数并保留之前的清单。即使两次总数相同，也会逐个核对 ID。

- `incomplete` 还没有可靠末页。可以有已保存的可见窗口，详见 `scope` 和 `committed`。
- `traversed` 已遍历本来源，观察到的总数无矛盾，尚无独立清单。
- `verified` 到达末页且独立 ID 集合一致。结论只覆盖该来源、时间和参照范围。
- `mismatch` 总数、参照清单或作品身份存在冲突。保留证据和上一次有效目录。

窗口没看到某条作品不会触发删除。两次完整核对都未出现的作品会被标记待确认。已知置顶不参与连续重叠判断。遇到验证、作者不符或异常缩小的窗口会暂停相应读取。

## 命令行样例

以下命令可直接在空目录的上级运行，所有输入都来自仓库的虚构样例。第一份清单含两条作品，第二份另有一条较早发布的作品，因此会产生一次旧作补录。

```sh
python -m works_radar --data ./trial-import add https://www.douyin.com/user/sample_writer --source inbox --paused
python -m works_radar --data ./trial-import import sample_writer examples/baseline.json --reference examples/reference.txt
python -m works_radar --data ./trial-import import sample_writer examples/next.json
python -m works_radar --data ./trial-import events sample_writer
python -m works_radar --data ./trial-import export sample_writer ./updates.txt --scope updates
python -m works_radar --data ./trial-import export sample_writer ./catalog.xlsx
```

还可导出 Markdown、JSONL 和 CSV。Excel 的作品 ID 按文本写入并为作品页单独生成链接。请将导出文件与数据目录放在代码仓库之外。

## 复核与贡献

```sh
python -B -m unittest discover -v
# 安装可选浏览器组件并设置 RADAR_CHROME 后运行
node tests/browser_cases.cjs
```

测试使用虚构数据，覆盖跨页去重、中断恢复、置顶、空页、相同总数的不同集合、重复提醒、配额、回环面板和后台轮询等场景。缺少 FFmpeg 时会跳过需要它的测试。提交问题时请使用最小虚构样例，不附真实作者、导出表、登录资料或数据库。

本项目独立开发，与平台没有隶属关系。使用前请核对[平台用户服务协议](https://www.douyin.com/draft/douyin_agreement/douyin_agreement_user.html?id=6773906068725565448)、来源许可及内容使用权限。官方[授权账号视频列表](https://open.douyin.com/platform/resource/docs/openapi/video-management/douyin/search-video/account-video-list)要求申请权限和用户授权。公开可浏览不代表可以自动采集、保存或传播。项目不提供代登录、绕过验证或访问非公开作品的功能。

原创代码依 [MIT](LICENSE) 开源。可选依赖、参考项目与模型另见[第三方说明](THIRD_PARTY_NOTICES.md)。
