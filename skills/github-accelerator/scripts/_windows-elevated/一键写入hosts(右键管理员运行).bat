@echo off
chcp 65001 >nul
echo ============================================
echo  github-accelerator: 写入 GitHub 加速 hosts
echo ============================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0apply-hosts.ps1"
echo.
echo 结果见 apply.log
type "%~dp0apply.log" 2>nul
echo.
pause
