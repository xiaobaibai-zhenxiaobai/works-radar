# 一台服务器运行作品雷达

参考部署为 Linux、systemd、Python 3.10+。下面假定 Python 命令为 `python3`。先看[安全说明](../SECURITY.md)。服务包含一个同步和媒体工作线程，检查与转写串行执行。浏览器或语音进程按需启动，用完退出。没有额外的 Redis、数据库守护程序或任务计划。

## 选择组件

| 目标 | 安装内容 |
| --- | --- |
| 导入授权 JSON、对账、检索、导出及读取授权 HTTPS 接口 | Python 3.10+，含 sqlite3 |
| 从允许使用的公开主页读取可见作品 | 加 Node.js 20+、npm、Playwright Core、系统 Chrome 或 Chromium |
| 检查 MP4 并保存视频 | 加 FFmpeg 与 ffprobe，需要已提供正文或可用的转写组件 |
| 无字幕视频转写 | 加独立 Python 3.11 或 3.12 环境、sherpa-onnx、NumPy、SenseVoiceSmall int8 模型 |

建议先保留约 1 GiB 可用内存用于单个实例，并留出浏览器、模型、数据库和媒体所需磁盘。服务样例将内存软阈值设为 640 MiB、上限设为 896 MiB，复杂页面或大清单可能需要调整。重型步骤请勿与其他大任务同时执行。

## 1. 安装代码

在**空的新部署位置**执行。先下载并审阅代码，确认 `/opt/works-radar` 和 `works-radar.service` 尚未被占用。已有部署见文末“更新”。命令使用发行版提供的 Python 及外部依赖。

```sh
git clone --branch v0.1.0 --depth 1 https://github.com/xiaobaibai-zhenxiaobai/works-radar.git
cd works-radar
python3 -B -m unittest discover
sudo install -d -m 0755 /opt/works-radar/releases/v0.1.0 /opt/works-radar/runtime
git archive HEAD | sudo tar -x -C /opt/works-radar/releases/v0.1.0
sudo ln -s /opt/works-radar/releases/v0.1.0 /opt/works-radar/current
```

若使用 Release 源码 ZIP，可在校验 SHA-256、解压后把包内 `works-radar-版本号/` 的**内容**安装到上述版本目录。确保所有父目录及包内代码可供服务用户读取，仅管理员能修改。代码根目录内应直接看见 `works_radar/__main__.py`。

<a id="browser"></a>
## 2. 按需安装页面读取组件

安装仍受支持的 Node.js、npm 和可使用沙箱的浏览器。系统中的 Node 可执行文件需要低权限用户可访问。不要使用只有管理员家目录能访问的路径。

```sh
node --version
npm ci --omit=dev --ignore-scripts --no-fund --no-audit
export RADAR_CHROME=/opt/google/chrome/chrome
node tests/browser_cases.cjs
sudo install -d -m 0755 /opt/works-radar/runtime/browser
sudo cp -R node_modules /opt/works-radar/runtime/browser/
```

示例浏览器路径请替换为本机实际安装路径。运行浏览器测试使用普通用户，测试仅渲染虚构文档。浏览器启动失败时检查沙箱支持、依赖库、权限和系统策略。不要关闭浏览器沙箱。

## 3. 按需安装转写

准备好 FFmpeg 和 ffprobe，并先阅读[模型与运行时条款](../THIRD_PARTY_NOTICES.md)。以下以发行版 Python 3.12 为例，虚拟环境安装到固定位置。

```sh
ffmpeg -version
ffprobe -version
sudo python3 -m venv /opt/works-radar/runtime/voice
sudo /opt/works-radar/runtime/voice/bin/python -m pip install --only-binary=:all: sherpa-onnx==2.0.4 numpy==2.2.6
sudo python3 deploy/install_asr.py /opt/works-radar/runtime/sensevoice-int8
```

安装脚本从上游发行包校验压缩包、模型和词表 SHA-256，只保留需要的文件和上游许可。可加 `--from-file /path/to/package.tar.bz2` 使用离线包。目标目录已存在会拒绝覆盖。低权限服务需要能够读取模型目录和运行虚拟环境中的 Python。

## 4. 配置服务

```sh
sudo install -m 0600 deploy/environment.example /etc/works-radar.conf
sudoedit /etc/works-radar.conf
sudo install -m 0644 deploy/works-radar.service /etc/systemd/system/works-radar.service
sudo systemctl daemon-reload
sudo systemctl enable --now works-radar.service
sudo systemctl status works-radar.service --no-pager
curl --fail http://127.0.0.1:18747/healthz
```

按已安装组件保留配置。浏览器组件需要 `NODE_PATH=/opt/works-radar/runtime/browser/node_modules`。如果系统服务默认路径找不到 `node` 或 `ffmpeg`，加入实际的 `PATH`。未安装模型时注释掉 `RADAR_MODEL` 和 `RADAR_ASR_PYTHON`。数据源凭据只放在受保护的服务配置中。配置变更后重启本服务。

服务使用 systemd 的动态用户，数据放在 `/var/lib/works-radar`。首次启动默认生成 `access.key`。只在受信任的个人终端读取内容，存入密码管理器，不要贴到命令行参数、工单或公开仓库。已预配 `access.sha256` 的实例只保存校验值，需使用部署时另外交付的密钥。

```sh
sudo cat /var/lib/works-radar/access.key
```

## 5. 访问

在本地电脑用已核实的 SSH 主机别名转发回环端口。替换 `your-server`。

```sh
ssh -o ExitOnForwardFailure=yes -N -L 127.0.0.1:18747:127.0.0.1:18747 your-server
```

浏览器访问 [本机面板](http://127.0.0.1:18747/)，输入密钥。服务器只需已有的安全管理通道。不要开放 18747 的公网访问。关闭转发只会中断面板访问，服务仍在服务器上运行。

## 运维命令

部署样例自带 `deploy/radarctl.sh`。它通过临时 systemd 单元在同一低权限身份执行一次命令，无需单独安装 Python 包。参数含空格时需加引号。输出可能包含真实作品，请妥善保管。

```sh
sudo sh /opt/works-radar/current/deploy/radarctl.sh list
sudo sh /opt/works-radar/current/deploy/radarctl.sh history sample_writer
```

服务可写入状态目录。CLI 导出请用 `/var/lib/works-radar/文件名.xlsx`，授权输入需让该身份可读，避免使用家目录、私人临时目录或符号链接。纯 Python 的单机前台模式也可直接使用 `python3 -m works_radar --data /absolute/private/path serve`，请使用专用普通用户。不要同时启动两个指向同一数据目录的服务。

## 更新与回退

先暂停新任务，等当前处理结束，按[备份说明](operations.md#backup)备份数据。将新版部署到新的只读版本目录，先在隔离目录运行离线测试，再停止服务并切换 `current` 软链接。如服务文件变化，审阅变化后更新并执行 `systemctl daemon-reload`。重启后同时验证健康检查、未登录的数据接口返回 401，以及登录后的作品数和下次检查时间。回退时核对数据库版本是否兼容，必要时在单独位置恢复之前的备份。浏览器、依赖和模型需单独维护。
