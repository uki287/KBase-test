# KBase · 企业知识库智能客服系统

> 把企业私有文档变成"会引用出处的智能客服" —— 基于 RAG（检索增强生成）的私有化知识库问答系统。

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![Vite](https://img.shields.io/badge/Vite-5-646CFF?logo=vite&logoColor=white)](https://vitejs.dev/)
[![FAISS](https://img.shields.io/badge/FAISS-CPU-0467DF)](https://github.com/facebookresearch/faiss)
[![License](https://img.shields.io/badge/License-Private-lightgrey)](#许可与说明)

---

## 目录

- [项目简介](#项目简介)
- [核心功能](#核心功能)
- [技术栈](#技术栈)
- [系统架构](#系统架构)
- [仓库结构](#仓库结构)
- [快速开始](#快速开始)
- [配置说明](#配置说明)
- [关键实现说明](#关键实现说明)
- [API 概览](#api-概览)
- [评测结果](#评测结果)
- [生产部署](#生产部署)
- [常见问题](#常见问题-faq)
- [文档索引](#文档索引)

---

## 项目简介

客户咨询是中小企业与电商卖家最高频的对外环节：问题重复度高、答案标准化强，但传统关键词客服答非所问，人工客服又培训周期长、成本高。

**KBase** 用 RAG 解决这个问题：把企业私有文档（`pdf / docx / md / txt`）解析、分块、向量化入库；用户提问时**先检索知识库，再让大模型基于检索结果作答**，并**逐条标注引用出处**，做到"专业 + 可溯源"。

- **产品形态**：B/S 架构、前后端分离，浏览器即用，无需安装客户端
- **部署形态**：单企业私有化部署，数据全部留在本机（SQLite + 本地 FAISS）
- **大模型**：BYOK（Bring Your Own Key），任何 OpenAI 兼容接口均可接入，不绑定厂商
- **默认账号**：`admin / admin123`（**生产环境务必修改**）

---

## 核心功能

| 模块 | 能力 |
|---|---|
| 📚 知识库管理 | 四格式解析（PDF / DOCX / MD / TXT）→ 清洗 → **父子分块** → 哈希去重 → BGE 向量化 → 写入 FAISS；支持条目编辑、删除、重建、失败重试 |
| 💬 智能问答 | 多轮上下文 → **向量 + BM25 双路召回 → RRF 融合 → BGE 精排 → 父子回带** → LLM 生成 → **SSE 流式输出** → 引用来源卡片可展开原文 |
| 🛡️ 拒答兜底 | 余弦 + 词法**双阈值**判定，低相关直接拒答并引导转人工；拒答文案、客服热线、入口开关均可在后台配置、**即时生效** |
| 🔐 敏感词过滤 | **双向过滤**：输入命中即拦截（`4001`）；输出命中自动脱敏并落库；词库支持增删改查、秒级生效、异常降级不阻断 |
| 🏢 多企业隔离 | 全链路 `enterprise_id` 透传，文档 / 会话 / 配置 / 审计按企业严格隔离 |
| 📊 数据统计 | 问答量、命中率、拒答率、满意度趋势；AI 解决率、高频问题 / 拒答问题 / 差评问题榜 |
| 🧾 操作审计 | 文档上传删除、知识块编辑、配置变更（含前后值）留痕；管理员按操作人 / 动作 / 时间筛选分页 |
| 👥 用户与权限 | `admin`（管理员）/ `cs`（客服）/ `customer`（终端客户）三角色，JWT 鉴权 |
| ⚙️ 配置中心 | 检索参数（Top-K / 阈值 / 分块）、LLM 模型档位、敏感词、转人工话术，全部可视化维护，改完即生效 |

---

## 技术栈

| 层次 | 选型 | 说明 |
|---|---|---|
| 前端 | **React 18 + Vite 5 + react-router-dom 6 + axios** | 纯手写 CSS（`ui.css`），零 UI 组件库，构建快、依赖少 |
| 后端 | **FastAPI 0.115 + Uvicorn** | 异步框架，自带 OpenAPI 文档与依赖注入 |
| 鉴权 | **JWT（python-jose）+ bcrypt（passlib）** | 无状态令牌 + 密码哈希 |
| 业务存储 | **SQLite**（原生 `sqlite3`，自封装访问层） | 单机零运维，私有化友好 |
| 向量模型 | **BGE `bge-base-zh-v1.5`**（本地） | 中文语义表征强，不依赖外部 API |
| 重排模型 | **BGE `bge-reranker-v2-m3`**（本地 CrossEncoder） | 精排提升 Top-K 质量 |
| 向量检索 | **FAISS**（`IndexFlatIP`，余弦相似度） | 单机高性能，无需额外服务 |
| 词法检索 | **自实现 BM25 + jieba 分词** | 弥补向量召回的精确匹配盲点 |
| 排序融合 | **RRF（Reciprocal Rank Fusion）** | 两路排名融合，避免分数尺度不一致 |
| 大模型 | **OpenAI 兼容 `/chat/completions`**（httpx 流式） | BYOK，可在配置中心切换模型 |
| 异步任务 | FastAPI `BackgroundTasks` + 任务状态表 | 解析 / 向量化异步化，不引入 Redis / Celery |

> 说明：检索链路为**自实现**（非 LangChain 编排），`langchain*` 仅在早期试验中使用。

---

## 系统架构

```
浏览器（React SPA）
   │  /api  （开发：Vite 代理；生产：Nginx 反代）
   ▼
API 服务层（FastAPI + Uvicorn）
   ├─ 路由：auth / kb / chat / config / stats / users / tasks / logs / debug
   └─ 中间件：CORS · JWT 鉴权 · 敏感词过滤 · 统一响应体
   ▼
RAG 算法层（scripts/rag + backend/core）
   ├─ Parser     文档解析（PyMuPDF / python-docx / 直读）
   ├─ Splitter   父子分块
   ├─ Embedder   BGE 向量化（单例加载）
   ├─ Retriever  FAISS ∥ BM25 → RRF 融合
   ├─ Reranker   BGE CrossEncoder 精排
   └─ Generator  外部 LLM 流式生成
   ▼
数据层：SQLite（app.db 业务 / kb_store.db 知识）· FAISS 索引 · 内存 BM25
```

**两条核心链路**

| 链路 | 阶段 |
|---|---|
| 离线建库（写） | 上传 → 校验 → 解析 → 父子分块 → BGE 向量化 → 写 FAISS + 词法索引 → 就绪 |
| 在线问答（读） | 双路召回（向量 ∥ BM25 → RRF）→ BGE 精排 → 父子回带 → 提示词组装 → LLM 生成 → 引用标注 → SSE 流式返回 |

---

## 仓库结构

```
KBase/
├── backend/                 后端服务
│   ├── main.py              应用入口（路由注册 / CORS / 健康检查）
│   ├── config.py            .env 读取与全局配置
│   ├── db.py                业务库访问层（含 upsert_config / audit）
│   ├── api/v1/              auth · kb · chat · config · stats · users · tasks · logs · debug
│   └── core/                鉴权 · 敏感词 · KB 服务 · LLM 服务 · RAG 服务
├── frontend/                前端 SPA（React + Vite）
│   └── src/
│       ├── pages/           Login · Chat · Kb · Config · Admin
│       ├── components/      AnswerBlock · SessionList · SourceRow
│       └── contexts/        SessionContext
├── scripts/
│   ├── parser/              解析 · 分块 · 入库（SQLiteStore）
│   ├── rag/                 bm25 · retriever · reranker · 评测
│   └── rebuild_kb.py        FAISS 全量重建
├── PRD/                     产品需求文档
├── UI-UX/                   UI/UX 设计规范与线框稿
├── 开发技术文档/             开发技术文档
├── 数据库文档/               数据库设计文档 + 校验脚本
├── 运维部署/                 部署手册 · .env 模板 · Nginx 模板 · 启停/备份脚本
├── 结项材料/                 项目说明 · AI 协作教程 · 语料与提示词包
├── start_all.bat            Windows 一键启动（后端 + 前端）
└── eval_full.py             全量评测脚本
```

> `data/`（数据库、FAISS 索引、原始语料）与 `outputs/`（评测产物）已被 `.gitignore` 排除，**克隆后需自行生成**。

---

## 快速开始

### 1. 环境要求

| 项 | 版本 / 说明 |
|---|---|
| Python | 3.10+（推荐 conda 环境，如 `conda create -n KBase python=3.10`） |
| Node.js | 18+（推荐 20 / 22） |
| 内存 | ≥ 8 GB（首次加载 BGE 模型约需 2–4 GB） |
| GPU | 可选；CPU 亦可运行（速度较慢） |

### 2. 安装依赖

```bash
# 后端（注意：依赖文件名拼写为 requestment.txt，不是 requirements.txt）
conda activate KBase
pip install -r env/requestment.txt

# 前端
cd frontend && npm install && cd ..
```

> 国内网络可追加 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。`torch` 已指定 CUDA 12.6 源，纯 CPU 机器请将 `requestment.txt` 中的 `+cu126` 版本改为 CPU 版本。

### 3. 准备模型

将两个 BGE 模型下载到本地，并在 `.env` 中指向实际路径：

```bash
# HuggingFace 模型名
BAAI/bge-base-zh-v1.5           # 向量模型
BAAI/bge-reranker-v2-m3         # 重排模型
```

### 4. 配置环境变量

```bash
cp 运维部署/.env.example backend/.env
# 编辑 backend/.env：至少修改 BGE_MODEL_PATH / BGE_RERANK_PATH / SECRET_KEY
```

### 5. 启动

**方式 A：Windows 一键启动**

```bat
:: 先修改 start_all.bat 顶部的 PY / NODE 为本机真实路径
start_all.bat
```

**方式 B：手动分别启动**

```bash
# 终端 1：后端（首次启动预热模型约 20–60s）
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000

# 终端 2：前端
cd frontend && npm run dev
```

### 6. 访问

| 项 | 地址 |
|---|---|
| 前端 | <http://localhost:5173/> |
| 后端健康检查 | <http://127.0.0.1:8000/health> → `{"code":0,"status":"up"}` |
| API 文档（仅 dev） | <http://127.0.0.1:8000/docs> |

登录：`admin / admin123`。首次使用请先到「知识库」上传文档，等待任务状态变为"就绪"，再到「配置中心 → 模型配置」填入自己的 API Base / Key / 模型名。

---

## 配置说明

配置文件读取顺序：`backend/.env` → 根目录 `.env` → 系统环境变量（同名以系统环境为准）。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `APP_ENV` | `dev` | `dev` 开放 `/docs`；`prod` 关闭 docs/redoc/openapi |
| `SECRET_KEY` | 开发占位值 | **生产必改**，≥32 字节随机串 |
| `JWT_EXPIRE_MIN` | `1440` | Token 有效期（分钟） |
| `CORS_ORIGINS` | `http://localhost:5173` | 允许的前端来源，逗号分隔，生产勿用 `*` |
| `SQLITE_PATH` | `data/app.db` | 业务库路径 |
| `KB_DB_PATH` | `data/kb_store.db` | 知识库路径 |
| `FAISS_PATH` | `data/faiss.index` | 向量索引文件路径 |
| `BGE_MODEL_PATH` | 作者本机路径 | **换机必改**，向量模型目录 |
| `BGE_RERANK_PATH` | 作者本机路径 | **换机必改**，重排模型目录 |
| `MAX_FILE_SIZE_MB` | `50` | 单文件上传上限 |
| `DEFAULT_ADMIN_USER` / `DEFAULT_ADMIN_PASS` | `admin` / `admin123` | 初始化管理员（生产必改密码） |
| `DEFAULT_ENTERPRISE` | `默认企业` | 初始化企业名 |
| `SUPPORT_HOTLINE` | 示例号码 | 客服热线兜底值；后台「客服与转人工」优先且即时生效 |
| `CHAT_HISTORY_ROUNDS` | `3` | 带入上下文的历史轮数 |
| `CHAT_HISTORY_MAX_CHARS` | `300` | 每轮历史截断字符数 |
| `LLM_MAX_TOKENS` | `0`（不限） | 仅对**非推理型**模型建议开启；推理型模型设上限会被思考 token 吃光导致正文为空 |

---

## 关键实现说明

**① 父子分块（parent / child）**
子块（约 512 字、重叠 64）用于精准检索，父块（约 1536 字）用于回带完整上下文。**只有 `clause/section` 级子块需要向量**，`parent` 块 `vector_id` 为空属正常，不是未向量化遗留。

**② 双路召回 + RRF 融合**
向量腿负责语义相似，BM25 腿负责关键词精确命中；两路排名用 RRF（k=60）融合，规避余弦分与 BM25 分量纲不一致的问题。拒答置信只取**向量腿 Top-1 余弦**，避免词法噪声抬高置信。

**③ 拒答双阈值**
精排分为两档阈值（`0.475 / 0.505`）：低于低阈值直接拒答；处于两阈值之间按弱相关处理；高于高阈值正常作答。阈值可在「配置中心 → 检索参数」调整。

**④ 敏感词双向过滤**
输入侧命中即拦截（错误码 `4001`），不进入检索与生成；输出侧对模型回复做脱敏后再推送，并记录命中词、方向、会话与操作人。词库读取带缓存，修改后秒级生效；词库异常时降级放行，不阻断主流程。

**⑤ 多企业隔离**
所有查询统一走 `current_ent(user)`，SQL 显式带 `WHERE enterprise_id=?`；跨企业资源 id 一律按"不存在"处理（不泄露存在性）；配置类接口同时返回"后台原始值"与"生效值"，避免前端把兜底值写回库。

**⑥ 流式输出**
后端以 `text/event-stream` 逐 token 推送，前端边收边渲染；**Nginx 反代必须设置 `proxy_buffering off`**，否则会被缓冲成"一次性返回"。

---

## API 概览

统一前缀 `/api`，统一响应体 `{"code":0,"msg":"ok","data":...}`；鉴权走 `Authorization: Bearer <token>`。共 **46 个路径 / 58 个操作**，完整定义见运行后的 `/openapi.json`。

| 分组 | 代表接口 |
|---|---|
| 认证 `auth` | `POST /api/login`、`POST /api/logout`、`POST /api/register`、`GET /api/me` |
| 知识库 `kb` | `POST /api/upload`、`GET /api/documents`、`GET/PUT/DELETE /api/{doc_id}`、`POST /api/{doc_id}/retry`、`GET/PUT /api/chunks/{chunk_id}` |
| 问答 `chat` | `POST /api/sessions`、`POST /api/sessions/{sid}/messages`（SSE）、`POST /api/feedback`、`GET /api/citations/{chunk_id}`、`POST /api/rewrite`（答案转客服话术） |
| 配置 `config` | `GET/PUT /api/retrieval`、`GET/POST/PUT/DELETE /api/llm`、`GET/POST/PUT/DELETE /api/sensitive`、`GET/PUT /api/support` |
| 统计 `stats` | `GET /api/overview`、`GET /api/trend`、`GET /api/qa`、`GET /api/hot-questions`、`GET /api/ops` |
| 审计 `logs` | `GET /api/audit`、`GET /api/audit/options`（仅管理员） |
| 用户 `users` | `GET/POST/PUT/DELETE /api/...`、`GET /api/roles`（仅管理员） |
| 任务 `tasks` | `GET /api/{task_id}`（解析/向量化进度） |

---

## 评测结果

> 数据来源：项目全量测试（108 条评测集），详见 `结项材料/01_项目说明文档.md`。

| 指标 | 目标 | 实测 | 判定 |
|---|---|---|---|
| 回答准确率 | ≥ 85% | **88.9%** | ✅ |
| 检索 Top-5 命中率 | ≥ 90% | **97.8%** | ✅ |
| 引用可溯源率 | 100% | **100%** | ✅ |
| 无关提问拒答正确率 | 100% | **100%**（18/18） | ✅ |
| 端到端响应 | ≤ 5s | P50 **2.80s** / P95 **7.10s** | 🟡 P50 达标，P95 超标 |

**关于 P95 的如实说明**：瓶颈不在本系统。检索段 P95 已优化至 **1.67s**（较初版 6.36s 下降 74%），剩余耗时来自所配置**外部大模型的生成首字延迟（TTFT ≈ 5.4s）**。达标路径：在「配置中心 → 模型配置」切换到**非推理、低延迟模型**，无需改代码。

---

## 生产部署

```bash
# 1) 构建前端静态资源 → frontend/dist/
cd frontend && npm run build

# 2) 后端生产态启动
APP_ENV=prod python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 2

# 3) Nginx 反代：参考 运维部署/nginx.conf.example（务必 proxy_buffering off）
```

Windows 下可直接使用 `运维部署/start.bat`、`stop.bat`、`backup.bat`；Linux 可用 systemd 常驻（示例见 `运维部署/README.md`）。

**上线前安全检查**

- [ ] `SECRET_KEY` 改为 ≥32 字节随机串
- [ ] 默认管理员密码 `admin123` 改为强密码
- [ ] `APP_ENV=prod`（关闭 `/docs`）
- [ ] `CORS_ORIGINS` 收敛为实际前端域名
- [ ] `SUPPORT_HOTLINE` 配置真实客服热线
- [ ] 导入来源 / 许可证明确的敏感词基线词库（仓库内仅为模板）
- [ ] 启用 HTTPS
- [ ] 配置定期备份

---

## 常见问题（FAQ）

**Q1：`pip install -r requirements.txt` 报找不到文件？**
依赖文件名是 `env/requestment.txt`（拼写如此，历史原因）。

**Q2：启动后问答"一次吐出全部内容"，没有逐字效果？**
Nginx 缺少 `proxy_buffering off;`，SSE 被缓冲了。开发态用 Vite 代理不受影响。

**Q3：上传文档后一直"处理中"或报 `vectorize_failed`？**
① 检查 `BGE_MODEL_PATH` 是否正确；② 检查 `data/` 目录可写；③ 若在受限环境（沙箱/容器）中启动后端，写 `data/faiss.index` 可能被拒绝，改用常规终端启动。

**Q4：换机器后起不来？**
三处必须改：`start_all.bat` 的 `PY` / `NODE` 绝对路径、`.env` 的 `BGE_*_PATH`、数据库/索引路径。

**Q5：知识库文档删了，但检索结果变差 / 索引越来越大？**
FAISS 是**追加**模式，删除文档不会移除已写入的向量，会留下孤儿向量。请执行 `python scripts/rebuild_kb.py` 全量重建（向量不持久化，需重新编码）。

**Q6：点"重试"后文档块数翻倍？**
旧版本缺陷，现已修复（重试前会先清空旧块）。若历史数据已翻倍，重建该文档即可。

**Q7：推理型模型回答正文为空？**
`LLM_MAX_TOKENS` 被思考 token 吃光了。保持默认 `0`（不限），或改用非推理模型。

---

## 文档索引

| 文档 | 路径 |
|---|---|
| 产品需求文档 | `PRD/企业知识库智能客服项目_PRD.md` |
| 开发技术文档 | `开发技术文档/开发技术文档.md` |
| 数据库设计 | `数据库文档/数据库设计文档.md` |
| UI/UX 设计规范 | `UI-UX/UI-UX设计规范.md` |
| 部署与运维手册 | `运维部署/部署与运维手册_2026-09-15.md` |
| 项目说明（全貌 / 指标） | `结项材料/01_项目说明文档.md` |
| RAG 语料库与提示词包 | `结项材料/03_RAG语料库与提示词包.md` |

---

## 许可与说明

本仓库为**课程 / 结项交付用途**的私有项目，未附带开源许可证，默认保留所有权利。如需引用或二次分发，请先联系作者。

仓库中不包含：`data/`（数据库、索引、原始语料）、`outputs/`（评测产物）、`node_modules/`、模型权重文件。这些需按上文步骤自行准备。
