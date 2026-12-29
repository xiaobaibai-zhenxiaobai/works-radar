# 接入获准使用的作品清单

## 选对身份

订阅依据主页路径中的作者标识，简称 `author`，例如虚构的 `sample_writer`。抖音号 `handle` 用作交叉核对，昵称只负责展示。只接收 HTTPS 主页或一次跳转到主页的分享短链。创建后保留去掉查询参数的原始链接和规范主页。作品链接由类型与字符串 ID 生成，不保存临时播放地址。

## 文件清单

参照 [baseline.json](../examples/baseline.json) 和 [next.json](../examples/next.json)。下例中的信息全部虚构。

```json
{
  "author": "sample_writer",
  "handle": "example_only",
  "nickname": "样例作者（虚构）",
  "displayed": 1,
  "pages": [
    {
      "items": [
        {
          "id": "1000000000000000001",
          "author": "sample_writer",
          "kind": "video",
          "title": "虚构发布说明",
          "published": 1700000000,
          "pinned": false,
          "transcript": "虚构口播示范。",
          "transcript_source": "manual"
        }
      ],
      "end": true,
      "next": null
    }
  ]
}
```

| 字段 | 规则 |
| --- | --- |
| `author` | 外层与每条作品必填，必须等于目标主页标识 |
| `handle` / `nickname` | 可选。已有明确抖音号时与本次不符会停止 |
| `displayed` | 同一口径的精确作品总数，可省略或填 null。不要把“几百+”换算成确切值 |
| `pages` | 从新到旧的有序页数组。中间页使用非空 `next`，最后一页须明确 `end: true`，此时 `next` 必须为空值或省略 |
| `items` | 每页最多一万条。空页只在明确总数为零且第一页已结束时成立 |
| `id` | 16 至 22 位十进制数字**字符串**。禁止用浮点数或电子表格的科学计数值 |
| `kind` | `video` 或 `note`。视频与图文统一按作者和作品 ID 去重 |
| `published` | Unix 秒。未知时留空值或省略，禁止用抓取时间代填 |
| `title` / `pinned` | 发布说明字符串和置顶布尔值，缺省为空和 false |
| `transcript` | 可选正文。提供正文时同时填 `transcript_source`，可选 `subtitle`、`transcript`、`asr`、`manual` |
| `scope` | 默认为 `history`。只给最新可见窗口时填 `window`，单页、非末页、不得附下一页游标。仅计数时填 `count`，同时提供作者、抖音号、昵称、精确总数和空数组 |

一个 JSON 文档或一次 HTTPS 返回上限 12 MiB。一轮最多 500 页、15 万条原始记录。游标使用长度 1 至 512 的字母、数字或 `_.:+/=-`。处理断点时来源和游标语义必须相同。任意位置出现异常空页、重页、重复游标、同 ID 的冲突类型或时间，保留旧档并记录证据。

### 一次导入与独立核验

```sh
python -m works_radar --data ./trial-import add https://www.douyin.com/user/sample_writer --source inbox --paused
python -m works_radar --data ./trial-import import sample_writer examples/baseline.json --reference examples/reference.txt
python -m works_radar --data ./trial-import history sample_writer
python -m works_radar --data ./trial-import evidence sample_writer 1
```

命令行的 `--reference` 接受 UTF-8 文本，每行一个数字 ID。若仅需比较而不改库，在面板用“对照清单”，它还支持每行一个无参数的标准作品链接。比对的可信度取决于参照是否独立、是否同一作者、同一时间和同一范围。用自己的输出作输入只能验证文件回读。

### 自动读取授权清单

将完整文件先写入同一目录的临时文件，完成后原子替换 `<数据目录>/inbox/<author>.json`。切换到 `inbox` 来源并启用检查。每轮读取当时已发布的清单，来源方不更新就不会发现新作品。不要在同一个清单里混合不同博主，也不要将零散参考链接伪装成带有末页证明的完整清单。

## HTTPS 分页来源

这是作品雷达定义的接口，需要自己的授权适配服务。它无法代办第三方数据许可或创作者 OAuth 授权。

- 管理员配置 `RADAR_FEED_URL=https://your-approved-data-source.example/works`，限 HTTPS 默认端口，不接受内嵌用户名、密码、查询串和片段。可选 `RADAR_FEED_TOKEN` 作为 Bearer 令牌。
- 依次发送 `GET /works?author=sample_writer&cursor=` 和 `GET /works?author=sample_writer&cursor=page2`。请求携带 `Accept: application/json`。不跟随重定向，401、403、429 会暂停此来源。
- 每个 200 响应使用 `application/json`，返回**单页对象**，每页独立带 `author`，每条作品也带 `author`。如返回回显的 `cursor`，首次为 null，后续与上次 `next` 完全一致。
- 首次在线检查从头开始。发生网络中断且留有断点时，确认来源快照仍有效，再使用 `sync <author> --resume`。本地文件使用 `import <author> <文件> --resume` 并提供含原断点的同一批次完整文件。若文件内容发生变化，从头重读。

```json
{
  "author": "sample_writer",
  "displayed": 2,
  "cursor": null,
  "items": [{"author":"sample_writer","id":"1000000000000000001","kind":"video"}],
  "next": "page2",
  "end": false
}
```

```json
{
  "author": "sample_writer",
  "displayed": 2,
  "cursor": "page2",
  "items": [{"author":"sample_writer","id":"1000000000000000002","kind":"note"}],
  "next": null,
  "end": true
}
```

若获准使用[抖音授权账号视频列表](https://open.douyin.com/platform/resource/docs/openapi/video-management/douyin/search-video/account-video-list)，由可信适配服务维护凭据、授权主体与主页的绑定，并提供可核对的作品 ID。请勿把第三方加密标识或开放平台返回的非数字标识直接拼成公开作品页地址。视频清单和包含图文的主页总数可能口径不同，无法确认时不填 `displayed`。

## 公开页限制

公开页组件只在临时浏览器内阅读当前文档及其正常呈现的作品卡片，不使用已有账户会话。桌面端仅取作者作品区，分享页将已呈现的卡片数和页面本次载入的作品列表对齐。页面可能没有时间、置顶信息或完整作者字段。仅通过主页作品区归属的条目会注明证据等级。弹出登录或验证要求时停止。来源本身不能列出的作品不会被推断为已收录。
