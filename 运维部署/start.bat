@echo off
chcp 65001 >nul
setlocal
REM ============================================================
REM  KBase 一键启动（后端 8000 + 前端 5173）
REM  本脚本位于 运维部署\ 下，会自动回到项目根 KBase
REM  使用前：把下面 PY / NODE 改为本机实际路径
REM ============================================================

set "PY=C:\Users\uki\.conda\envs\KBase\python.exe"
set "NODE=C:\Users\uki\.workbuddy\binaries\node\versions\22.22.2\node.exe"

set "ROOT=%~dp0.."
cd /d "%ROOT%"

if not exist "%PY%"   ( echo [ERROR] python not found: %PY%   & pause & exit /b 1 )
if not exist "%NODE%" ( echo [ERROR] node not found:   %NODE% & pause & exit /b 1 )

echo ============================================
echo   Starting KBase ...
echo   root: %ROOT%
echo ============================================
echo.

echo [1/2] backend  -^> http://127.0.0.1:8000
start "KBase-backend" cmd /k "cd /d %ROOT% && %PY% -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"

timeout /t 3 /nobreak >nul

echo [2/2] frontend -^> http://localhost:5173
start "KBase-frontend" cmd /k "cd /d %ROOT%\frontend && %NODE% node_modules/vite/bin/vite.js --host --port 5173"

echo.
echo   后端需约 20-60 秒预热模型，完成后访问：http://localhost:5173/
echo   登录：admin / admin123（生产请在 .env 修改）
echo   停止：运行 stop.bat（或直接关闭两个控制台窗口）
echo.
pause
