@echo off
chcp 65001 >nul
cd /d "%~dp0"
py -3 -X utf8 pruebas\probar_app.py
py -3 -X utf8 pruebas\probar_pantalla.py
py -3 -X utf8 pruebas\probar_configuracion.py
pause
