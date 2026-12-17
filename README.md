# 虎牙录播 HuyaRecorder

一款面向 Windows 的虎牙直播自动录播工具。界面与使用方式参考 BililiveRecorder，专门适配虎牙直播的直播间页面、画质/线路列表和防盗链签名（WUP / `wsSecret`），使用 FFmpeg 无损转存直播流。1.1 版本新增“仅跳舞时录制”：先用低画质检测流判断是否跳舞，确认后在正式录制时切换到高画质。

[下载 Release](https://github.com/nianyumeng-carlos/HuyaRecorder/releases) · [MIT License](LICENSE)

![直播间列表](docs/screenshots/rooms-live.png)

## 功能特性

- **自动监控与录制**：添加直播间后定时检查开播状态，开播自动录制，下播自动停止；可选录制轮播/重播。
- **仅跳舞时录制（1.1 新增，实验功能）**：每个直播间可选择“全程录制”或“仅跳舞时录制”。后者拉取最低画质流做轻量检测（不写盘），根据音频节拍、MediaPipe 姿态周期/幅度以及身体动作综合判断；默认要求画面中能看到髋部/腿部并有持续身体动作，确认跳舞后才启动高画质录制，停止跳舞后自动结束。灵敏度和开始/结束确认时间可在设置中调整。
- **画质与线路选择**：支持自动选择最高画质，也可以指定“蓝光50M / 蓝光20M / 超清”等画质以及 Alibaba、腾讯云、华为云等 CDN 线路。
- **可靠的虎牙签名**：通过虎牙 WUP 接口获取 `getCdnTokenInfoEx` 令牌并本地重新生成 `wsSecret` 防盗链参数，失败时回退到页面参数；支持较长时间的连续录制。
- **无损转存**：调用 FFmpeg `-c copy`，不重新编码，CPU 占用低；输出格式支持 FLV、TS、MKV。
- **自动分段**：按单文件时长、单文件大小或直播标题变化自动切分，切换分段时录制不中断。
- **断流重连**：直播流断开后自动重连并轮换 CDN/协议，快速恢复录制。
- **直播封面**：开播时保存封面到直播间目录。
- **图形界面**：原生深色界面，支持搜索/筛选、实时状态与录制速度、系统托盘、单实例、桌面通知、开机自启。
- **命令行工具**：提供 `check / add / list / status / remove / run` 子命令，适合脚本化与无人值守。
- **便携式配置**：配置、日志、默认录制目录均在程序目录下；不写注册表（开机自启除外，由用户主动开启）。

## 快速开始

### 使用发布包

1. 解压 `HuyaRecorder-1.1.0-win64.zip`，双击 `HuyaRecorder.exe`。
2. 确保系统中有 FFmpeg：
   - 程序会自动在 `PATH`、程序目录、WinGet、Chocolatey、Scoop 等位置查找 `ffmpeg.exe`；
   - 也可以把 `ffmpeg.exe` 放在 `HuyaRecorder.exe` 同目录，或下载 [FFmpeg](https://www.gyan.dev/ffmpeg/builds/) 后在“设置 → FFmpeg”里指定；
   - 推荐命令：`winget install --id Gyan.FFmpeg -e`。
3. 点击“添加直播间”，粘贴虎牙直播间链接或输入房间号，查询后添加到列表；需要只录跳舞时，把“录制模式”改为“仅跳舞时录制”。
4. 保持“自动监控并录制”开启，开播时自动录制。录制文件默认保存在程序目录下的 `recordings\<房间号>-<主播名>\`。

发布包可在本仓库的 Releases 页面下载；如果暂时没有可用 Release，也可以按下方“构建与测试”章节自行生成。

### 从源码运行

需要 Python 3.10+（自带 Tkinter）、FFmpeg，以及 `requirements.txt` 中的依赖（普通录制仅需 Pillow/pystray；仅跳舞录制还需要 numpy 和 MediaPipe）。

```powershell
python -m pip install -r requirements.txt

# 图形界面
python gui_entry.py

# 命令行
python -m huya_recorder version
python -m huya_recorder --config my.json check 660000
```

## 图形界面

### 直播间

- 顶部统计卡片显示监控房间数、直播中、录制中、本次录制文件数量与大小。
- 支持按主播/房间号/标题搜索，并按全部、直播/轮播、录制中、未开播、异常筛选。
- 卡片会显示当前直播标题、画质/线路偏好、最后检查时间、录制速度与大小、耗时；操作包括开始/停止录制、打开目录、设置。

### 设置

![设置页面](docs/screenshots/settings.png)

- 录制目录：支持绝对路径和相对路径（相对路径相对于配置文件所在目录）。
- 文件格式：FLV / TS / MKV（无损转存）。
- 分段：单文件最长时长（分钟，0 为不限制）、单文件大小上限（MB，0 为不限制）、标题变化时自动分段。
- 命名规则：文件夹模板和文件名模板，使用下方列出的变量。
- 录制参数：默认画质、默认线路、断流重连等待、无数据超时、HTTP/HTTPS 代理（如 `http://127.0.0.1:7890`）。
- 运行选项：最小化到系统托盘、桌面通知、开机自启。

### 仅跳舞时录制（1.1 新增，实验功能）

![跳舞检测设置](docs/screenshots/dance-settings.png)

- 在“添加直播间”或直播间“设置”中选择录制方式：“全程录制”或“仅跳舞时录制”。
- 仅跳舞模式下，开播后先拉取该房间的最低画质检测流。检测流只输出分析用的低分辨率画面（224×126、4 fps）和音频（16 kHz 单声道），**不会写入任何录制文件**；确认跳舞后才用当前选择的画质/线路打开正式录制，停止跳舞后自动结束本次录制。
- 判断依据：音频频谱通量自相关（60–200 BPM 节拍强度）、MediaPipe Pose 关键点运动幅度以及周期性动作分数相乘，再结合短时平滑和滞回阈值。为了避免把唱歌、聊天、比手势误判成跳舞，默认要求画面中能看到髋部/腿部，并且躯干或腿部存在持续动作；只有头肩/手臂的纯近景不会自动触发。麦克风没有收到背景音乐时，仍可凭持续且周期性的全身/大半身动作触发；完全识别不到人体时退回画面运动量判断。
- 灵敏度（开始阈值/停止阈值）：低 `0.64/0.48`、标准 `0.54/0.38`、高 `0.44/0.30`；默认需要连续 5 秒达到开始阈值才开始录制，连续 25 秒低于停止阈值才结束录制。两个默认时间可在设置中调整（开始 2–60 秒，结束 5–300 秒）。
- 需要 numpy 和 MediaPipe（发布包已包含）。MediaPipe 在中文用户名路径下可能无法加载模型，程序会自动在 `C:\Users\Public\HuyaRecorder\mediapipe-runtime` 或 `C:\ProgramData\HuyaRecorder\mediapipe-runtime` 创建纯 ASCII 路径的目录联接，再导入 MediaPipe。
- 已知限制：不是 100% 准确；开始跳舞后通常有 2–5 秒确认延迟；纯头肩/手臂近景舞蹈、遮挡严重、画面中看不到腰腿时会漏判；多人同框、镜头切换、大幅手势或游戏画面中的运动元素可能误判；检测流与正式录制同时运行时会占用额外网络和少量 CPU 资源。可按主播实际情况调整灵敏度和确认时间。

### 日志

![日志页面](docs/screenshots/logs.png)

实时显示运行日志，支持复制、清空显示、打开日志目录。日志同时按天滚动写入 `logs\huya-recorder.log`。

### 命名变量

文件夹模板可用：`{room_id}`、`{streamer}`。

文件名模板可用：

| 变量 | 说明 | 示例 |
| --- | --- | --- |
| `{room_id}` | 房间号 | `660000` |
| `{streamer}` | 主播名 | `某某主播` |
| `{title}` | 直播标题 | `今晚八点开播` |
| `{start_time}` | 分段开始时间 | `20261217-224831` |
| `{date}` | 日期 | `20261217` |
| `{time}` | 时间 | `224831` |
| `{part}` | 分段序号（三位） | `001` |

未识别的占位符会回退为默认命名；Windows 文件名中的非法字符会被安全替换，过长名称会自动截断。

## 命令行

全局选项 `--config` 必须放在子命令前面：

```powershell
huya-recorder --config my.json check 660000
huya-recorder --config my.json add 660000 --quality auto --cdn auto
huya-recorder --config my.json add 880351 --mode dance --quality auto --cdn auto
huya-recorder --config my.json add "https://www.huya.com/660000" --no-auto
huya-recorder --config my.json list
huya-recorder --config my.json status 660000
huya-recorder --config my.json remove 660000
huya-recorder --config my.json run
```

- `check <房间号/链接>`：查询直播间并打印信息，不写入配置；加 `--json` 输出 JSON。
- `add <房间号/链接>`：添加直播间并保存配置；`--quality`、`--cdn` 指定画质/线路，`--mode always|dance` 选择全程录制或仅跳舞时录制，`--no-auto` 只监控不自动录制，`--record-replay` 轮播也录。自动录制会在执行 `run` 或打开图形界面后开始。
- `list` / `status [房间号]`：查看已配置直播间或单个直播间状态；均支持 `--json`。
- `remove <房间号>`：删除直播间。
- `run`：前台运行监控与自动录制，按 Ctrl+C 退出并保存已录内容。
- `version`：显示版本。

`--json` 输出为 UTF-8 编码，便于被其他程序读取。

## 配置说明

默认配置文件为程序目录下的 `config.json`（源码运行时为项目根目录）；可用环境变量 `HUYA_RECORDER_CONFIG` 或命令行 `--config` 覆盖。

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
    "proxy": "",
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
      "auto_record": true,
      "record_mode": "always"
    }
  ]
}
```

房间 `quality` 和 `cdn` 使用 `auto` 时跟随自动选择；`record_mode` 为 `always`（默认，全程录制）或 `dance`（仅跳舞时录制）。`poll_interval` 会被限制在 3～3600 秒，`reconnect_delay` 为 1～300 秒，`stall_timeout` 为 10～600 秒；`dance_sensitivity` 为 `low`/`normal`/`high`，`dance_start_seconds` 为 2～60 秒，`dance_stop_seconds` 为 5～300 秒。FFmpeg 的路径优先级大致为：设置中指定 → 环境变量 `FFMPEG_PATH` → 程序目录 → PATH → WinGet / Chocolatey / Scoop 等常见位置。

## 项目结构

```text
HuyaRecorder/
├─ gui_entry.py                 图形界面入口
├─ cli_entry.py                 命令行入口
├─ huya_recorder/
│  ├─ huya.py                   页面解析、画质/线路构建、房间与签名查询
│  ├─ huya_wup.py               WUP 令牌请求/解析与 wsSecret 生成
│  ├─ dance.py                  低画质检测流、音频节拍 + 姿态/运动评分与状态机
│  ├─ mediapipe_env.py          MediaPipe 中文路径兼容（ASCII 目录联接）
│  ├─ recorder.py               FFmpeg 录制会话、分段、重连
│  ├─ manager.py                多房间调度、状态快照、持久化
│  ├─ config.py / models.py     配置与数据模型
│  ├─ naming.py                 命名模板与路径安全
│  ├─ cli.py                    命令行实现
│  └─ gui/                      Tkinter 深色界面（直播间/设置/日志/对话框）
├─ tests/                       单元测试（64 项）
├─ assets/                      应用图标
├─ docs/screenshots/            README 截图
└─ scripts/build.ps1            PyInstaller 打包脚本
```

## 构建与测试

```powershell
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests -v
.\scripts\build.ps1

# 如需把本机 ffmpeg.exe 一起打进发布目录：
.\scripts\build.ps1 -BundleFfmpeg
```

> 如果 Windows 提示禁止运行脚本，可改用 `powershell -ExecutionPolicy Bypass -File .\scripts\build.ps1`。

打包脚本会生成 `release\HuyaRecorder\`（含 `HuyaRecorder.exe`、`huya-recorder.exe`、README 和截图）以及 `release\HuyaRecorder-1.1.0-win64.zip`。1.1 版开始会把 numpy、MediaPipe 和 OpenCV 一并打包，因此可执行文件体积和构建时间都会明显增加。默认不内嵌 FFmpeg，以控制体积；可用 `-BundleFfmpeg` 或手动将 `ffmpeg.exe` 放入发布目录。

## 相对 BililiveRecorder 的改动

- 从参考工具仅借鉴了产品形态（房间列表、自动录播、配置持久化、按标题分段、托盘与开机自启），实现完全重写为 Python + Tkinter + FFmpeg，不依赖 .NET 运行时。
- 录制管线针对虎牙的 FLV/CDN 与防盗链机制重新设计：通过 WUP 获取并生成签名参数，自动线路排序（HTTPS 优先），断流自动重连并轮换线路。
- 内置 FFmpeg 自动检测，并把录制格式、分段大小/时长、代理、画质/线路选择等集中到图形化设置中。
- 增加了实时状态面板、日志查看器、搜索筛选、在线查询直播间、轮播录制开关等常用功能。
- 增加了“仅跳舞时录制”模式：用低画质检测流做音频节拍 + 姿态幅度/周期 + 身体动作门控判断，检测过程中不写盘，确认后才启动高画质录制。
- 提供命令行子命令和 JSON 输出，便于自动化。

## 验证情况

- 单元测试：64 项全部通过（解析、WUP 签名与回退、配置、命名、录制器、管理器、跳舞检测评分与状态机）。合成检测测试验证了“有节拍 + 周期性动作且髋部可见”时的高分、“有音乐但静止”的低分，以及“只有头肩/手臂、看不到髋腿”时不触发；真实直播画面无法用单元测试完全模拟。
- 图形界面：1.0 版本在 1180×760 与最小 1060×680 窗口下验证了直播间列表、设置、日志、添加直播间对话框；1.1 新增的“录制模式”组合框、设置页跳舞检测参数、保存逻辑和页面切换通过程序化检查，并用 PrintWindow 重新生成了当前版本的界面截图（`docs/screenshots`）。
- 真实录制：对正在直播的虎牙房间（房间 998）使用 WUP 签名 + 自动画质 + TX 线路连续录制 34 秒无断流，生成单个 FLV 文件（2,186,386 字节，ffprobe 时长 39.8 秒，H.264 2560×1440 + AAC），并验证了封面保存、停止与状态快照。
- 仅跳舞检测实测（75 秒 × 7 个直播间，低画质检测流）：
  - 正样本 880351（标题“全天热舞”）：检测为 dancing 102/107 行，评分均值 0.752、最高 0.924，证明真实跳舞时能稳定触发。
  - 149245（舞蹈区，但画面为半身近景）和 156935 未触发；仅头肩/手臂可见时当前版本会保守跳过。
  - 四个用户提供的直播间 154928、578542、673958、29102125 均为半身近景或游戏画面，采样期间没有检测到跳舞：dancing 行数均为 0。154928、29102125 全程 0 分；578542 均值 0.062、偶发峰值 0.859 但未持续满足开始条件；673958 测试时检测流连接率为 0%，没有可用的检测数据。
  - 开发过程中对 154928 的 240 秒观察曾出现唱歌/手势导致的误触发（178 行），因此最终版加入“髋部/腿部可见 + 躯干或腿部持续动作”门控，上述最终 75 秒结果均未再误触发。
- 仅跳舞端到端实测：以 `dance` 模式运行管理器监听 880351，约 5 秒确认后自动从低画质检测流切换到蓝光8M、TX/https 正式录制；录制 12 秒后手动停止，生成单个 FLV（ffprobe 时长 20.9 秒、约 14.0 MB、H.264 1920×1080 + AAC），事件顺序为 `recording_started → segment_started → segment_recorded → recording_stopped`。停止跳舞后自动结束录制的逻辑由管理器测试覆盖。
- 校准局限：四个用户直播间在测试时均为半身近景或游戏画面，只验证了“不误触发”；当前真实触发验证来自 880351 的全身舞蹈。纯头肩/手臂近景舞蹈不会自动触发，如需覆盖这类直播间，需要在后续版本引入更强的动作分类模型或人工标注样本重新训练。

## 注意事项

- 仅支持 Windows（使用 Tkinter、系统托盘和 Windows 注册表开机自启）。
- 录制依赖 FFmpeg；FFmpeg 需支持 FLV/TS/MKV 的流复制。
- 仅用于录制你有权录制的内容，请遵守虎牙平台规则与相关法律法规。
- 虎牙页面结构或签名算法可能变化；如遇无法解析/录制失败，请查看日志并在设置中调整代理、线路或画质，或更新代码。

## 许可证

本项目采用 [MIT License](LICENSE) 开源。
