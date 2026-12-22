# export_all.ps1 - 友好的一键导出脚本（Android APK + Windows exe）
#
# 用法（项目根目录任意位置执行均可）：
#   powershell -ExecutionPolicy Bypass -File tools\export_all.ps1
#   powershell -ExecutionPolicy Bypass -File tools\export_all.ps1 -DebugOnly
#   powershell -ExecutionPolicy Bypass -File tools\export_all.ps1 -ReleaseOnly
#   powershell -ExecutionPolicy Bypass -File tools\export_all.ps1 -SkipAndroid
#   powershell -ExecutionPolicy Bypass -File tools\export_all.ps1 -SkipWin
#   powershell -ExecutionPolicy Bypass -File tools\export_all.ps1 -OneDir
#
# 产物统一复制到 dist\export_<时间戳>\ 并生成 SHA256SUMS.txt。
# 文件名硬规则：所有安装包必须带语义版本号，如
#   szVoxTap_v0.7.3_20261222_160000_release_arm64-v8a.apk / szVoxTap_v0.7.3_20261222160000.exe
# 版本号来自 android\pubspec.yaml 与 win\voxtap_win\__init__.py，不手填。
# Android debug 包直接可装；release 包需要已配置签名（android\key.properties 或环境变量）。

param(
    [switch]$DebugOnly,
    [switch]$ReleaseOnly,
    [switch]$SkipAndroid,
    [switch]$SkipWin,
    [switch]$OneDir
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
# 安装包文件名时间戳同时注入 App 版本展示（0.7.x+code (yyyyMMdd_HHmmss)）
$env:VOX_BUILD_TAG = $stamp
$outDir = Join-Path $root ("dist\export_{0}" -f $stamp)
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

# 双端版本号：产物文件名必须带版本号
$appVersion = (Select-String -Path (Join-Path $root 'android\pubspec.yaml') -Pattern '^version:\s*([^+\s]+)' | Select-Object -First 1).Matches[0].Groups[1].Value
$winVersion = (Select-String -Path (Join-Path $root 'win\voxtap_win\__init__.py') -Pattern '__version__\s*=\s*["'']([^"'']+)' | Select-Object -First 1).Matches[0].Groups[1].Value
if (-not $appVersion -or -not $winVersion) {
    throw "无法读取版本号（android\pubspec.yaml / win\voxtap_win\__init__.py），已中止导出"
}
Write-Host ("版本: App {0} · Windows {1}" -f $appVersion, $winVersion)

$wantDebug = -not $ReleaseOnly
$wantRelease = -not $DebugOnly
$failures = New-Object System.Collections.Generic.List[string]
$exported = New-Object System.Collections.Generic.List[string]

function Copy-Artifact([string]$src, [string]$name) {
    if (-not (Test-Path $src)) {
        Write-Warning "缺少产物: $src"
        $script:failures.Add("缺少产物: $name")
        return
    }
    $dst = Join-Path $outDir $name
    Copy-Item -Force $src $dst
    $script:exported.Add($dst)
    $mb = [math]::Round((Get-Item $dst).Length / 1MB, 2)
    Write-Host ("  [OK] {0,-42} {1,6} MB" -f $name, $mb)
}

# ---------------------------------------------------------------- Android
if (-not $SkipAndroid) {
    Write-Host ""
    Write-Host "==== Android ===="
    if ($wantDebug) {
        Write-Host "-- 构建 debug APK（用于真机调试）..."
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'android\build_debug.ps1') -BuildTag $stamp
        if ($LASTEXITCODE -eq 0) {
            $name = "szVoxTap_v{0}_{1}_debug.apk" -f $appVersion, $stamp
            Copy-Artifact (Join-Path $root ("android\build\app\outputs\flutter-apk\{0}" -f $name)) $name
        } else {
            $failures.Add("Android debug 构建失败")
        }
    }
    if ($wantRelease) {
        Write-Host "-- 构建 release APK（按 ABI 拆分）..."
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'android\build_release.ps1') -BuildTag $stamp
        if ($LASTEXITCODE -eq 0) {
            $dir = Join-Path $root 'android\build\app\outputs\flutter-apk'
            foreach ($abi in @('arm64-v8a', 'armeabi-v7a', 'x86_64')) {
                $name = "szVoxTap_v{0}_{1}_{2}.apk" -f $appVersion, $stamp, $abi
                $src = Join-Path $dir $name
                if (Test-Path $src) {
                    Copy-Artifact $src $name
                }
            }
        } else {
            $failures.Add("Android release 构建失败（检查签名配置）")
        }
    }
}

# ---------------------------------------------------------------- Windows exe
if (-not $SkipWin) {
    Write-Host ""
    Write-Host "==== Windows exe ===="
    $pyi = Join-Path $root 'win\.venv\Scripts\pyinstaller.exe'
    if (-not (Test-Path $pyi)) {
        Write-Warning "未找到 win\.venv\Scripts\pyinstaller.exe"
        $failures.Add("缺少 Python 虚拟环境或 PyInstaller")
    } else {
        $tag = Get-Date -Format 'yyyyMMddHHmmss'
        $env:VOX_BUILD_TAG = $tag
        $onefile = if ($OneDir) { '0' } else { '1' }
        $env:VOX_ONEFILE = $onefile
        Push-Location (Join-Path $root 'win')
        try {
            & $pyi --noconfirm --clean voxtap.spec
            $code = $LASTEXITCODE
        } finally {
            Pop-Location
        }
        if ($code -eq 0) {
            $winName = "szVoxTap_v{0}_{1}" -f $winVersion, $tag
            if ($OneDir) {
                Write-Warning "OneDir 模式已生成 win\dist\$winName\，请手动分发整个目录"
                Copy-Artifact (Join-Path $root ("win\dist\{0}\{0}.exe" -f $winName)) ("{0}.exe" -f $winName)
            } else {
                $src = Join-Path $root ("win\dist\{0}.exe" -f $winName)
                Copy-Artifact $src ("{0}.exe" -f $winName)
            }
        } else {
            $failures.Add("Windows exe 构建失败")
        }
    }
}

# ---------------------------------------------------------------- 校验清单
$sumFile = Join-Path $outDir 'SHA256SUMS.txt'
$lines = @()
foreach ($f in $exported) {
    $hash = (Get-FileHash -Algorithm SHA256 -Path $f).Hash.ToLower()
    $lines += ("{0}  {1}" -f $hash, (Split-Path -Leaf $f))
}
if ($lines.Count -gt 0) {
    Set-Content -Path $sumFile -Value $lines -Encoding UTF8
}

Write-Host ""
Write-Host "==== 导出结果 ===="
Write-Host "目录: $outDir"
if ($lines.Count -gt 0) {
    $lines | ForEach-Object { Write-Host "  $_" }
}
if ($failures.Count -gt 0) {
    Write-Host ""
    Write-Host "存在失败项:"
    $failures | ForEach-Object { Write-Host "  - $_" }
    exit 1
}
Write-Host ""
Write-Host "全部导出成功。"
exit 0
