# 操作手册

命令从源码目录执行。`--data` 要放在子命令前，示例采用虚构作者。部署为 systemd 服务时，将下列 `python -m works_radar --data ./trial-import` 替换为 `sudo sh /opt/works-radar/current/deploy/radarctl.sh`，并使用服务可读写的绝对路径。

## 检查和追更

```sh
python -m works_radar --data ./trial-import list
python -m works_radar --data ./trial-import history sample_writer
python -m works_radar --data ./trial-import evidence sample_writer 1
python -m works_radar --data ./trial-import events sample_writer --after 0
```

- `list` 返回作者标识 `key`、已保存作品数 `saved`、可用正文数 `transcripts`、已保存视频数 `videos`、暂停原因与 `next_due`。时间使用 Unix 秒，面板和 Excel 使用北京时间。
- `history` 返回最近 20 轮，面板显示最近 15 轮。`evidence` 可按批次查看每页 ID、摘要、是否到达末页与下一页游标的摘要。摘要用于核对本地记录，并非平台签名。
- `events` 按 `seq` 从小到大输出至多 200 条变化，成功消费后记住最大的 `seq`，下次将它传给 `--after`。面板显示最近 40 条事件。系统不向外部聊天或邮箱发送通知。
- `baseline` 首轮只建库。首次出现且发布晚于建库时间归为 `new`，较早的归为 `backfill`。缺发布时间归为 `unknown`，后续补齐可重新归类。标题或正文变化另记 `changed`。来源未给出发布时间时，先看“时间待核”以免漏看刚发现的链接。
- 可见窗口保留与前次的重叠、去除已知置顶后的最长连续重叠和未被窗口解释的总数增长。连续两条或以上且无额外计数缺口才标出连续性，这一指标仍不能证明历史完整。窗口变窄且仍有更多作品时暂停核查。仅计数不会改变已有作品，间隔至少一小时，连续三次仅计数会暂停。
- `sync` 主动查一次。常驻 `serve` 会自动处理到期订阅，每十秒左右检查本机队列，并按每位作者的间隔访问来源。间隔 15 至 10,080 分钟，默认 360。`--weekly` 可为分享页订阅启用每周一次的网页版复核尝试，默认关闭。跨页中断、单页窗口和已遍历分别报告。CLI 未合入清单时可能以状态码 2 返回，同时在标准输出给出检查报告。

```sh
python -m works_radar --data ./trial-import config sample_writer --minutes 360 --pause
# 核实问题解决，且已准备好来源时再恢复
python -m works_radar --data ./trial-import config sample_writer --no-pause
```

不要对验证或权限问题自动重试。取消暂停会使订阅立即到期。清单导入可以在暂停时执行，不自动解除暂停。重新添加同一主页不会修改已有模式、授权或间隔。

## 导出

```sh
python -m works_radar --data ./trial-import export sample_writer ./catalog.xlsx
python -m works_radar --data ./trial-import export sample_writer ./updates.txt --scope updates --after 0
python -m works_radar --data ./trial-import export sample_writer ./confirmed.md --scope new
python -m works_radar --data ./trial-import export sample_writer ./records.jsonl --search 书架
```

| 范围 | 含义 |
| --- | --- |
| `all` | 默认，导出本作者累计入库的作品 |
| `updates` | 建库后首次出现的链接，含补录和待核。后来确认发布时间不会让该链接在新的发现区间重复出现 |
| `new` | 已确认发布晚于建库时间 |
| `backfill` | 建库后找到的旧作 |
| `unknown` | 仍待确认发布时间 |
| `changed` | 有过文案变化，导出当前版本 |

以上增量范围可用 `--after` 指定事件序号，无法与 `all` 同时传入非零序号。若要按时间精确重建多次变更，请读取事件流，作品库只保留当前正文。`--search` 筛选发布说明、正文或 ID。默认不覆盖同名文件，明确使用 `--replace` 才会替换。

Excel 使用文本单元格保存长 ID，单元格超长会有截断提示，链接以标准作品页为目标。大批量或全文备份请用 JSONL，其中保留主页、作品页和来源信息。CSV 中可能被表格程序识别为公式的字段有保护前缀，建议用 Excel 文件查看长 ID。Markdown 分开排版发布说明与正文，TXT 每行只有一个作品链接。

<a id="media"></a>
## 媒体处理

默认不开启媒体处理。只在具有相应权限时开启 `--consent`。权限既是对临时提取语音的确认，也是使用“文案＋视频”时对视频留存的确认。按作者单独选择。

```sh
# 只需保存已取得的字幕，不必授权在线媒体读取
python -m works_radar --data ./trial-import attach sample_writer 1000000000000000001 --text ./my-transcript.txt --text-source subtitle
# 有权处理媒体，且希望保留视频
python -m works_radar --data ./trial-import config sample_writer --mode text_video --consent
python -m works_radar --data ./trial-import attach sample_writer 1000000000000000001 --file ./my-video.mp4
# 既有视频保留，仅停止后续媒体读取
python -m works_radar --data ./trial-import config sample_writer --mode text --no-consent
```

- 本地原文件由操作者保管，程序只处置自身的临时副本。没有可用正文的 MP4 需要先配置转写。已保存的人工正文不会被后续清单中的普通文字覆盖。转写结果可能有错，请特别复核数字、人名和专有名词。
- 有媒体权限后，后续新入库的视频会自动排队，既有作品需从详情页点“加入处理队列”，或用 `queue sample_writer --id 1000000000000000001`。CLI 也可用 `--limit` 限制批量任务。使用 `serve` 执行队列。任务串行，相邻在线媒体任务至少间隔一分钟。
- 自动读取会先校验作品及作者，仅在原页面提供受支持的地址时才处理，不保证每条作品可用。文件需通过类型、大小和 ffprobe 检查。缺少正文、转写失败、来源告警或配额不足时暂停媒体处理，已有目录仍在。解决原因后，先核实状态，再取消媒体暂停并单独重排失败的作品。
- 语音处理在部署机执行。长音轨在约 20 至 26 秒的区间内找较安静的切点，保存分段起止时间，详情页可展开。单条媒体时长上限 3 小时，转写工作进程超时 25 分钟。长视频在慢速 CPU 上可能提前超时。

默认配额以 MiB 为单位。`RADAR_MAX_FILE_MB=256` 为单文件上限，`RADAR_QUOTA_MB=2048` 为全库已保存视频上限，`RADAR_RESERVE_MB=2048` 为磁盘保留余量。数据库、备份、模型和浏览器不计入视频配额。达到上限时不淘汰旧视频。

<a id="backup"></a>
## 备份、恢复与密钥

1. 先等待执行中的任务结束。使用 systemd 时停止 `works-radar.service`，再单独备份整个状态目录。`StateDirectory` 配合动态身份时可能映射到私有目录，应备份实际目录内容。备份需保护权限，代码、服务配置和外部依赖版本也要记录。
2. SQLite 使用 WAL，运行中只复制主文件可能丢失已提交数据。只需在线数据库副本时，请用 SQLite 的 backup 接口。数据库副本不含视频。恢复到单独的空位置后，检查 `PRAGMA integrity_check`、作品数、视频哈希和权限，再切换到生产位置。
3. 自动生成的 `access.key` 只允许文件所有者读取。需要轮换时先停服务，将原密钥保存在安全位置，在受保护的状态目录建立新的随机密钥或校验值，确保服务身份可读。重启会清空旧会话。若使用 `access.sha256`，它优先于明文密钥，需写入一个由 32 字节随机数生成的 URL 安全令牌的 SHA-256 小写十六进制值，哈希输入不包含结尾换行。不要把校验值当密钥输入。
4. 在没有网络访问的隔离副本里演练恢复，防止两个服务同时订阅。首轮复查时对比上次检查时间和最新窗口，发现期间无连续重叠，就使用获准使用的完整清单补查。

## 常见停止原因

| 原因 | 建议 |
| --- | --- |
| `visible_window` / `count_only` | 只展示可见一批或总数。需要完整历史时接入独立授权来源 |
| `verification_required` / `feed_denied` | 保持暂停，核查平台提示、授权和使用范围 |
| `unmatched_grid` / `window_narrowed` | 当前卡片与可见清单不一致或突然缩小，保留旧目录待检查 |
| `count_changed` / `conflicting_item` | 同次读取跨页总数变化或 ID 出现矛盾，请核查来源快照 |
| `browser_start` / `browser_missing` | 检查 Node、Playwright、浏览器路径和沙箱权限 |
| `interrupted` | 启动时发现未结束的检查或任务，优先复核日志和已保存的批次 |
| `media_unavailable` / `asr_failed` | 检查授权、文件、音轨、模型和内存。可单独提供授权文本 |
| `quota` / `low_disk` | 检查项目配额与系统余量，安全备份后再决定下一步 |
