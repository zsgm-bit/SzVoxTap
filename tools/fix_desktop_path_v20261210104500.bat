@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
set "SRC=C://dev//szvoxap"
set "OLD=C://Users//zunxin//Desktop//ngo-zx.tar-v2//软件开发//szVoxTap"

echo ================================================
echo   szVoxTap 路径归并
echo   唯一工作副本 : %SRC%
echo   桌面旧路径   : %OLD%
echo ================================================
echo.

if not exist "%SRC%\.git\HEAD" (
  echo [中止] %SRC% 不完整，找不到 .git\HEAD。
  goto :fail
)

if exist "%OLD%\" (
  echo [1/2] 删除桌面旧副本 ...
  rd /s /q "%OLD%" 2>nul
  if exist "%OLD%\" (
    echo [失败] 目录仍被占用，删除不掉。
    echo        请关闭资源管理器窗口 / 编辑器 / 终端，或重启后再运行本脚本。
    goto :fail
  )
) else (
  echo [1/2] 桌面旧副本已不存在，跳过。
)

echo [2/2] 建立目录联接 ...
mklink /J "%OLD%" "%SRC%" >nul
if errorlevel 1 (
  echo [失败] 创建目录联接失败。
  goto :fail
)

echo.
echo 完成：%OLD%
echo       现已指向 %SRC%
echo 之后从桌面路径和 %SRC% 打开的是同一份代码。
echo.
pause
exit /b 0

:fail
echo.
pause
exit /b 1
