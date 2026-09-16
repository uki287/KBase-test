@echo off
chcp 65001 >nul
REM ============================================================
REM  KBase 停止脚本（结束 8000 / 5173 端口监听进程）
REM  Windows 下通过 netstat 找到 LISTENING 进程 PID 后 taskkill
REM ============================================================
echo Stopping KBase services ...

for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":8000 .*LISTENING"') do (
    echo   kill backend  PID=%%p
    taskkill /PID %%p /F >nul 2>nul
)
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":5173 .*LISTENING"') do (
    echo   kill frontend PID=%%p
    taskkill /PID %%p /F >nul 2>nul
)

echo Done.
pause
