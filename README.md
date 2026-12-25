# 店智 Copilot 🛒

> 店智 Copilot：面向客户的电商智能客服 Agent——售前查商品推荐、售后拦截物流、查订单与退款受阻诊断，一个对话框全搞定；商家通过知识库后台维护回答依据。

> 支持 LangGraph 多 Agent 编排（售前/售后/投诉升级/澄清 + 终审）、RAG 知识库问答（43 篇语料，回答带 [1][2] 溯源）、退款只读预检、敏感操作两段式门控、挽单方案卡、确定性转人工规则与工单落库、坐席工作台领取/结单、主动服务触达、经营指标看板、思维链过程可视化、会话持久化与引用溯源。

> 事实基线：43 篇知识库语料 · 12 段场景案例 · 20 单种子订单 · 1 个客户入口（客服对话）+ 1 个商家知识库后台 + 1 个系统概览页 + 1 个坐席工作台。产品口径以 [docs/positioning.md](./docs/positioning.md) 为唯一真源。

## 🤖 Agent 能做什么（售后处理场景）

| 场景 | 客户说 | Agent 做 | 你得到 |
|---|---|---|---|
| 📦 查订单 | "SO20261027009 到哪了" | 调 order_lookup 查状态+物流 | 订单详情+物流单号 |
| 🧾 退款受阻 | "退款被拒了，为什么" | 查订单/售后单 + 检索政策 | 受阻原因+申诉/升级建议 |
| 📬 改地址 | "帮我改收货地址" | 校验→预览→客户确认→执行 | 地址修改确认 |
| 🚚 拦截物流 | "地址填错了，已经发货了，能拦截吗" | 查单→校验→客户确认→执行 | 拦截成功回执 |
| 📦 退换货 | "我要退货" | 先出 2–4 个挽单方案（换码/换款/延期/券），拒绝才走退款 | 挽单方案卡，或退货单号 |
| 📚 规则 | "退货政策是什么" | RAG 检索 43 篇文档 | 有据回答+[1][2]溯源 |
| 🤝 投诉处理 | "我要投诉" | 梳理情况+给出建议 | 处理方案：摘要+建议+可复制话术 |
| 🎫 转人工 | "我要转人工" | R1 命中即落库工单，坐席工作台可领 | 工单号 + 队列可领取/结单 |

### 🧠 深度意图理解

不只识别"用户想干什么"，还理解"用户是什么状态"：
- **实体抽取**：从模糊描述中提取订单号、商品、退款原因、金额、时间（"昨天买的有点大的红色鞋子" → 订单号 + 商品=鞋子 + 原因=大了 + 时间=昨天）
- **情绪识别**：识别焦虑/愤怒/无奈/正向，优先安抚再处理
- **操作引导**：自动关联售后诊断与可执行操作（退款受阻/退货/改地址/拦截物流）

## 💡 与同类方案对比

| 维度 | 传统客服系统 | 通用 AI 客服 | 店智 Copilot |
|---|---|---|---|
| 咨询方式 | 人工排队 | 纯问答机器人 | **咨询即办理（改址/拦截/退换）** |
| 敏感操作 | 人工执行 | 不碰操作 | **两段式门控；退款不越权代办** |
| 投诉处理 | 直接排队 | 不支持 | **情况摘要+建议+可复制话术** |
| 流失挽回 | 无挽留 | 无挽留 | **退/换前挽单方案卡，拒绝才放行** |
| 转人工 | 人工转接无留痕 | 不支持 | **规则引擎落库 + 坐席工作台领取/结单** |
| 主动服务 | 无 | 无 | **物流延迟/退款失败事件触达（静默+频控+审批）** |
| 知识库 | 静态 FAQ | 不可编辑 | **编辑即生效** |
| AI 深度 | 无 | 纯聊天 | **RAG+Agent+多模态+MCP** |

## 🤝 投诉处理

复杂投诉不需要转交系统外处理，直接在对话里生成处理方案：
- **情况摘要**：自动整理对话关键信息
- **建议动作**：结合订单与政策给出下一步处理建议
- **话术辅助**：生成安抚/解释/解决方案话术，可一键复制

## 架构

```
浏览器 (Next.js)
 │  流式对话 + 多 Agent 面板 + 引用角标[1] + 语音/图片
 ▼
FastAPI  backend/app/          ← AI 能力唯一接入层
 ├── api/                     # /v1/chat/completions（RAG问答）
 │                            # /v1/agent/chat（Agent SSE）
 │                            # /v1/vision/caption（GLM-4V 图生文案）
 │                            # /v1/save-sale/* /v1/proactive/* /v1/metrics/*
 │                            # /v1/tickets/*（转人工工单队列）
 ├── agent/                    # LangGraph 多 Agent 编排 + 工具注册表
 │   ├── graph                 #   StateGraph：router→售前/售后/投诉→终审 + 挽单/工单落库
 │   ├── router                #   意图路由（售前/售后/投诉/澄清，JSON 模式）
 │   ├── escalation            #   5 条确定性转人工规则（零 LLM，可自测）
 │   ├── tickets               #   转人工工单持久化（幂等/领取/结单，data/app.db）
 │   ├── llm                   #   DeepSeek 共享客户端（4 次重试 + JSON 模式）
 │   └── tools                 #   8 个客服工具（kb_search 共用；refund_flow 只读预检）
 │                             #   product_lookup / order_lookup / refund_flow
 │                             #   modify_address / intercept_logistics / return_exchange
 │                             #   save_sale（挽单方案生成/接受/拒绝）
 ├── proactive/                # 主动服务：规则判定 + 草拟 + worker（静默/频控/去重/风险）
 ├── rag/                      # 混合检索（jieba BM25 + 向量 RRF 融合）
 │   ├── pipeline              #   分块 → fastembed 嵌入 → LanceDB
 │   ├── retrieve              #   检索 API
 │   ├── selftest              #   C9 检索质量自测
 │   └── eval                  #   C10 开/关 RAG 对比评测
 ▼
外部: DeepSeek API · GLM-4V（可选）
```

MCP Server 位于 `backend/mcp_server/`，独立进程（stdio），复用 `agent/tools` 注册表，暴露 4 个工具（`kb_search` + 3 个运营向）。

**前端永远不直连任何模型 API**——一切 AI 请求走 FastAPI（密钥校验与注入都在 Python 层）。

## 技术栈

- **前端**：Next.js 16（App Router）+ TypeScript（strict）+ Tailwind CSS + Vercel AI SDK
- **后端**：Python 3.12 + FastAPI + httpx；RAG：fastembed（BGE-small-zh 本地）+ LanceDB + jieba
- **Agent**：LangGraph StateGraph 多 Agent 编排（Router→售前/售后/投诉→终审），DeepSeek function calling 工具调用
- **MCP**：`mcp`（FastMCP，stdio 传输）
- **工程质量**：ESLint 9（native flat config）+ TS strict + 三层错误边界（`error`/`global-error`/`not-found`）+ Pytest 风格自测脚本

## 快速开始

需要两个终端：

```bash
# ── 终端 1：Python AI 接入层（项目根目录执行）──
pip install -r backend/requirements.txt
cp backend/.env.example backend/.env    # 编辑 .env，填入 DEEPSEEK_API_KEY
python -m backend.app.rag.pipeline build  # 首次：构建知识库索引
uvicorn backend.app.main:app --port 8000  # http://127.0.0.1:8000

# ── 终端 2：Next.js 前端（项目根目录）──
npm install
npm run dev                             # http://localhost:3000
```

打开 http://localhost:3000（`/` 自动跳 `/chat`），左侧四个入口跨路由常驻，移动端收成顶部导航：

- **客服对话 `/chat`**：LangGraph 多 Agent 编排。Router 自动判断售前/售后/投诉/澄清，售前查商品推荐，售后支持拦截物流、查订单与退款受阻诊断；SSE 真流式（`step` 过程事件 + `delta` 逐 token 终稿 + `thread_id` 多轮记忆）；回答带 `[1][2]` 角标，**点击弹出来源卡片可溯源核对**；「多 Agent 处理过程」面板流式填充 4 个专家花名册（命中高亮）、Router 意图、handoff 行、专家工具轨迹与终审裁决；会话栏支持新建/改名/两步确认删除（SQLite `data/app.db` 持久化）
- **知识库后台 `/kb`**：商家侧知识运营；43 篇文档的切片列表与行内编辑，维护商品知识/售后政策；保存即重新嵌入并失效旧检索；重建索引进度与耗时在 toast 里显示
- **系统概览 `/overview`**：经营指标看板——KPI、意图分布、日趋势，只读聚合 `app.db`/`store.db`/`proactive.db`，缺失如实标 degraded，不虚构指标；另陈述质量与边界、注册工具与演示路线
- **坐席工作台 `/workbench`**：商家坐席侧转人工工单队列——对话命中 R1–R5 落库后在此领取/结单；状态机 pending→claimed→resolved，结单必填备注，顶部统计待处理/已领取/已结单

其他细节：**Markdown 渲染**（代码块/表格/列表/加粗，消息 hover 可复制、重新生成）；**多模态**（输入框旁 🖼️ 上传商品图 → GLM-4V 生成标题/卖点/描述；🎤 语音输入走浏览器 Web Speech API）。

### 三步接入真实店铺数据（P4 Provider 插件化）

`order_lookup` / `product_lookup` 等工具的取数统一走 `DataProvider` Protocol，换真实数据源只改实现、不改业务代码：

1. **看契约**：打开 `backend/app/agent/data_provider.py`，实现 `DataProvider` 的查询方法（`get_orders` / `get_products` / `get_aftersales` / `get_snapshot`）。
2. **接数据源**：新建 `class MyShopProvider`（直连 MySQL/ERP API/CSV 均可），在 `get_provider()` 工厂里注册你的分支。
3. **切环境变量**：`backend/.env` 设 `DATA_PROVIDER=mys`（默认 `sqlite` 真查种子库，`mock` 为兜底样例；种子库用 `python -m backend.app.agent.seed_store` 重建）。

客服对话的查单、推荐、退款预检都会经由它取数，工具轨迹照常展示。

## 项目结构

```
backend/
  app/
    main.py             # FastAPI 入口：AI 端点 + 会话持久化 + 引用溯源（/v1/sessions、/v1/rag/search）
    store.py            # SQLite 会话存储（stdlib autocommit，data/app.db 不入库）
    agent/
      graph.py          # LangGraph 状态图：router→售前/售后/投诉→终审 + 挽单触发 + 思维链
      router.py         # 意图路由（售前/售后/投诉/澄清）
      escalation.py     # 5 条确定性转人工规则（零 LLM）
      tickets.py        # 转人工工单持久化（60s 幂等 / 领取 / 结单，data/app.db）
      tickets_selftest.py  # 工单自测 16 项
      llm.py            # DeepSeek 共享客户端（4 次重试 + JSON 模式）
      data_provider.py  # DataProvider Protocol（sqlite 真查 / mock 兜底，.env 切换）
      seed_store.py     # 30 天经营种子库生成器（幂等，data/store.db 不入库）
      tools/__init__.py # Tool dataclass + 注册表
      tools/save_sale.py # 挽单引擎（方案模板/接受/拒绝，落 app.db）
    proactive/          # 主动服务：rules（纯函数判定）+ worker + models + selftest
    api/
      routes_save_sale.py  # /v1/save-sale/*
      routes_proactive.py  # /v1/proactive/*
      routes_metrics.py    # /v1/metrics/dashboard
      routes_tickets.py    # /v1/tickets/*（队列/领取/结单/统计）
    rag/
      pipeline.py       # 语料清洗/分块/嵌入/LanceDB 索引
      retrieve.py       # BM25+向量 RRF 融合检索
      selftest.py       # 检索质量自测（C9）
      eval.py           # 开/关 RAG 对比评测（C10）
  mcp_server/__init__.py  # MCP 独立进程（FastMCP，4 tools；与 app 平级）
  requirements.txt
  .env.example          # 密钥模板（真实 .env 不入库）
data/
  raw/                  # 43 篇种子语料（覆盖 10 类运营知识）
  index/                # LanceDB 索引（构建产物，不入库）
  app.db                # 会话库（构建产物，不入库）
  store.db              # 30 天经营数据（构建产物，不入库）
app/
  page.tsx              # `/` → `/chat` 重定向
  chat/page.tsx         # 客服对话（LangGraph 多 Agent + 多 Agent 面板 + 演示导览）
  kb/page.tsx           # 商家知识库后台（切片编辑即生效）
  overview/page.tsx     # 经营指标看板（KPI / 意图分布 / 日趋势，三库只读聚合）
  workbench/page.tsx    # 坐席工作台（转人工工单队列：领取/结单/统计）
  layout.tsx            # 全局壳：左导航 + 移动端顶部导航
  api/agent/route.ts    # Agent SSE 透传代理
  api/vision/route.ts   # 图生文案代理
  api/v1/[...path]/route.ts  # /api/v1/* 同源代理 → FastAPI（会话/溯源，避免浏览器直连 8000）
components/
  WorkspaceSidebar.tsx  # 全局左导航（客服对话 / 知识库后台 / 系统概览 / 坐席工作台）
  MobileNav.tsx         # <md 顶部横向导航
  ChatWindow.tsx        # 聊天主窗口（会话状态机接入 + 引用溯源 + 语音/图片）
  Sidebar.tsx           # 对话页二级会话栏（新建/改名/两步确认删除/mode 徽章）
  DemoGuide.tsx         # 空状态演示导览（三条高频任务，点「开始」直接发送）
  ScenarioCards.tsx     # 4 张能力卡（售前推荐 / 拦截物流 / 退款受阻 / 投诉升级，点击直接发送）
  ThoughtChain.tsx      # 多 Agent 处理过程面板（router→specialist→review 思维链）
  ui/                   # Button / Badge / Card / PageHeader / EmptyState / Skeleton / PageContainer
  MarkdownText.tsx      # Markdown 渲染（fence-aware 预处理 + [n]→可点角标）
  CitationCard.tsx      # 引用来源溯源卡片（右下弹出）
  MessageActions.tsx    # 消息 hover 操作条（复制/重新生成）
  MessageBubble.tsx     # 统一消息气泡
  AgentSteps.tsx        # 旧版工具步骤卡（当前主链路用 ThoughtChain）
lib/
  agentClient.ts        # Agent SSE 解析器
  agentRun.ts           # Agent 单轮执行器（SSE→回调，组件瘦身）
  intentClient.ts       # 意图信息类型（IntentInfo/Sentiment/EntityMap）
  escalateClient.ts     # 投诉处理方案客户端
  ticketsClient.ts      # 转人工工单队列类型化客户端（/v1/tickets）
  sessionsClient.ts     # 会话 CRUD + ragSearch 类型化 fetch
  useSessions.ts        # 会话状态机 hook（debounce 保存/签名守卫/模式切换）
  cn.ts                 # className 合并（零依赖）
  status.ts             # 订单状态元数据（文案 + 色调）
scripts/
  smoke.mjs             # 交付冒烟：13 项接口/页面检查，任一失败退出码 1
docs/
  positioning.md        # 产品定位唯一真源（README / 演示 / 场景库都以此为准）
  demo-path.md          # 5 分钟演示路径（含种子订单核对 SQL）
  scenarios.md          # 12 段场景案例（意图 / 路由 / 推理链 / 技术点）
  video-script.md       # 演示视频脚本（~7 min 分镜）
  tech-doc.md           # 技术文档正文（导出 PDF）
  tech-doc.pdf          # 技术文档 PDF（导出自 tech-doc.md）
  tech-plan.md          # 技术对比与架构计划书（9 个开源项目调研）
  plan-p4.md            # P4 真实落地计划书（差距对比/API 契约/验收）
  rag-eval.md           # RAG 评测报告 v1
  rag-eval-v2.md        # RAG 评测报告 v2（引用有据性）
  PLAN.md               # 30 天里程碑（见根目录）
```

## 质量验收

```bash
python -m backend.app.rag.pipeline build   # 索引构建（C8）
python -m backend.app.rag.selftest         # 检索质量 ≥80%（C9，当前 90%）
python -m backend.app.rag.retrieval_metrics # 排序指标 Hit@k / MRR / 域外拒答
python -m backend.app.rag.eval             # 开/关 RAG 对比（C10）
python -m backend.app.agent.escalation_selftest  # 转人工规则 5/5
python -m backend.app.agent.tickets_selftest     # 工单持久化 16 项
python -m backend.app.proactive.selftest         # 主动服务 11/11
npx tsc --noEmit && npm run lint && npm run build  # 前端全绿
node scripts/smoke.mjs                     # 交付冒烟 13 项（双服务启动后跑）
```

MCP Inspector 测试：

```bash
npx @modelcontextprotocol/inspector python -m backend.mcp_server
```

## 开发计划

完整 30 天里程碑与验收标准见 [PLAN.md](./PLAN.md)；
技术选型对比与架构决策见 [docs/tech-plan.md](./docs/tech-plan.md)；
产品定位与对外口径见 [docs/positioning.md](./docs/positioning.md)；
演示路径见 [docs/demo-path.md](./docs/demo-path.md) 与 [docs/video-script.md](./docs/video-script.md)；
场景用例见 [docs/scenarios.md](./docs/scenarios.md)。

## 团队信息

- 团队成员：邢博、刘庆昊、孔克铮
- 学校：河北传媒学院
- 专业：人工智能
