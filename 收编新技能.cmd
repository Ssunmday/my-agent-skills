@echo off
chcp 65001 >nul
title Collect New Agent Skills
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\collect-new-skills.ps1"
echo.
pause