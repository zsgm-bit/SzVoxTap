@echo off
REM Build the szVoxTap desktop app with PyInstaller (run from repo root or tools/).
REM   tools\build_win_v*.bat          -> onedir  (dist\szVoxTap_v<tag>\)
REM   tools\build_win_v*.bat onefile  -> also builds single-file exe
setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\pyinstaller.exe" (
  echo [ERROR] PyInstaller not found in .venv
  echo   .venv\Scripts\pip install -i https://mirrors.aliyun.com/pypi/simple/ PyQt5 pyinstaller
  exit /b 1
)

for /f %%i in ('.venv\Scripts\python.exe -c "import datetime;print(datetime.datetime.now().strftime("%%Y%%m%%d%%H%%M%%S"))"') do set TAG=%%i
if "%TAG%"=="" (
  echo [ERROR] cannot get timestamp
  exit /b 1
)

set VOX_BUILD_TAG=%TAG%
echo Building onedir, tag = %TAG%
.venv\Scripts\pyinstaller.exe --noconfirm voxtap.spec
if errorlevel 1 exit /b 1

if /i "%~1"=="onefile" (
  set VOX_ONEFILE=1
  echo Building single-file exe
  .venv\Scripts\pyinstaller.exe --noconfirm voxtap.spec
  if errorlevel 1 exit /b 1
)

echo.
echo Done. Output in dist\:
dir /b dist
endlocal
