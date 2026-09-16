# -*- coding: utf-8 -*-
"""
依据《企业知识库智能客服项目任务书 V1.0.0》第四章"项目任务分解"（任务 1-10）
生成《企业知识库智能客服项目 · 任务流程 V1.0.0》Word 文档。

设计要点：
1. 每个任务统一展开为「目标 → 前置条件 → 输入 → 工作步骤 → 交付物 → 验收标准 → 风险与对策」
2. 工期口径：1 名全栈开发者 + AI 辅助编码，单位「人日」
3. 全文使用 python-docx 构建，中文字体显式写入 w:eastAsia，避免 Word 里中文回退成默认字体
"""

import os
from docx import Document
from docx.shared import Pt, RGBColor, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

OUT_DIR = r"E:\workbuddy-space\KBase\outputs"
OUT_FILE = os.path.join(OUT_DIR, "企业知识库智能客服项目_任务流程V1.0.0.docx")

FONT_ZH = "宋体"
FONT_ZH_TITLE = "微软雅黑"
FONT_EN = "Times New Roman"

C_HEAD = "1F4E79"    # 一级标题颜色：深蓝
C_ACCENT = "2E75B6"  # 强调色
C_TABLE_HEAD = "DCE6F1"  # 表头底色


# ----------------------------- 基础工具函数 -----------------------------
def set_run_font(run, size=10.5, bold=False, zh=FONT_ZH, color=None):
    """统一设置 run 的中英文字体（中文字体必须写 eastAsia，否则 Word 可能显示异常）"""
    f = run.font
    f.size = Pt(size)
    f.bold = bold
    f.name = FONT_EN
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:eastAsia"), zh)
    rfonts.set(qn("w:ascii"), FONT_EN)
    rfonts.set(qn("w:hAnsi"), FONT_EN)
    if color:
        f.color.rgb = RGBColor.from_string(color)


def set_cell_shading(cell, hex_color):
    """给单元格填充底色"""
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcpr.append(shd)


def para(doc, text, size=10.5, bold=False, zh=FONT_ZH, color=None,
         align=None, space_after=4, indent=0):
    """写入一个普通段落"""
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    pf = p.paragraph_format
    pf.space_after = Pt(space_after)
    pf.line_spacing = 1.4
    if indent:
        pf.left_indent = Cm(indent)
    run = p.add_run(text)
    set_run_font(run, size=size, bold=bold, zh=zh, color=color)
    return p


def rich_para(doc, segments, size=10.5, space_after=4, indent=0):
    """写入包含多种样式的段落。segments: [(文本, 是否加粗, 颜色 or None), ...]"""
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_after = Pt(space_after)
    pf.line_spacing = 1.4
    if indent:
        pf.left_indent = Cm(indent)
    for seg in segments:
        text, bold = seg[0], seg[1]
        color = seg[2] if len(seg) > 2 else None
        run = p.add_run(text)
        set_run_font(run, size=size, bold=bold, color=color)
    return p


def h1(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(14)
    p.paragraph_format.space_after = Pt(6)
    run = p.add_run(text)
    set_run_font(run, size=15, bold=True, zh=FONT_ZH_TITLE, color=C_HEAD)


def h2(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run(text)
    set_run_font(run, size=12.5, bold=True, zh=FONT_ZH_TITLE, color=C_ACCENT)


def h3(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(3)
    run = p.add_run(text)
    set_run_font(run, size=11.5, bold=True, zh=FONT_ZH_TITLE, color="333333")


def bullet(doc, text, level=0, size=10.5):
    """无序列表项，level=0 用 ·，level=1 用 -"""
    mark = "· " if level == 0 else "- "
    return para(doc, mark + text, size=size, indent=0.6 + level * 0.6, space_after=2)


def numbered(doc, idx, text, size=10.5):
    """有序列表项（手动编号，避免依赖 Word 内置列表样式）"""
    return para(doc, "%d) %s" % (idx, text), size=size, indent=0.6, space_after=2)


def make_table(doc, headers, rows, widths=None, size=9.5, head_size=9.5):
    """创建统一风格的表格：表头底色 + 表体 9.5pt"""
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.autofit = False

    hdr = table.rows[0].cells
    for i, htext in enumerate(headers):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.line_spacing = 1.15
        run = p.add_run(htext)
        set_run_font(run, size=head_size, bold=True, zh=FONT_ZH_TITLE)
        set_cell_shading(hdr[i], C_TABLE_HEAD)

    for row in rows:
        cells = table.add_row().cells
        for i, val in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.line_spacing = 1.15
            run = p.add_run(str(val))
            set_run_font(run, size=size, zh=FONT_ZH)

    if widths:
        for r in table.rows:
            for i, w in enumerate(widths):
                r.cells[i].width = Cm(w)
    return table


# ----------------------------- 内容数据 -----------------------------
PHASES = [
    ("0", "阶段零 · 环境与资源准备", "0", "环境与账号准备", "可运行环境、密钥、模型权重", "1", "无"),
    ("A", "A 设计与准备", "1", "需求分析与系统设计", "PRD、架构设计图、数据库设计", "3", "0"),
    ("B", "B 数据与算法基线", "2", "测试语料与评测集构建", "语料清洗代码、测试问答集、评测方案", "3", "1"),
    ("B", "B 数据与算法基线", "3", "文档解析与向量化入库开发", "解析分块代码、入库脚本、去重与增量更新", "4", "2"),
    ("B", "B 数据与算法基线", "4", "RAG 检索问答链路开发", "检索问答代码、提示词模板库、引用溯源", "5", "3"),
    ("C", "C 产品实现", "5", "WebApp 需求分析与原型设计", "UI/UX 设计文档、交互原型图", "2", "1"),
    ("C", "C 产品实现", "6", "后端 API 服务开发", "FastAPI 服务代码、API 文档", "5", "3、4、5"),
    ("C", "C 产品实现", "7", "前端 Web 界面开发", "React 前端代码、对话与管理组件", "6", "5、接口契约"),
    ("D", "D 集成验证", "8", "系统集成与联调", "完整 WebApp 系统、部署文档", "3", "6、7"),
    ("D", "D 集成验证", "9", "系统测试与优化", "测试报告、评测记录、性能优化版本", "4", "8"),
    ("E", "E 交付结项", "10", "文档编写与项目答辩", "项目文档、演示 PPT、AI 协作教程", "3", "9"),
]

ENV_ROWS = [
    ("运行时", "Python 3.12+（venv 虚拟环境）", "后端与算法实现", "与本机其它项目隔离，避免依赖冲突"),
    ("运行时", "Node.js 18+ / npm", "React 前端构建", "建议配置国内镜像加速"),
    ("大模型", "LLM API Key（OpenAI 兼容接口，国内直连）", "查询重写与回答生成", "DeepSeek / 通义 / 智谱等可替换"),
    ("向量模型", "BGE 中文向量模型（hf-mirror 下载）", "文档分块文本向量化", "CPU 可跑；显存不足选 base / small"),
    ("依赖包", "langchain、faiss-cpu、sentence-transformers、python-docx、PyPDF2、fastapi、uvicorn", "全链路开发", "锁定版本号写入 requirements.txt"),
    ("工程协作", "Git 仓库 + 分支规范（main / dev / feature-*）", "版本管理与回溯", "每个任务一个 feature 分支"),
]

TASKS = [
    {
        "no": 1,
        "name": "需求分析与系统设计",
        "days": 3,
        "goal": "冻结需求范围与技术方案，形成后续开发、联调与验收的唯一依据。",
        "pre": "阶段零环境就绪；已通读任务书全部章节（重点 2.2 六项具体目标与 2.2.6 量化指标）。",
        "inputs": "任务书 V1.0.0、同类产品调研（网易七鱼 / 智齿科技 / MaxKB）、需求调研视频。",
        "steps": [
            "拆解五大功能模块（知识库管理 / 智能问答 / 对话管理 / 数据统计 / 用户管理），逐条列出功能点并标注 P0 / P1 / P2 优先级；",
            "定义角色与权限矩阵：企业管理员、客服、终端客户，按企业 ID 做数据隔离；",
            "绘制系统架构图：React 前端 → FastAPI → 文档解析层 / 向量层 / LLM 层 / sqlite + FAISS；",
            "设计数据库 ER 与建表 SQL：企业、用户、文档、知识块、会话、消息、反馈、统计八张表，其中知识块表必须预留「文档名 + 章节路径 + 块序号 + 原文起止位置」四项溯源字段；",
            "约定前后端接口契约（RESTful 路径 + 出入参草案），供任务 6 与任务 7 并行开发；",
            "编写 PRD 与技术方案评审稿，组织一次需求冻结评审。",
        ],
        "deliver": "需求文档（PRD）、架构设计图、数据库设计文档（ER + 建表 SQL）、API 契约草案。",
        "accept": [
            "五大模块功能点清单完整、无歧义，每一条都能被测试用例验证；",
            "ER 覆盖全部业务实体，字段含类型、外键与溯源字段；",
            "非功能指标明确对齐任务书 2.2.6：准确率 ≥85%、Top-5 命中率 ≥90%、溯源率 100%、端到端 ≤5 秒。",
        ],
        "risks": [
            ("需求膨胀导致工期失控", "明确 MVP 范围并标注 P0/P1/P2，非 P0 一律后置"),
            ("ER 漏掉溯源字段导致后期返工", "ER 评审时专项检查知识块溯源四要素"),
        ],
    },
    {
        "no": 2,
        "name": "测试语料与评测集构建",
        "days": 3,
        "goal": "建立可复用的评测基准，让任务 4 的调参与任务 9 的验收都有客观数据支撑。",
        "pre": "任务 1 完成（已明确知识库需覆盖的业务场景类型）。",
        "inputs": "企业样例文档（产品手册 / 售后政策 / 物流规则等）、国务院政策文件库公开文档（https://www.gov.cn/zhengce/zhengceku/）。",
        "steps": [
            "收集不少于 30 份样例文档，覆盖 txt / docx / pdf / md 四种格式；",
            "编写清洗脚本：去页眉页脚、去水印、合并断行、剔除空白页与乱码；",
            "构建测试问答集：覆盖产品咨询、售后政策、无关提问三类，总量 100–150 条；",
            "按 8:1:1 划分开发调优集 / 验证集 / 测试集，每条标注标准答案 + 应命中的原文出处；",
            "编写评测脚本：自动计算检索 Top-5 命中率，预留人工打分位，输出评测记录表。",
        ],
        "deliver": "语料清洗代码、测试问答集（含出处标注）、评测方案与评测脚本。",
        "accept": [
            "三类问题分布合理，其中无关提问占比 ≥15%（用于验证拒答能力）；",
            "每条标准答案均有对应原文出处，可机器比对溯源率；",
            "评测脚本可一键跑完全集并输出统计表格。",
        ],
        "risks": [
            ("语料过少导致评测结果不具代表性", "用国务院政策文件库补足公开语料，扩大文档类型覆盖"),
            ("扫描件 PDF 无法提取文本", "提前筛除扫描件，任务书 6.3 已声明该局限"),
        ],
    },
    {
        "no": 3,
        "name": "文档解析与向量化入库开发",
        "days": 4,
        "goal": "建成「上传文档 → 自动入库」的离线处理管线，并保证每个知识块都可溯源。",
        "pre": "任务 2 的清洗脚本可用。",
        "inputs": "任务 2 的样例语料。",
        "steps": [
            "实现四格式解析器：docx（python-docx，保留标题层级）、pdf（PyPDF2）、txt / md（直接读取）；",
            "实现语义分块：优先按标题 + 段落边界切分，块大小与重叠比例可配置（建议 300–500 字 / 重叠 10–15%）；",
            "为每个块附加元数据：文档名、章节路径、块序号、原文起止位置（溯源必需）；",
            "调用 BGE 中文向量模型批量生成向量，检索侧按模型要求加查询指令前缀；",
            "写入 FAISS 索引文件 + sqlite 元数据表，索引支持持久化落盘；",
            "实现文档哈希（MD5 / SHA256）比对：重复文档拦截 + 增量更新（仅处理新增或变更的分块）；",
            "编写知识条目查看、编辑、删除的底层函数，供任务 6 封装成 API。",
        ],
        "deliver": "解析分块代码、向量化入库脚本、去重与增量更新实现、FAISS 索引与 sqlite 元数据。",
        "accept": [
            "四种格式文档均能解析出正文，含表格的文档不丢关键行；",
            "重复上传同一文档被拦截，二次上传触发增量更新而非全量重建；",
            "任意知识块可通过元数据反查到原始文档与段落位置（溯源闭环）。",
        ],
        "risks": [
            ("多栏排版 PDF 解析顺序错乱", "优先使用双层文本 PDF，必要时按版心重排；超出范围的任务书已声明不适用"),
            ("BGE-large 在 CPU 上推理慢", "支持切换 bge-base / small 型号做成配置项；批量入库走离线批处理"),
            ("分块切断语义导致召回质量差", "先按标题层级再按长度切，用重叠窗口保住跨块语义"),
        ],
    },
    {
        "no": 4,
        "name": "RAG 检索问答链路开发",
        "days": 5,
        "goal": "打通「提问 → 有出处回答 / 礼貌拒答」的核心链路，并在评测集上拿到首个可对照的基线数据。",
        "pre": "任务 3 的入库管线可用；任务 2 的评测脚本就绪。",
        "inputs": "FAISS 索引、任务 2 评测集、LLM API。",
        "steps": [
            "多轮上下文管理：设计会话历史窗口（保留最近 3–5 轮），按 token 上限裁剪；",
            "意图识别与查询重写：由 LLM 结合上下文把「它多少钱」补全为独立可检索的问句，重写失败时回退原始问句；",
            "向量检索：召回 Top-K 候选片段，K 值与相似度阈值均可配置；",
            "重排序（可选增强）：初召回 Top-20 后精排取 Top-5，提升命中率；",
            "组装提示词模板：系统人设 + 仅依据上下文 + 引用要求 + 拒答规则 + 上下文片段；",
            "生成回答并解析引用标记，逐条映射回「文档名 + 段落」；",
            "拒答规则：最高相似度低于阈值时输出礼貌兜底 + 引导转人工，严禁编造；",
            "用 LangChain 编排整条链路，输出结构化结果（回答 + 引用列表 + 是否命中）；",
            "跑评测集，记录准确率与 Top-5 命中率初值，作为后续调优基线。",
        ],
        "deliver": "检索问答代码、提示词模板库、引用溯源实现、离线评测报告初稿。",
        "accept": [
            "Top-5 命中率 ≥90%（开发调优集）；",
            "有据回答引用可溯源率 100%（每条引用可定位到具体文档段落）；",
            "无关提问 100% 触发拒答，不产生幻觉答案；",
            "端到端平均响应 ≤5 秒。",
        ],
        "risks": [
            ("大模型无视提示词编造内容", "提示词强制「仅依据上下文」，低相似度直接拒答，输出前做引用校验"),
            ("指代不清导致多轮检索失败", "查询重写模块必做，重写失败回退原始问句"),
            ("API 超时 / 限流拖慢响应", "设超时与重试（最多 2 次），用流式输出降低感知延迟"),
        ],
    },
    {
        "no": 5,
        "name": "WebApp 需求分析与原型设计",
        "days": 2,
        "goal": "锁定交互形态与视觉规范，减少后期返工。",
        "pre": "任务 1 的功能清单与角色权限定义。",
        "inputs": "PRD、角色权限定义。",
        "steps": [
            "梳理页面清单：登录 / 注册、知识库管理（上传 + 进度 + 条目列表）、对话窗口（多轮 + 引用 + 点赞点踩）、统计看板、用户管理；",
            "输出低保真线框图 → 与需求方确认 → 升级为高保真视觉稿；",
            "定义设计系统：主色、字体、圆角、间距，以及组件状态（加载 / 空态 / 错误 / 拒答提示 / AI 生成标识）；",
            "明确响应式断点：PC 优先，移动端适配对话主路径。",
        ],
        "deliver": "UI/UX 设计文档、交互原型图、设计系统规范。",
        "accept": [
            "页面清单与 PRD 功能点一一对应，无遗漏；",
            "原型覆盖加载中、解析进度、拒答、引用悬停等关键状态；",
            "高保真稿可直接作为前端切图依据。",
        ],
        "risks": [
            ("设计与后端能力脱节", "原型评审时后端同步在场，确认字段与接口可行性"),
            ("移动端兼容拖累进度", "P0 只保证可用不保证精致，按断点渐进增强"),
        ],
    },
    {
        "no": 6,
        "name": "后端 API 服务开发",
        "days": 5,
        "goal": "把算法能力封装为稳定、可鉴权、可异步的服务。",
        "pre": "任务 3、4 的函数级接口稳定；任务 5 的原型确认；接口契约冻结。",
        "inputs": "API 契约草案、RAG 链路代码、数据库设计。",
        "steps": [
            "搭建 FastAPI 工程骨架：配置、日志、全局异常处理、CORS、统一响应格式；",
            "用户模块：注册 / 登录 / JWT 鉴权 / 角色权限中间件 / 企业数据隔离；",
            "知识库模块：文档上传接口（格式与大小校验）、异步解析任务（后台任务 + 进度查询）、条目 CRUD；",
            "对话模块：会话创建 / 列表 / 详情、问答接口（同步或 SSE 流式）、上下文持久化；",
            "反馈与统计模块：点赞点踩落库、问答量 / 命中率 / 拒答率 / 满意度聚合接口；",
            "敏感词过滤中间件：输入与输出双向过滤；调用大模型前对文本脱敏；",
            "生成 OpenAPI / Swagger 自动文档，编写 API 接口说明。",
        ],
        "deliver": "FastAPI 服务代码、API 文档（Swagger + Markdown 版）、建表脚本。",
        "accept": [
            "所有接口通过 Swagger 自检，状态码语义正确；",
            "上传大文档不阻塞主线程，可通过轮询查看解析进度；",
            "跨企业数据访问被权限中间件拦截（越权测试通过）。",
        ],
        "risks": [
            ("解析耗时导致请求超时", "走异步任务 + 任务状态表，前端轮询进度"),
            ("sqlite 并发写冲突", "开启 WAL 模式并串行化写入；并发量高再换 PostgreSQL"),
            ("密钥硬编码泄露", "统一走 .env + 配置中心，.env 加入 .gitignore"),
        ],
    },
    {
        "no": 7,
        "name": "前端 Web 界面开发",
        "days": 6,
        "goal": "交付可在主流浏览器运行的完整界面。",
        "pre": "任务 5 原型定稿；接口契约确定（可先使用 Mock）。",
        "inputs": "高保真设计稿、Swagger 接口文档。",
        "steps": [
            "初始化 React 工程（Vite + TailwindCSS + Ant Design），接入路由与状态管理；",
            "通用层：请求封装（含 token 刷新与错误拦截）、鉴权路由守卫、全局主题；",
            "对话页：消息流渲染、流式打字效果、引用出处折叠展示、点赞点踩、拒答提示样式、AI 生成内容显著标识；",
            "知识库管理页：拖拽上传、解析进度条、条目表格（查看 / 编辑 / 删除）、重复文档提示；",
            "统计看板：用图表库展示问答量趋势、命中率、拒答率、满意度分布；",
            "用户管理页（管理员）：成员列表、角色分配；",
            "响应式适配与主流浏览器兼容自测（Chrome / Firefox / Edge / Safari 最新两个版本）。",
        ],
        "deliver": "React 前端代码、对话与管理组件库、构建产物与本地运行说明。",
        "accept": [
            "任务书 6.4 要求的浏览器全部通过自测；",
            "对话首屏加载 ≤2 秒，流式回答无明显卡顿；",
            "移动端窄屏下对话与管理主流程完整可用。",
        ],
        "risks": [
            ("后端未就绪阻塞前端", "早定契约 + Mock Server，前端先跑通交互"),
            ("引用渲染错位", "引用结构使用后端返回的统一 schema，前端只渲染不解析"),
        ],
    },
    {
        "no": 8,
        "name": "系统集成与联调",
        "days": 3,
        "goal": "形成可运行、可部署的完整系统。",
        "pre": "任务 6、7 均完成单侧自测。",
        "inputs": "前端产物、后端服务、FAISS 索引与 sqlite。",
        "steps": [
            "前端切换到真实接口，逐页面联调（重点：上传 → 解析 → 入库 → 可问答全链路）；",
            "会话持久化联调：刷新页面后上下文不丢失；",
            "权限联调：三类角色可见数据范围正确；",
            "接入 AI 生成内容标识（依据《互联网信息服务深度合成管理规定》显著标识）；",
            "编写一键启动脚本 / Docker Compose / 部署说明，含 HTTPS 与本地化部署建议。",
        ],
        "deliver": "完整 WebApp 系统、部署文档、一键启动脚本。",
        "accept": [
            "新企业注册 → 上传文档 → 提问获得带引用回答，端到端跑通 ≤10 分钟；",
            "拒答链路在真实 UI 中表现符合设计（引导转人工）；",
            "换机器按部署文档可在 30 分钟内复现环境。",
        ],
        "risks": [
            ("跨域 / Cookie / Token 细节错误", "联调首日先打通鉴权链路，再调业务接口"),
            ("环境不一致导致「我这儿能跑」", "锁定依赖版本 + 容器化或提供环境初始化脚本"),
        ],
    },
    {
        "no": 9,
        "name": "系统测试与优化",
        "days": 4,
        "goal": "达成任务书全部量化指标，并沉淀可追溯的评测记录。",
        "pre": "任务 8 联调通过；评测脚本与测试集就绪。",
        "inputs": "完整系统、测试集、bad case 清单。",
        "steps": [
            "功能测试：逐条走 PRD 用例，记录缺陷并修复回归；",
            "性能评测：统计端到端平均响应时间，定位瓶颈（检索耗时 vs LLM 耗时）；",
            "准确率评测：跑测试集、人工评分，计算准确率、Top-5 命中率、溯源率、拒答正确率；",
            "bad case 归因：分块不当 / 召回不足 / 阈值偏高偏低 / 提示词缺陷四类分别迭代；",
            "参数调优：调整块大小与重叠、Top-K、相似度阈值，重跑评测对比；",
            "提示词迭代：针对幻觉与拒答误触发优化模板，做版本化管理；",
            "稳定性测试：API 超时重试、并发问答、异常输入兜底。",
        ],
        "deliver": "测试报告、准确率与命中率评测记录、性能优化版本代码。",
        "accept": [
            "回答准确率 ≥85%；",
            "检索 Top-5 命中率 ≥90%；",
            "有据回答引用可溯源率 100%；",
            "端到端平均响应 ≤5 秒；",
            "高并发与异常输入下不崩溃、不产生脏数据。",
        ],
        "risks": [
            ("指标不达标且不知如何调", "严格按 bad case 四类归因，一次只改一个变量，记录实验对照"),
            ("优化后出现回归退化", "每次调参重跑全量评测集，保留历史版本数据"),
        ],
    },
    {
        "no": 10,
        "name": "文档编写与项目答辩",
        "days": 3,
        "goal": "完成知识沉淀与成果交付，对齐任务书第五章「预期输出」清单。",
        "pre": "任务 9 指标达标。",
        "inputs": "全部过程产出、评测数据。",
        "steps": [
            "AI Coding 中间文件归档：PRD、UI/UX 设计文档、数据库设计文档、API 接口文档、测试报告、部署运维手册；",
            "按模板编写项目说明（参数文档），描述项目全貌；",
            "整理 RAG 语料库与配套提示词（依据 skill.md 生成）；",
            "编写 AI 协作教程：完整记录如何用 AI 协作实现本 App（含提示词与踩坑复盘）；",
            "制作项目汇报 PPT：概况、技术方案、实现过程、目标达成、难点与应对；",
            "答辩演练：准备 Demo 脚本（含拒答场景演示）与问答预案。",
        ],
        "deliver": "项目文档集、演示 PPT、AI 协作教程、RAG 语料库与提示词包、答辩 Demo。",
        "accept": [
            "任务书第五章「预期输出」清单逐项齐备；",
            "PPT 包含量化指标达成对照表；",
            "Demo 全程可在 5 分钟内演示核心链路。",
        ],
        "risks": [
            ("过程文档缺失需临时补录", "每个任务交付时同步归档，避免结项前集中补录"),
            ("Demo 现场 API 抖动", "准备录屏备份 + 本地兜底问答缓存"),
        ],
    },
]

DEP_ROWS = [
    ("0", "环境与账号准备", "无", "—", "须在全部任务之前完成"),
    ("1", "需求分析与系统设计", "0", "—", "方案冻结前不得开工后续任务"),
    ("2", "测试语料与评测集构建", "1", "5", "评测集需覆盖三类提问"),
    ("3", "文档解析与向量化入库开发", "2（清洗脚本）", "5、7（Mock）", "必须预留溯源元数据字段"),
    ("4", "RAG 检索问答链路开发", "3", "5、7（Mock）", "依赖 LLM API 可用性"),
    ("5", "WebApp 需求分析与原型设计", "1", "3、4", "后端需参与评审确认可行性"),
    ("6", "后端 API 服务开发", "3、4、5", "7", "需先冻结接口契约"),
    ("7", "前端 Web 界面开发", "5、接口契约", "6", "先 Mock 后切换真实接口"),
    ("8", "系统集成与联调", "6、7", "—", "优先打通鉴权链路"),
    ("9", "系统测试与优化", "8", "—", "依赖评测集，需全量回归"),
    ("10", "文档编写与项目答辩", "9", "—", "全部素材齐备后启动"),
]

MILESTONES = [
    ("M0 环境就绪", "第 1 周初", "最小脚本跑通 docx 文本提取"),
    ("M1 方案冻结", "第 1 周末", "PRD、架构图、ER 评审通过"),
    ("M2 数据管线跑通", "第 3 周末", "任意文档可入库并可被检索到"),
    ("M3 RAG 链路达标", "第 5 周末", "Top-5 命中率 ≥90%，溯源率 100%"),
    ("M4 系统贯通", "第 7 周初", "端到端跑通：注册 → 上传 → 问答 → 引用"),
    ("M5 结项达标", "第 8 周末", "四项量化指标全部达标，交付文档齐备"),
]

METRICS = [
    ("回答准确率", "≥85%", "测试集人工评分（答对 / 部分对 / 答错）", "任务 9"),
    ("检索 Top-5 命中率", "≥90%", "评测脚本比对标准出处是否落在 Top-5 内", "任务 4、9"),
    ("引用可溯源率", "100%", "每条引用能否定位到具体文档与段落", "任务 3、4"),
    ("端到端响应时间", "≤5 秒", "接口埋点计时，取 100 次平均值", "任务 6、9"),
    ("拒答正确率", "无关提问 100% 拒答", "测试集中无关提问子集专项统计", "任务 4、9"),
]

GLOBAL_RISKS = [
    ("算法", "大模型幻觉", "回答不可信、引发客诉", "强制溯源 + 阈值拒答 + 显著标识 AI 生成", "4、9"),
    ("数据", "扫描件 / 复杂表格文档解析失败", "知识缺口、召回不到", "提前筛除，任务书 6.3 已声明不适用", "3"),
    ("工程", "API 超时与限流", "响应超时、体验差", "超时重试 + 流式输出 + 转人工通道", "4、6"),
    ("安全", "敏感信息泄露", "合规风险", "HTTPS、存储加密、调用前脱敏、敏感词过滤", "6、7"),
    ("进度", "需求膨胀", "工期失控", "MVP 优先，P1 / P2 后置", "1"),
    ("评测", "指标不达标难归因", "反复试错、浪费工期", "bad case 四类归因 + 单变量对照实验", "9"),
]

ADVICE = [
    ("先离线后在线", "任务 2–4 先在命令行 / Notebook 里跑通并达标，再包 Web 外壳，避免把算法调试拖进 UI。"),
    ("接口先行", "任务 6 开工前先出 OpenAPI 契约，前后端才能并行开发互不阻塞。"),
    ("评测驱动", "评测脚本从任务 2 就存在，任务 9 才有可对照的数据基础。"),
    ("过程留痕", "每个任务交付即归档文档，直接构成任务 10 的交付素材。"),
    ("一次一变量", "调参期严格单变量对照，否则无法判断哪项改动真正有效。"),
]


# ----------------------------- 文档生成 -----------------------------
def build():
    doc = Document()

    # 页面设置：A4 + 常规页边距
    sec = doc.sections[0]
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    sec.left_margin = Cm(2.6)
    sec.right_margin = Cm(2.6)
    sec.top_margin = Cm(2.4)
    sec.bottom_margin = Cm(2.4)

    # 正文默认样式
    normal = doc.styles["Normal"]
    normal.font.name = FONT_EN
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT_ZH)

    # ===== 标题区 =====
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run("企业知识库智能客服项目 · 任务流程")
    set_run_font(run, size=20, bold=True, zh=FONT_ZH_TITLE, color=C_HEAD)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(10)
    run = p.add_run("V1.0.0")
    set_run_font(run, size=12, bold=True, zh=FONT_ZH_TITLE, color=C_ACCENT)

    para(doc, "编制依据：《企业知识库智能客服项目任务书 V1.0.0》第四章「项目任务分解」（任务 1–10）",
         size=10, color="555555", align=WD_ALIGN_PARAGRAPH.CENTER, space_after=1)
    para(doc, "展开口径：每项任务拆解为「目标 → 前置条件 → 输入 → 工作步骤 → 交付物 → 验收标准 → 风险与对策」"
        , size=10, color="555555", align=WD_ALIGN_PARAGRAPH.CENTER, space_after=1)
    para(doc, "工期口径：按 1 名全栈开发者 + AI 辅助编码估算，单位为「人日」，合计约 39 人日（约 8 周）",
         size=10, color="555555", align=WD_ALIGN_PARAGRAPH.CENTER, space_after=12)

    # ===== 一、流程总览 =====
    h1(doc, "一、流程总览")
    h2(doc, "1.1 阶段划分与工期")
    make_table(
        doc,
        ["阶段", "编号", "任务名称", "核心交付物", "工期(人日)", "前置"],
        [[r[1] if r[0] != "0" else "阶段零", r[2], r[3], r[4], r[5], r[6]] for r in PHASES],
        widths=[2.3, 1.1, 3.6, 4.6, 1.5, 2.0],
    )
    para(doc, "说明：阶段零为环境准备，不属于任务书正式任务，但必须最先完成；正式任务合计 38 人日。",
         size=9.5, color="666666", space_after=8)

    h2(doc, "1.2 主流程链路（串行主干）")
    para(doc, "阶段零 环境准备 → 任务1 需求与系统设计 → 任务2 语料与评测集 → 任务3 解析与向量化入库 → "
              "任务4 RAG 问答链路 → 任务6 后端 API → 任务8 集成联调 → 任务9 测试优化 → 任务10 文档与答辩",
         size=10, space_after=8)

    h2(doc, "1.3 并行与关键路径建议")
    bullet(doc, "任务 4（算法链路）与任务 5、7（前端）可并行起步，前端先用 Mock API 推进，避免空等后端；")
    bullet(doc, "任务 6（后端）依赖任务 3、4 的函数级接口，建议在第 3 周就先约定接口契约（OpenAPI 草案）；")
    bullet(doc, "任务 9 的评测脚本应在任务 2 时就写好并版本化，避免后期补测、无基线可对照。")

    # ===== 二、阶段零 =====
    h1(doc, "二、阶段零：环境与资源准备（1 人日）")
    make_table(doc, ["类别", "准备内容", "用途", "备注"], ENV_ROWS,
               widths=[1.8, 5.2, 3.4, 4.7], size=9)
    para(doc, "退出标准：在命令行跑通「读取一份 docx → 输出若干文本块」的最小脚本，且能成功调用一次 LLM API 与 BGE 向量模型。",
         size=10, space_after=6)

    # ===== 三、任务详解 =====
    h1(doc, "三、任务详解")
    for t in TASKS:
        h2(doc, "任务 %d · %s（%d 人日）" % (t["no"], t["name"], t["days"]))
        rich_para(doc, [("目标：", True, C_ACCENT), (t["goal"], False)], space_after=2)
        rich_para(doc, [("前置条件：", True), (t["pre"], False)], space_after=2)
        rich_para(doc, [("输入：", True), (t["inputs"], False)], space_after=3)

        h3(doc, "工作步骤")
        for i, s in enumerate(t["steps"], 1):
            numbered(doc, i, s)

        rich_para(doc, [("交付物：", True), (t["deliver"], False)], space_after=3)

        h3(doc, "验收标准")
        for a in t["accept"]:
            bullet(doc, a)

        h3(doc, "主要风险与对策")
        make_table(doc, ["风险", "对策"], t["risks"], widths=[7.0, 8.1], size=9)
        para(doc, "", size=6, space_after=2)

    # ===== 四、核心算法链路 =====
    h1(doc, "四、核心算法链路（RAG）")
    h2(doc, "4.1 知识库构建阶段（离线）")
    para(doc, "文档上传 → 格式校验（txt / docx / pdf / md + 大小） → 解析提取正文 → 清洗（去页眉页脚、水印、乱码）"
              " → 语义分块（按标题 + 段落，块大小与重叠可调） → 附加溯源元数据 → BGE 中文向量模型向量化"
              " → 写入 FAISS 索引 + sqlite 元数据 → 文档哈希比对实现去重与增量更新",
         size=10, space_after=6)

    h2(doc, "4.2 检索问答编排阶段（在线）")
    para(doc, "用户提问 → 敏感词过滤 → 结合多轮上下文做意图识别与查询重写 → 向量检索召回 Top-K"
              " → 按相似度阈值过滤（可选重排序） → 组装提示词模板（引用要求 + 拒答规则） → 调用 LLM 生成"
              " → 解析引用标记并映射回「文档名 + 段落」 → 输出过滤 → 返回回答 + 引用列表 + 是否命中",
         size=10, space_after=6)

    h2(doc, "4.3 拒答与兜底规则")
    bullet(doc, "最高相似度低于阈值时，直接输出礼貌兜底话术并引导转人工，禁止依据常识编造答案；")
    bullet(doc, "答案须逐条附引用出处；引用无法映射回具体文档段落时，降级为拒答；")
    bullet(doc, "依据《互联网信息服务深度合成管理规定》，对 AI 生成内容作显著标识。")

    # ===== 五、依赖关系表 =====
    h1(doc, "五、任务依赖关系表")
    make_table(doc, ["编号", "任务名称", "前置依赖", "可并行任务", "关键约束"], DEP_ROWS,
               widths=[1.1, 3.6, 2.2, 2.0, 6.2], size=9)

    # ===== 六、里程碑 =====
    h1(doc, "六、关键里程碑")
    make_table(doc, ["里程碑", "触发时点", "判定条件（完成标准）"], MILESTONES,
               widths=[3.0, 2.4, 9.7], size=9.5)

    # ===== 七、量化指标 =====
    h1(doc, "七、量化指标与验证方法")
    make_table(doc, ["指标", "任务书目标", "测量方法", "主要责任任务"], METRICS,
               widths=[3.0, 2.6, 6.6, 2.9], size=9.5)

    # ===== 八、全局风险登记 =====
    h1(doc, "八、全局风险登记")
    make_table(doc, ["风险类别", "具体风险", "影响", "应对策略", "涉及任务"], GLOBAL_RISKS,
               widths=[1.6, 3.4, 2.8, 5.3, 2.0], size=9)

    # ===== 九、执行建议 =====
    h1(doc, "九、执行建议")
    for name, desc in ADVICE:
        rich_para(doc, [(name + "：", True, C_ACCENT), (desc, False)], space_after=3)

    os.makedirs(OUT_DIR, exist_ok=True)
    doc.save(OUT_FILE)
    print("saved:", OUT_FILE)


if __name__ == "__main__":
    build()
