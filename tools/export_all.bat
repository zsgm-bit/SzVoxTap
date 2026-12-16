@echo off
rem Export Android APKs + Windows exe into dist\export_<timestamp>\
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0export_all.ps1" %*
if errorlevel 1 pause
