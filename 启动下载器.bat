@echo off
chcp 65001 >nul
title BiliDownloader
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0sync-scripts\launch.ps1"
