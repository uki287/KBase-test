@echo off
chcp 65001 >nul
setlocal
REM ============================================================
REM  KBase - start backend(8000) + frontend(5173) in 2 windows
REM  Usage: double-click start_all.bat
REM  NOTE: if startup fails with "page file too small" (WinError 1455),
REM        close some memory-heavy apps or enable the Windows page file.
REM ============================================================

set "PY=C:\Users\uki\.conda\envs\KBase\python.exe"
set "NODE=C:\Users\uki\.workbuddy\binaries\node\versions\22.22.2\node.exe"
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"

echo ============================================
echo   Starting KBase ...
echo   root: %ROOT%
echo ============================================
echo.

if not exist "%PY%" (
  echo [ERROR] python not found: "%PY%"
  pause
  exit /b 1
)
if not exist "%NODE%" (
  echo [ERROR] node not found: "%NODE%"
  pause
  exit /b 1
)

echo [1/2] backend  -^> http://127.0.0.1:8000
start "KBase-backend" cmd /k "cd /d %ROOT% && %PY% -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"

timeout /t 3 /nobreak >nul

echo [2/2] frontend -^> http://localhost:5173
start "KBase-frontend" cmd /k "cd /d %ROOT%\frontend && %NODE% node_modules/vite/bin/vite.js --host --port 5173"

echo.
echo   Backend needs ~20-60s to preload models.
echo   Then open:  http://localhost:5173/
echo   Login:      admin / admin123
echo.
echo   To stop: close the two console windows.
echo ============================================
pause
