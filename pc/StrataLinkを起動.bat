@echo off
chcp 65001 >nul
cd /d %~dp0
where python >nul 2>nul
if %errorlevel%==0 (
  python strata_link.py
) else (
  py -3 strata_link.py
)
pause
