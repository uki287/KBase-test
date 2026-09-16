@echo off
chcp 65001 >nul
REM ============================================================
REM  KBase 数据备份脚本
REM  备份对象：业务库 app.db / 知识库 kb_store.db / 向量索引 faiss.index / 配置 .env
REM  输出目录：KBase\backup\<时间戳>\
REM  注意：SQLite 建议停服后备份；在线备份请用  sqlite3 app.db ".backup bak.db"
REM ============================================================

set "ROOT=%~dp0.."
set "STAMP=%date:~0,4%%date:~5,2%%date:~8,2%_%time:~0,2%%time:~3,2%%time:~6,2%"
set "STAMP=%STAMP: =0%"
set "DEST=%ROOT%\backup\%STAMP%"

if not exist "%DEST%" mkdir "%DEST%"

echo 备份到: %DEST%
copy /Y "%ROOT%\data\app.db"      "%DEST%\" >nul
copy /Y "%ROOT%\data\kb_store.db" "%DEST%\" >nul
copy /Y "%ROOT%\data\faiss.index" "%DEST%\" >nul
if exist "%ROOT%\backend\.env" copy /Y "%ROOT%\backend\.env" "%DEST%\" >nul

echo.
echo 完成。文件列表：
dir /b "%DEST%"
pause
