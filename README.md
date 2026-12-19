# 拾流 StreamPick

一款面向 Windows 的多平台直播自动录播工具。产品形态参考 BililiveRecorder：添加直播间后定时检查开播状态，开播自动录制、下播自动停止，支持分段、断流重连、代理、系统托盘与命令行。1.1 版本新增“仅跳舞时录制”，1.2 版本在原有虎牙支持之上整合了斗鱼、B站、抖音、TikTok、YouTube、快手、小红书和 PandaTV（检测 + 停服提示）；1.3 版本正式更名为“拾流 / StreamPick”，1.3.1 版本启用全新的“双色行书”应用图标。

[下载 Release](https://github.com/nianyumeng-carlos/StreamPick/releases) · [MIT License](LICENSE)

> 更名说明：配置格式不变，把旧目录的 `config.json` 放到 `StreamPick.exe` 同目录即可继续使用；旧版 `HuyaRecorder` 开机自启项会在首次启动时自动迁移。旧环境变量 `HUYA_RECORDER_CONFIG` 仍兼容，新名称是 `STREAM_PICK_CONFIG`。

![直播间列表](docs/screenshots/rooms-live.png)

## 支持的平台

| 平台 | 输入示例 | 解析方式 | 当前状态 |
| --- | --- | --- | --- |
| 虎牙 | `998`、`huya:998`、`https://www.huya.com/998` | 原生页面 + WUP `wsSecret` 签名 | 完整支持，实测 34 秒连续录制、仅跳舞模式端到端通过 |
| 斗鱼 | `douyu:9999`、`https://www.douyu.com/9999` | Streamlink | 已实现并实测直播解析（`douyu:9999`） |
| B站 | `bilibili:6`、`https://live.bilibili.com/6` | Streamlink（请求会话 + UA） | 已实现并实测直播解析（`bilibili:6`，HLS） |
| 抖音 | `douyin:73596365817`、`https://live.douyin.com/...` | Streamlink | 已实现并实测直播解析（`douyin:73596365817`） |
| TikTok | `tiktok:用户名`、`tiktok:房间号`、`https://www.tiktok.com/@用户名/live` | 原生 Webcast 接口，FLV 优先 | 已实现并实测直播解析，代理下 FLV 录制成功 |
| YouTube | `youtube:@频道名`、`youtube:channel/频道ID`、直播链接 | yt-dlp | 已接入；因 YouTube 风控，需要 cookies 文件或浏览器 cookies |
| 小红书 | `xiaohongshu:房间号`、`https://www.xiaohongshu.com/livestream/...` | `xhshow` 签名 + H5 直播间接口 | 已实现并实测直播解析，FLV 5 秒录制成功 |
| 快手 | `kuaishou:主播ID`、`https://live.kuaishou.com/u/主播ID` | 公开主页解析；失败时回退首页/推荐列表 | 有限支持：主页/接口易限流，失败率较高 |
| PandaTV | `pandatv:10000` | 平台已停服 | 仅保留提示：panda.tv 已停止服务 |

> 输入不带平台前缀的纯数字/链接默认按虎牙处理，以兼容原有用法；也可以使用 `平台:房间号` 前缀明确指定平台，例如 `douyu:9999`。`小红书`/`B站`/`YouTube`/`快手` 的别名分别支持 `xhs`、`bili`、`yt`、`ks` 等。

## 功能特性

- **多平台自动监控与录制**：添加直播间后定时检查开播状态，开播自动录制，下播自动停止；可选录制轮播/重播。
- **仅跳舞时录制（1.1 新增，实验功能）**：每个直播间可选择“全程录制”或“仅跳舞时录制”。后者先拉取最低画质检测流（不写盘），根据音频节拍、MediaPipe 姿态周期/幅度以及身体动作综合判断；默认要求画面中能看到髋部/腿部并有持续身体动作，确认跳舞后才启动高画质录制，停止跳舞后自动结束。灵敏度和开始/结束确认时间可在设置中调整。
- **画质与线路选择**：虎牙支持自动选择最高画质，也可以指定“蓝光50M / 蓝光20M / 超清”等画质以及 Alibaba、腾讯云、华为云等 CDN 线路；其他平台按提取器返回的画质/线路展示。
- **可靠的虎牙签名**：通过虎牙 WUP 接口获取 `getCdnTokenInfoEx` 令牌并本地重新生成 `wsSecret` 防盗链参数，失败时回退到页面参数；支持较长时间的连续录制。
- **无损转存**：调用 FFmpeg `-c copy`，不重新编码，CPU 占用低；输出格式支持 FLV、TS、MKV。
- **自动分段**：按单文件时长、单文件大小或直播标题变化自动切分，切换分段时录制不中断。
- **断流重连**：直播流断开后自动重连并轮换 CDN/协议，快速恢复录制。
- **直播封面**：开播时保存封面到直播间目录。
- **图形界面**：原生深色界面，支持搜索/筛选、实时状态与录制速度、系统托盘、单实例、桌面通知、开机自启。
- **命令行工具**：提供 `check / add / list / status / remove / run` 子命令，适合脚本化与无人值守。
- **便携式配置**：配置、日志、默认录制目录均在程序目录下；不写注册表（开机自启除外，由用户主动开启）。
- **Cookie 支持**：YouTube（以及需要登录态的平台）可使用 Netscape 格式 cookies.txt 或从已安装浏览器读取 cookies。

## 快速开始

### 使用发布包

1. 解压 `StreamPick-1.3.1-win64.zip`，双击 `StreamPick.exe`。
2. 确保系统中有 FFmpeg：
   - 程序会自动在 `PATH`、程序目录、WinGet、Chocolatey、Scoop 等位置查找 `ffmpeg.exe`；
   - 也可以把 `ffmpeg.exe` 放在 `StreamPick.exe` 同目录，或下载 [FFmpeg](https://www.gyan.dev/ffmpeg/builds/) 后在“设置 → FFmpeg”里指定；
   - 推荐命令：`winget install --id Gyan.FFmpeg -e`。
3. 点击“添加直播间”，粘贴直播间链接或输入房间号/主播名，查询后添加到列表；需要只录跳舞时，把“录制模式”改为“仅跳舞时录制”。
4. 保持“自动监控并录制”开启，开播时自动录制。录制文件默认保存在程序目录下的 `recordings\<房间号>-<主播名>\`。
5. 如需访问 TikTok / YouTube，通常需要在“设置 → 访问代理”里填写代理（例如 `http://127.0.0.1:7890`）。
6. YouTube 出现“要求登录/校验”时，在“设置 → Cookie（YouTube 等）”填写 cookies.txt 路径，或填写浏览器名称（如 `edge` / `chrome` / `firefox`）。

发布包可在本仓库的 Releases 页面下载；如果暂时没有可用 Release，也可以按下方“构建与测试”章节自行生成。

### 从源码运行

需要 Python 3.10+（自带 Tkinter）、FFmpeg，以及 `requirements.txt` 中的依赖（普通录制仅需 Pillow/pystray，虎牙签名还需 requests；多平台解析需要 streamlink、yt-dlp、xhshow；仅跳舞录制还需要 numpy 和 MediaPipe）。

```powershell
python -m pip install -r requirements.txt

# 图形界面
python gui_entry.py

# 命令行
python -m stream_pick version
python -m stream_pick --config my.json check 660000
python -m stream_pick --config my.json check douyu:9999
python -m stream_pick --config my.json check tiktok:laras.sterni
```

## 图形界面

### 直播间

- 顶部统计卡片显示监控房间数、直播中、录制中、本次录制文件数量与大小。
- 支持按主播/房间号/标题搜索，并按全部、直播/轮播、录制中、未开播、异常筛选。
- 卡片会显示平台、当前直播标题、画质/线路偏好、最后检查时间、录制速度与大小、耗时；操作包括开始/停止录制、打开目录、设置。

### 设置

![设置页面](docs/screenshots/settings.png)

- 录制目录：支持绝对路径和相对路径（相对路径相对于配置文件所在目录）。
- 文件格式：FLV / TS / MKV（无损转存）。
- 分段：单文件最长时长（分钟，0 为不限制）、单文件大小上限（MB，0 为不限制）、标题变化时自动分段。
- 命名规则：文件夹模板和文件名模板，使用下方列出的变量。
- 录制参数：默认画质、默认线路、断流重连等待、无数据超时、HTTP/HTTPS 代理（如 `http://127.0.0.1:7890`）。
- Cookie（YouTube 等）：`cookies.txt` 文件路径，或浏览器名（`edge` / `chrome` / `firefox`）。读取浏览器 cookies 需要在同一台机器上已登录对应浏览器；部分 Chromium 版本受 DPAPI 加密限制，如读取失败请改用 `cookies.txt`。
- 仅跳舞检测：灵敏度、开始确认时间、结束确认时间。
- 运行选项：最小化到系统托盘、桌面通知、开机自启。

### 仅跳舞时录制（1.1 新增，实验功能）

![跳舞检测设置](docs/screenshots/dance-settings.png)

- 在“添加直播间”或直播间“设置”中选择录制方式：“全程录制”或“仅跳舞时录制”。
- 仅跳舞模式下，开播后先拉取该房间的最低画质检测流。检测流只输出分析用的低分辨率画面（224×126、4 fps）和音频（16 kHz 单声道），**不会写入任何录制文件**；确认跳舞后才用当前选择的画质/线路打开正式录制，停止跳舞后自动结束本次录制。
- 判断依据：音频频谱通量自相关（60–200 BPM 节拍强度）、MediaPipe Pose 关键点运动幅度以及周期性动作分数相乘，再结合短时平滑和滞回阈值。为了避免把唱歌、聊天、比手势误判成跳舞，默认要求画面中能看到髋部/腿部，并且躯干或腿部存在持续动作；只有头肩/手臂的纯近景不会自动触发。麦克风没有收到背景音乐时，仍可凭持续且周期性的全身/大半身动作触发；完全识别不到人体时退回画面运动量判断。
- 灵敏度（开始阈值/停止阈值）：低 `0.64/0.48`、标准 `0.54/0.38`、高 `0.44/0.30`；默认需要连续 5 秒达到开始阈值才开始录制，连续 25 秒低于停止阈值才结束录制。两个默认时间可在设置中调整（开始 2–60 秒，结束 5–300 秒）。
- 需要 numpy 和 MediaPipe（发布包已包含）。MediaPipe 在中文用户名路径下可能无法加载模型，程序会自动在 `C:\Users\Public\StreamPick\mediapipe-runtime` 或 `C:\ProgramData\StreamPick\mediapipe-runtime` 创建纯 ASCII 路径的目录联接，再导入 MediaPipe。
- 当前仅跳舞检测在虎牙直播间上做过完整实测；其他平台理论上也能使用，但尚未逐一验证。检测流是 FLV 还是 HLS 取决于平台/线路，Proxy 和 Cookie 沿用当前设置。
- 已知限制：不是 100% 准确；开始跳舞后通常有 2–5 秒确认延迟；纯头肩/手臂近景舞蹈、遮挡严重、画面中看不到腰腿时会漏判；多人同框、镜头切换、大幅手势或游戏画面中的运动元素可能误判；检测流与正式录制同时运行时会占用额外网络和少量 CPU 资源。可按主播实际情况调整灵敏度和确认时间。

### 日志

![日志页面](docs/screenshots/logs.png)

实时显示运行日志，支持复制、清空显示、打开日志目录。日志同时按天滚动写入 `logs\stream-pick.log`。

### 命名变量

文件夹模板可用：`{room_id}`、`{streamer}`。

文件名模板可用：

| 变量 | 说明 | 示例 |
| --- | --- | --- |
| `{room_id}` | 房间号（多平台带平台前缀） | `660000`、`douyu:9999` |
| `{streamer}` | 主播名 | `某某主播` |
| `{title}` | 直播标题 | `今晚八点开播` |
| `{start_time}` | 分段开始时间 | `20261218-214831` |
| `{date}` | 日期 | `20261218` |
| `{time}` | 时间 | `214831` |
| `{part}` | 分段序号（三位） | `001` |

未识别的占位符会回退为默认命名；Windows 文件名中的非法字符会被安全替换，过长名称会自动截断。

## 平台说明与已知限制

- **虎牙**：沿用页面解析 + WUP 签名；房间号、`huya:房间号`、虎牙链接均可。
- **斗鱼 / B站 / 抖音**：通过 Streamlink 解析，已实现并验证了在播房间；部分房间可能需要登录 Cookie 或更高频率更新解析器。B站直播间有开播/轮播状态，轮播可通过“同时录制轮播/重播”开关控制。
- **TikTok**：使用 `webcast.tiktok.com` 的 `room/info_by_user` / `room/info` 接口（可能需要代理）；支持 `tiktok:@用户名/live` 链接以及 `tiktok:用户名`、`tiktok:房间号` 输入。优先使用 FLV，HLS 作为兜底。该接口不是公开稳定协议，可能被地区策略/限流影响；如果返回“要求登录/校验”，请配置代理和 Cookie。
- **YouTube**：通过 yt-dlp 解析直播/频道链接；由于 YouTube 的反爬校验，当前环境通常需要配置 `cookies.txt` 或浏览器 cookies。`youtube:@频道` 或完整的 `youtube.com/@频道/live` 链接均可。
- **小红书**：使用 `xhshow` 生成匿名签名后调用 H5 直播间接口，`xiaohongshu:房间号` 或完整 `/livestream/...` 链接均可，无需登录 Cookie。若遇到 HTTP 406，多为风控，稍后重试或更新 `xhshow`。
- **快手**：通过 `live.kuaishou.com/u/<主播ID>` 公开页面解析，部分情况下会回退到首页/推荐列表按主播匹配。快手的页面和推荐接口存在较强的频率限制（`请求过快` / `errorType`），且无登录 Cookie 时命中率有限，因此当前属于“尽力支持”；建议优先使用主播主页链接，失败时配置代理并降低检查频率。
- **PandaTV**：`panda.tv` 已停止服务，域名跳转出售页并返回 403；保留该平台的识别与明确提示，避免误认为程序出错。

## 命令行

全局选项 `--config` 必须放在子命令前面：

```powershell
stream-pick --config my.json check 660000
stream-pick --config my.json check douyu:9999
stream-pick --config my.json check "https://www.youtube.com/@SkyNews/live"
stream-pick --config my.json add 9999 --quality auto --cdn auto
stream-pick --config my.json add douyu:9999 --quality auto --cdn auto
stream-pick --config my.json add 880351 --mode dance --quality auto --cdn auto
stream-pick --config my.json add "https://www.tiktok.com/@username/live" --no-auto
stream-pick --config my.json list
stream-pick --config my.json status 660000
stream-pick --config my.json status douyu:9999
stream-pick --config my.json remove douyu:9999
stream-pick --config my.json run
```

- `check <房间号/链接>`：查询直播间并打印信息，不写入配置；加 `--json` 输出 JSON。
- `add <房间号/链接>`：添加直播间并保存配置；不写平台前缀的纯数字按虎牙房间号处理，添加其他平台请加前缀（如 `douyu:9999`）。`--quality`、`--cdn` 指定画质/线路，`--mode always|dance` 选择全程录制或仅跳舞时录制，`--no-auto` 只监控不自动录制，`--record-replay` 轮播也录。自动录制会在执行 `run` 或打开图形界面后开始。代理和 Cookie 请在图形界面“设置”或 `config.json` 中配置。
- `list` / `status [房间号]`：查看已配置直播间或单个直播间状态；均支持 `--json`。
- `remove <房间号>`：删除直播间（多平台需使用带前缀的房间号）。
- `run`：前台运行监控与自动录制，按 Ctrl+C 退出并保存已录内容。
- `version`：显示版本。

`--json` 输出为 UTF-8 编码，便于被其他程序读取。

## 配置说明

默认配置文件为程序目录下的 `config.json`（源码运行时为项目根目录）；可用环境变量 `STREAM_PICK_CONFIG`（兼容旧变量 `HUYA_RECORDER_CONFIG`）或命令行 `--config` 覆盖。

```json
{
  "version": 1,
  "settings": {
    "record_root": "recordings",
    "poll_interval": 10,
    "segment_minutes": 120,
    "segment_size_mb": 0,
    "split_on_title_change": true,
    "save_cover": true,
    "default_quality": "auto",
    "prefer_cdn": "auto",
    "reconnect_delay": 3,
    "stall_timeout": 30,
    "ffmpeg_path": "",
    "proxy": "http://127.0.0.1:7890",
    "cookies_file": "",
    "cookies_from_browser": "",
    "file_format": "flv",
    "folder_template": "{room_id}-{streamer}",
    "filename_template": "录制-{room_id}-{start_time}-{part}-{title}",
    "minimize_to_tray": true,
    "notify": true,
    "launch_at_startup": false,
    "dance_sensitivity": "normal",
    "dance_start_seconds": 5,
    "dance_stop_seconds": 25
  },
  "rooms": [
    {
      "room_id": "660000",
      "platform": "huya",
      "auto_record": true,
      "record_mode": "always"
    },
    {
      "room_id": "douyu:9999",
      "platform": "douyu",
      "auto_record": true,
      "record_mode": "always"
    }
  ]
}
```

房间 `platform` 可省略，程序会根据 `room_id` 前缀推断（无前缀视为虎牙）；`quality` 和 `cdn` 使用 `auto` 时跟随自动选择；`record_mode` 为 `always`（默认，全程录制）或 `dance`（仅跳舞时录制）。`poll_interval` 会被限制在 3～3600 秒，`reconnect_delay` 为 1～300 秒，`stall_timeout` 为 10～600 秒；`dance_sensitivity` 为 `low`/`normal`/`high`，`dance_start_seconds` 为 2～60 秒，`dance_stop_seconds` 为 5～300 秒。`cookies_from_browser` 可填 `edge`/`chrome`/`firefox` 等；FFmpeg 的路径优先级大致为：设置中指定 → 环境变量 `FFMPEG_PATH` → 程序目录 → PATH → WinGet / Chocolatey / Scoop 等常见位置。

## 项目结构

```text
StreamPick/
├─ gui_entry.py                 图形界面入口
├─ cli_entry.py                 命令行入口
├─ stream_pick/
│  ├─ huya.py                   虎牙页面解析、画质/线路构建、房间与签名查询
│  ├─ huya_wup.py               虎牙 WUP 令牌请求/解析与 wsSecret 生成
│  ├─ platforms.py              多平台注册、链接归一化与各平台解析适配器
│  ├─ dance.py                  低画质检测流、音频节拍 + 姿态/运动评分与状态机
│  ├─ mediapipe_env.py          MediaPipe 中文路径兼容（ASCII 目录联接）
│  ├─ recorder.py               FFmpeg 录制会话、分段、重连
│  ├─ manager.py                多房间调度、状态快照、持久化
│  ├─ config.py / models.py     配置与数据模型
│  ├─ naming.py                 命名模板与路径安全
│  ├─ cli.py                    命令行实现
│  ├─ gui/                      Tkinter 深色界面（直播间/设置/日志/对话框）
│  └─ ffmpeg_utils.py           FFmpeg 自动查找与版本探测
├─ tests/                       单元测试（77 项）
├─ assets/                      应用图标
├─ docs/screenshots/            README 截图
└─ scripts/build.ps1            PyInstaller 打包脚本
```

## 构建与测试

```powershell
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests -v
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build.ps1

# 如需把本机 ffmpeg.exe 一起打进发布目录：
.\scripts\build.ps1 -BundleFfmpeg
```

打包脚本会生成 `release\StreamPick\`（含 `StreamPick.exe`、`stream-pick.exe`、README 和截图）以及 `release\StreamPick-1.3.1-win64.zip`。发布包打包了 MediaPipe、OpenCV、Streamlink、yt-dlp、xhshow，可执行文件和压缩包体积较大；程序运行时会先解压到 `C:\Users\Public\StreamPick\runtime`。默认不内嵌 FFmpeg，以控制体积；可用 `-BundleFfmpeg` 或手动将 `ffmpeg.exe` 放入发布目录。

> 注意：打包脚本保存为 UTF-8 with BOM，以确保 Windows PowerShell 5.1 正确解析中文提示；如果编辑后 BOM 丢失，脚本可能因编码问题启动失败。

## 相对 BililiveRecorder 的改动

- 从参考工具仅借鉴了产品形态（房间列表、自动录播、配置持久化、按标题分段、托盘与开机自启），实现完全重写为 Python + Tkinter + FFmpeg，不依赖 .NET 运行时。
- 录制管线针对虎牙的 FLV/CDN 与防盗链机制重新设计：通过 WUP 获取并生成签名参数，自动线路排序（HTTPS 优先），断流自动重连并轮换线路。
- 1.2 新增多平台适配器：斗鱼、B站、抖音、TikTok、YouTube、快手、小红书与 PandaTV 均可使用统一的房间列表、监控和录制管线；TikTok 使用原生 Webcast 接口，YouTube 通过 yt-dlp + cookies，小红书通过 `xhshow` 匿名签名，快手为有限支持。
- 内置 FFmpeg 自动检测，并把录制格式、分段大小/时长、代理、Cookie、画质/线路选择等集中到图形化设置中。
- 增加了实时状态面板、日志查看器、搜索筛选、在线查询直播间、轮播录制开关等常用功能。
- 增加了“仅跳舞时录制”模式：用低画质检测流做音频节拍 + 姿态幅度/周期 + 身体动作门控判断，检测过程中不写盘，确认后才启动高画质录制。
- 提供命令行子命令和 JSON 输出，便于自动化。

## 验证情况

- 单元测试：77 项全部通过（平台解析、虎牙 WUP 签名与回退、多平台适配器、TikTok Webcast 解析、配置、命名、录制器、管理器、跳舞检测评分与状态机）。合成检测测试验证了“有节拍 + 周期性动作且髋部可见”时的高分、“有音乐但静止”的低分，以及“只有头肩/手臂、看不到髋腿”时不触发；真实直播画面无法用单元测试完全模拟。
- 多平台实测（有网环境）：
  - 斗鱼 `douyu:9999` 直播中，解析到 5 条流/5 种画质；
  - B站 `bilibili:6` 直播中，解析到 HLS；
  - 抖音 `douyin:73596365817` 直播中，解析到 2 条流；
  - 小红书 `xiaohongshu:570590564302381345` 直播中，FLV 录制 5 秒成功（约 7.6 MB）；
  - TikTok `tiktok:laras.sterni` 与房间号均解析为直播，代理下 FLV 录制 5 秒成功（约 1.29 MB）；HLS 在本环境返回 403，因此程序优先 FLV；
  - YouTube 在无 cookies 时返回明确的“需要登录/校验 + 配置 cookies”的错误提示；在有 cookies 的机器上可正常解析；
  - 快手在无登录状态下的公开主页/推荐解析易受快手限流，当前作为有限支持；PandaTV 返回停服提示。
- 图形界面：多平台房间查询/添加/编辑、Cookie 设置、跳舞检测设置与页面切换通过程序化检查；房间列表可同时展示多个平台的直播状态。
- 虎牙真实录制：房间 998 使用 WUP 签名连续录制 34 秒无断流，生成单个 FLV（2,186,386 字节，ffprobe 时长 39.8 秒，H.264 2560×1440 + AAC）。
- 仅跳舞检测实测（75 秒 × 7 个直播间，低画质检测流）：正样本 880351 检测为 dancing 102/107 行，评分均值 0.752、最高 0.924；用户提供的 154928、578542、673958、29102125 在最终门控下均未误触发（0 行）。端到端测试中，880351 约 5 秒确认后自动从低画质检测切换为蓝光8M/TX/https 正式录制，生成约 14 MB 的 FLV 文件，事件顺序为 `recording_started → segment_started → segment_recorded → recording_stopped`。
- 仅跳舞检测/虎牙 WUP 的更多校准细节见 git 历史与前一版本发布说明。
- 已知限制汇总：YouTube 常需 cookies；TikTok 需代理且接口非公开稳定协议；快手支持有限；小红书受签名/风控影响；PandaTV 已停服；仅跳舞模式并非 100% 准确，纯近景舞蹈可能漏判。

## 注意事项

- 仅支持 Windows（使用 Tkinter、系统托盘和 Windows 注册表开机自启）。
- 录制依赖 FFmpeg；FFmpeg 需支持 FLV/TS/MKV 的流复制。
- 仅用于录制你有权录制的内容，请遵守各平台规则与相关法律法规。
- 平台接口、签名与风控可能变化；如遇无法解析/录制失败，请查看日志并在设置中调整代理、Cookie、线路或画质，或更新代码。
- 读取浏览器 cookies 可能受浏览器版本/DPAPI 影响；优先使用导出的 `cookies.txt`。

## 许可证

本项目采用 [MIT License](LICENSE) 开源。
