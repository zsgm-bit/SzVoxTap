# build_release.ps1 - release APKs split per ABI (each package stays under 30 MB)
# -BuildTag 用于界面显示的构建时间戳（export_all 传入与导出包文件名一致的值）
param([string]$BuildTag = '')
$root = Resolve-Path (Join-Path $PSScriptRoot '..')
$flutter = 'C:\dev\flutter\bin\flutter.bat'
if (-not (Test-Path $flutter)) { $flutter = 'flutter' }

$jdk = @('C:\dev\jdk17\jdk-17.0.2', $env:JAVA_HOME, 'C:\Program Files\Java\jdk-21') |
    Where-Object { $_ -and (Test-Path (Join-Path $_ 'bin\java.exe')) } |
    Select-Object -First 1
if ($jdk) { $env:JAVA_HOME = $jdk }

$sdk = 'C:\dev\android-sdk'
if (-not (Test-Path $sdk)) { $sdk = $env:ANDROID_HOME }
if (-not $sdk) { $sdk = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
$env:ANDROID_HOME = $sdk
$env:ANDROID_SDK_ROOT = $sdk
if (-not $env:PUB_HOSTED_URL) { $env:PUB_HOSTED_URL = 'https://pub.flutter-io.cn' }
if (-not $env:FLUTTER_STORAGE_BASE_URL) { $env:FLUTTER_STORAGE_BASE_URL = 'https://storage.flutter-io.cn' }
$env:Path = (Join-Path $sdk 'platform-tools') + ';' +
            [Environment]::GetEnvironmentVariable('Path','Machine') + ';' +
            [Environment]::GetEnvironmentVariable('Path','User')

Set-Location (Join-Path $PSScriptRoot '.')
Write-Output "cwd=$PWD"
Write-Output "pubspec=$(Test-Path 'pubspec.yaml')"
# 构建时间戳注入界面显示（0.7.x+code (tag)），与导出包文件名一致
$buildTag = $BuildTag
if (-not $buildTag) { $buildTag = $env:VOX_BUILD_TAG }
if (-not $buildTag) { $buildTag = Get-Date -Format 'yyyyMMddHHmmss' }
Write-Output "buildTag=$buildTag"
# 构建前清掉上一次的原始产物，避免旧版本 APK 被误当成本次产物贴上新版本号
$dir = Join-Path $root 'android\build\app\outputs\flutter-apk'
if (Test-Path $dir) {
    foreach ($f in (Get-ChildItem $dir -Filter 'app-*.apk' -ErrorAction SilentlyContinue)) {
        Remove-Item -LiteralPath $f.FullName -Force
    }
}
& $flutter build apk --release --split-per-abi --dart-define=VOX_BUILD_TAG=$buildTag

if ($LASTEXITCODE -eq 0) {
    # 产物文件名必须带版本号：app-*.apk 复制为 szVoxTap_v<version>_<tag>_<abi>.apk
    $py = Join-Path $root 'win\.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) { $py = 'python' }
    & $py (Join-Path $root 'android\tools\package_apk.py') --tag $buildTag
    if ($LASTEXITCODE -ne 0) {
        Write-Output "FAILED: APK 版本化命名失败（产物文件名必须带版本号）"
        exit 1
    }
    Write-Output ""
    Write-Output "==== OK ===="
    $apks = Get-ChildItem $dir -Filter 'szVoxTap_v*.apk' -ErrorAction SilentlyContinue | Sort-Object Name
    foreach ($apk in $apks) {
        $mb = [math]::Round($apk.Length / 1MB, 2)
        Write-Output ("{0,-46} {1,6} MB  {2}" -f $apk.Name, $mb, $apk.FullName)
        if ($apk.Length -gt 30MB) {
            Write-Output ("WARNING: {0} exceeds 30 MiB" -f $apk.Name)
        }
    }
} else {
    Write-Output "FAILED exit=$LASTEXITCODE"
    exit 1
}
