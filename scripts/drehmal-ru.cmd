@echo off
rem Drehmal: APOTHEOSIS - russkiy perevod. Dvoynoy shchelchok: ustanovka ili obnovlenie.
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://github.com/v1adicke/drehmal-ru/releases/download/@TAG@/install.ps1 | iex"
echo.
pause
