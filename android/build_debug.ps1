# build_debug.ps1 - debug APK for on-device debugging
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

# 环境变量兜底来自动探测 JDK / Android SDK
if (-not $env:JAVA_HOME) { $env:JAVA_HOME = 'C:\Program Files\Java\jdk-21' }
if (-not $env:PUB_HOSTED_URL) { $env:PUB_HOSTED_URL = 'https://pub.flutter-io.cn' }
if (-not $env:FLUTTER_STORAGE_BASE_URL) { $env:FLUTTER_STORAGE_BASE_URL = 'https://storage.flutter-io.cn' }
Set-Location (Join-Path $PSScriptRoot '.')
Write-Output "cwd=$PWD"
Write-Output "pubspec=$(Test-Path 'pubspec.yaml')"
# 构建时间戳注入界面显示（0.6.0+2 (tag)），与导出包文件名一致
$buildTag = $BuildTag
if (-not $buildTag) { $buildTag = $env:VOX_BUILD_TAG }
if (-not $buildTag) { $buildTag = Get-Date -Format 'yyyyMMddHHmmss' }
Write-Output "buildTag=$buildTag"
& $flutter build apk --debug --dart-define=VOX_BUILD_TAG=$buildTag

if ($LASTEXITCODE -eq 0) {
    $apk = Join-Path $root 'android\build\app\outputs\flutter-apk\app-debug.apk'
    if (Test-Path $apk) {
        Write-Output ""
        Write-Output "==== OK ===="
        Write-Output "APK : $apk"
        Write-Output "Size: $([math]::Round((Get-Item $apk).Length/1MB, 2)) MB"
    }
} else {
    Write-Output "FAILED exit=$LASTEXITCODE"
    exit 1
}
