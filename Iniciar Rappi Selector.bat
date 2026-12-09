@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Rappi Selector
echo Abriendo Rappi Selector... (no cierres esta ventana mientras lo uses)
py -3 run.py
if errorlevel 1 pause
