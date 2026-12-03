# KBase 运维部署包

> 企业知识库智能客服 · 部署与运维交付物
> 更新：2026-09-15 ｜ 对应任务：任务 8（系统集成与联调）

本文件夹集中存放可直接用于**交付 / 上线**的部署资产。

---

## 一、文件清单

| 文件 | 用途 |
|---|---|
| `部署与运维手册_2026-09-15.md` | 完整说明：系统拓扑 / 环境要求 / 依赖安装 / 配置 / 数据初始化 / 启动 / 部署验证 / 运维 / 故障排查 / 安全加固 |
| `.env.example` | 环境配置模板 → 复制为 `backend/.env` 后修改 |
| `nginx.conf.example` | 生产 Nginx 反代配置（HTTPS + 前端静态 + API 反代 + SSE） |
| `start.bat` | Windows 一键启动（后端 8000 + 前端 5173） |
| `stop.bat` | Windows 停止服务（按端口结束进程） |
| `backup.bat` | 数据备份（app.db / kb_store.db / faiss.index / .env） |

---

## 二、快速开始（Windows）

1. **配置**：复制 `.env.example` → `backend\.env`，修改 `SECRET_KEY`、`DEFAULT_ADMIN_PASS`、模型路径（`BGE_*_PATH`）。
2. **改路径**：编辑 `start.bat` 顶部 `PY` / `NODE` 两行为本机实际路径。
3. **启动**：双击 `start.bat`（弹出两个控制台窗口）。
4. **访问**：等后端日志出现“检索模型预热完成”（约 20–60s）后，打开 <http://localhost:5173/>，登录 `admin / admin123`。
5. **验证**：`curl http://127.0.0.1:8000/health` → `{"code":0,...,"status":"up"}`。
6. **停止**：双击 `stop.bat`。

---

## 三、生产部署（Linux + Nginx）

```bash
# 1) 构建前端静态资源（产物：frontend/dist/）
cd frontend && npm run build

# 2) 后端生产态启动
APP_ENV=prod conda run -n KBase python -m uvicorn backend.main:app \
    --host 127.0.0.1 --port 8000 --workers 2

# 3) Nginx：参考本目录 nginx.conf.example（务必 proxy_buffering off）
```

后端常驻（systemd 示例）：

```ini
[Unit]
Description=KBase backend
After=network.target

[Service]
WorkingDirectory=/opt/KBase
Environment=APP_ENV=prod
ExecStart=/opt/miniconda/envs/KBase/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
Restart=always

[Install]
WantedBy=multi-user.target
```

---

## 四、上线前安全检查（逐条打勾）

- [ ] `SECRET_KEY` 改为 ≥32 字节随机串
- [ ] 默认管理员密码 `admin123` 改为强密码
- [ ] `APP_ENV=prod`（关闭 `/docs`）
- [ ] `CORS_ORIGINS` 收敛为实际前端域名
- [ ] `SUPPORT_HOTLINE` 配置真实客服热线
- [ ] 导入来源/许可证明确的敏感词基线词库（当前仅模板）
- [ ] 启用 HTTPS
- [ ] 配置定期备份（`backup.bat`）

---

## 五、三个易踩的坑

1. **依赖文件名是 `env/requirements.txt`**（不是 `requirements-dev.txt`，也不是旧的误拼写法）。
2. **反代必须 `proxy_buffering off`**，否则 SSE 流式问答会被缓冲。
3. **换机必改**：`start.bat` 的 `PY`/`NODE` 绝对路径、`.env` 的模型路径、数据库路径。

---

## 六、关联文档

- 详细步骤与故障排查：见本目录《部署与运维手册_2026-09-15.md》
- 需求文档：`PRD/企业知识库智能客服项目_PRD.md`
- 数据库设计：`数据库文档/数据库设计文档.md`
- 测试报告：`outputs/系统测试报告_全量108条_2026-09-10.md`
