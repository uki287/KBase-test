# KBase · 企业知识库智能客服系统

## 一、项目简介

客户咨询是中小企业与电商卖家最高频的对外环节：问题重复度高、答案标准化强，但传统关键词客服答非所问，人工客服又培训周期长、成本高。

KBase 用 RAG 解决这个问题：把企业私有文档（pdf / docx / md / txt）解析、分块、向量化入库；用户提问时先检索知识库，再让大模型基于检索结果作答，并逐条标注引用出处，做到"专业 + 可溯源"。

---

## 二、这个项目是怎么做的

整体是「前端 SPA → 后端 API → RAG 算法层 → 数据层」四层，前后端分离，单机私有化部署，数据不出本机。

```
浏览器(React+Vite) ──/api──> FastAPI ──> RAG 链路 ──> SQLite + FAISS
```

**① 离线建库（写）**
上传 → 解析 → **父子分块**（子块约 512 字用于精准检索，父块约 1536 字用于回带完整上下文）→ BGE 向量化 → 写入 FAISS 向量索引 + BM25 词法索引。

**② 在线问答（读）**
提问 → 向量检索 ∥ BM25 **双路召回** → **RRF 融合** → BGE CrossEncoder **精排** → 组装提示词（带多轮历史）→ 外部大模型生成 → **SSE 流式输出** → 引用来源卡片可点开原文。
相关度不足时走**拒答**，不硬编答案，并引导转人工。

**③ 安全与治理**
输入侧敏感词命中即拦截，输出侧自动脱敏并落库；文档 / 会话 / 配置 / 审计按 `enterprise_id` 严格隔离；关键操作全部留痕。检索阈值、模型档位、拒答文案、客服热线都在「配置中心」后台可配，改完即时生效、无需重启。

---

## 三、核心内容是什么

| # | 核心能力 | 一句话说明 |
|---|---|---|
| 1 | **可溯源的 RAG 问答** | 基于检索结果生成，每个答案带编号引用，可展开核对原文 |
| 2 | **父子分块** | 小块负责"找得准"，大块负责"读得懂" |
| 3 | **混合检索 + 精排** | FAISS 语义 ∥ BM25 关键词 → RRF 融合 → BGE 精排，兼顾语义与精确匹配 |
| 4 | **拒答兜底** | 双阈值判定，宁可拒答也不胡编，并引导转人工 |
| 5 | **敏感词双向过滤** | 输入拦截 + 输出脱敏 + 命中落库，词库异常时降级放行不阻断 |
| 6 | **多企业隔离** | 全链路企业 id 透传，跨企业资源一律按"不存在"处理 |
| 7 | **后台可配（BYOK）** | 大模型、检索参数、词库、客服话术零改码切换，不绑定厂商 |

**技术栈一句话**：React 18 + Vite 5 · FastAPI + Uvicorn · 原生 SQLite · BGE（bge-base-zh-v1.5 / bge-reranker-v2-m3）· FAISS · 自实现 BM25 + jieba · JWT · httpx SSE · OpenAI 兼容大模型。检索链路为自实现（非 LangChain 编排），前端纯手写 CSS、无 UI 组件库。

---

## 四、启动命令

### 4.1 最简路径（依赖已装好）

```bash
# 后端（工作目录 = 项目根）
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000

# 前端（另开一个终端）
cd frontend && npm run dev
```

打开 http://localhost:5173 ，登录 `admin / admin123`（生产环境务必修改）。**后端约需 20–60 秒预热 BGE 模型**，终端日志出现 `[startup] 检索模型预热完成` 后问答才可用。

### 4.2 从零开始（首次部署）

```bash
# 1) 环境：Python 3.10 + Node 18+
conda create -n KBase python=3.10 -y && conda activate KBase

# 2) 依赖（工作目录 = 项目根）
pip install -r env/requirements.txt
cd frontend && npm install && cd ..

# 3) 配置：至少改 BGE_MODEL_PATH / BGE_RERANK_PATH / SECRET_KEY
cp 运维部署/.env.example backend/.env

# 4) 准备知识库（二选一，缺库时问答会返回 3002「知识库未就绪」）
#    ① 迁移现成库：把 data/kb_store.db 与 data/faiss.index 放进 data/
#    ② 重新建库：解析 data/corpus + data/corpus_format + data/uploads 并向量化（耗时较长）
python scripts/rebuild_kb.py --model-path "<BGE 权重目录>"   # 省略则用环境变量 BGE_MODEL_PATH

# 5) 启动：同 4.1
```

### 4.3 Windows 一键启动

- 双击项目根 `start_all.bat`：两个窗口分别启动后端 `8000` 与前端 `5173`。
- **首次使用需把脚本顶部的 `PY` / `NODE` 改成本机实际路径**（默认指向作者机器）。
- 停止：运行 `运维部署\stop.bat`（按端口结束进程），或直接关闭两个控制台窗口。
- `运维部署\` 下另有 `start.bat`（等价启动脚本）与 `backup.bat`（备份）。

### 4.4 自检与常用命令

```bash
curl http://127.0.0.1:8000/health     # {"code":0,"message":"ok","data":{"status":"up"}}
```

| 用途 | 命令 |
|---|---|
| 后端（开发热重载） | `python -m uvicorn backend.main:app --reload --port 8000` |
| 接口文档（仅 `APP_ENV=dev`） | http://127.0.0.1:8000/docs |
| 前端生产构建 | `cd frontend && npm run build`（产物在 `frontend/dist/`，`npm run preview` 可本地预览） |
| 回归测试 | `python -m pytest -q`；未装 pytest 时用 `python -m unittest discover -s tests -t .` |

### 4.5 启动失败排查

| 现象 | 原因 / 处理 |
|---|---|
| `WinError 1455 page file too small` | 内存不足以加载 BGE 模型：关闭占内存程序，或调大 Windows 虚拟内存 |
| 前端 5173 打不开 | 端口被占用，或未执行 `npm install`（缺 `node_modules`） |
| 后端 8000 起不来 | 端口被占用：先运行 `运维部署\stop.bat` 再重试 |
| 问答报 3002 | 知识库未就绪：缺 `data/kb_store.db` / `data/faiss.index`，见 4.2 第 4 步 |
| 大模型调用失败 | 配置中心 → 模型配置 未填齐 `api_base` / `api_key` / `model_name` |

---

## 五、效果与现状（如实说明）

回答准确率 **88.9%**、检索 Top-5 命中率 **97.8%**、引用可溯源率 **100%**、无关提问拒答正确率 **100%**。

端到端 P50 **2.80s** / P95 **7.10s**：检索段仅 1.67s，剩余耗时来自所配置外部大模型的生成首字延迟（TTFT ≈ 5.4s），在配置中心换用低延迟模型即可达标，无需改代码。
