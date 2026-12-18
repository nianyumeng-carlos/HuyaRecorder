param(
    [switch]$BundleFfmpeg
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Version = "1.2.0"
$ReleaseName = "HuyaRecorder-$Version-win64"
$ReleaseDir = Join-Path $Root "release\HuyaRecorder"
$ZipPath = Join-Path $Root "release\$ReleaseName.zip"

Push-Location $Root
try {
    Write-Host "==> 检查构建依赖" -ForegroundColor Cyan
    python -c "import PyInstaller, PIL, pystray, numpy, mediapipe, requests, streamlink, yt_dlp, xhshow" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "缺少构建依赖，请先运行：python -m pip install -r requirements-build.txt"
    }

    Write-Host "==> 构建图形界面 HuyaRecorder.exe" -ForegroundColor Cyan
    python -m PyInstaller --noconfirm --clean --onefile --windowed `
        --name HuyaRecorder `
        --runtime-tmpdir "C:\Users\Public\HuyaRecorder\runtime" `
        --icon "assets\icon.ico" `
        --add-data "assets\icon.ico;assets" `
        --add-data "assets\icon.png;assets" `
        --hidden-import pystray `
        --hidden-import pystray._win32 `
        --collect-all streamlink `
        --collect-all yt_dlp `
        --collect-all xhshow `
        --collect-data mediapipe `
        --collect-binaries mediapipe `
        --collect-submodules mediapipe.python.solutions `
        --exclude-module jax `
        --exclude-module jaxlib `
        --exclude-module scipy `
        --exclude-module pandas `
        --exclude-module tensorflow `
        --exclude-module torch `
        --exclude-module sklearn `
        --collect-all cv2 `
        "gui_entry.py"
    if ($LASTEXITCODE -ne 0) { throw "GUI 构建失败（退出码 $LASTEXITCODE）" }

    Write-Host "==> 构建命令行 huya-recorder.exe" -ForegroundColor Cyan
    python -m PyInstaller --noconfirm --clean --onefile --console `
        --name huya-recorder `
        --runtime-tmpdir "C:\Users\Public\HuyaRecorder\runtime" `
        --icon "assets\icon.ico" `
        --collect-all streamlink `
        --collect-all yt_dlp `
        --collect-all xhshow `
        --collect-data mediapipe `
        --collect-binaries mediapipe `
        --collect-submodules mediapipe.python.solutions `
        --exclude-module jax `
        --exclude-module jaxlib `
        --exclude-module scipy `
        --exclude-module pandas `
        --exclude-module tensorflow `
        --exclude-module torch `
        --exclude-module sklearn `
        --collect-all cv2 `
        "cli_entry.py"
    if ($LASTEXITCODE -ne 0) { throw "CLI 构建失败（退出码 $LASTEXITCODE）" }

    Write-Host "==> 组装发布目录" -ForegroundColor Cyan
    if (Test-Path -LiteralPath $ReleaseDir) {
        Remove-Item -LiteralPath $ReleaseDir -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
    Copy-Item -LiteralPath "dist\HuyaRecorder.exe" -Destination $ReleaseDir
    Copy-Item -LiteralPath "dist\huya-recorder.exe" -Destination $ReleaseDir
    Copy-Item -LiteralPath "README.md" -Destination $ReleaseDir
    Copy-Item -LiteralPath "LICENSE" -Destination $ReleaseDir
    Copy-Item -LiteralPath "docs" -Destination $ReleaseDir -Recurse
    New-Item -ItemType Directory -Force -Path (Join-Path $ReleaseDir "logs") | Out-Null

    if ($BundleFfmpeg) {
        $ffmpeg = python -c "from huya_recorder.ffmpeg_utils import find_ffmpeg; print(find_ffmpeg() or '')"
        $ffmpeg = ($ffmpeg | Out-String).Trim()
        if (-not $ffmpeg -or -not (Test-Path -LiteralPath $ffmpeg)) {
            throw "未找到 FFmpeg，无法使用 -BundleFfmpeg。"
        }
        Copy-Item -LiteralPath $ffmpeg -Destination (Join-Path $ReleaseDir "ffmpeg.exe")
        Write-Host "已附带 FFmpeg：$ffmpeg"
    }

    if (Test-Path -LiteralPath $ZipPath) {
        Remove-Item -LiteralPath $ZipPath -Force
    }
    Compress-Archive -Path $ReleaseDir -DestinationPath $ZipPath -CompressionLevel Optimal
    Write-Host "==> 构建完成" -ForegroundColor Green
    Write-Host "发布目录：$ReleaseDir"
    Write-Host "压缩包：$ZipPath"
}
finally {
    Pop-Location
}
