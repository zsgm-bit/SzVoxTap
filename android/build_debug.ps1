# build_debug.ps1 — 在本机 PowerShell 中运行（UTF-8 BOM）
$root = Resolve-Path (Join-Path $PSScriptRoot '..')
$flutter = 'C:\dev\flutter\bin\flutter.bat'

$env:JAVA_HOME         = 'C:\dev\jdk17\jdk-17.0.2'
$env:ANDROID_HOME      = 'C:\dev\android-sdk'
$env:ANDROID_SDK_ROOT  = 'C:\dev\android-sdk'
$env:Path              = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' +
                         [Environment]::GetEnvironmentVariable('Path','User')

Set-Location (Join-Path $PSScriptRoot '.')
Write-Output "cwd=$PWD"
Write-Output "pubspec=$(Test-Path 'pubspec.yaml')"
& $flutter build apk --debug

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
}
