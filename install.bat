@echo off
chcp 65001 >nul
title Spec2Board 一键安装
cd /d "%~dp0"
python install.py
pause
