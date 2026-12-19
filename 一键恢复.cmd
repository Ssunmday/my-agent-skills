@echo off
chcp 65001 >nul
title Restore Agent Skills
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup-agent-skills.ps1"
echo.
pause
