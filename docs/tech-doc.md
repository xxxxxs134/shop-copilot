<style>
@page { size: A4; margin: 11.5mm 11.5mm 11.5mm 11.5mm; }
body { font-size: 9.8pt; line-height: 1.43; }
table { font-size: 8.2pt; }
th, td { padding: 3pt 5pt; }
pre { font-size: 7.6pt; line-height: 1.28; }
</style>

# 店智 Copilot 技术文档

**面向客户的电商智能客服 Agent：售前查商品推荐、售后查订单与退款受阻、投诉生成工单**

| 项目 | 内容 |
|---|---|
| 文档版本 | **v1.6 · 2026-12-25** |
| 团队 | 邢博、刘庆昊、孔克铮 |
| 学校 | 河北传媒学院 |
| 专业 | 人工智能 |
| 文档范围 | 正文 8 章 + 附录（API、环境变量、复现命令、版本栈） |
| 代码事实基线 | 43 篇语料 · 12 段场景 · 20 单种子订单 · 1 个客户入口（/chat）+ 1 个商家知识库后台（/kb）+ 1 个系统概览页（/overview）+ 1 个坐席工作台（/workbench） |

<div style="page-break-after: always;"></div>

## 摘要

店智 Copilot 是面向电商客户的智能客服 Agent。它把客户下单前后最常问的四类请求收进同一个对话框：咨询商品、查订单物流、诊断退款/退货受阻、投诉升级；商家侧则在知识库后台里维护商品知识与售后政策。系统由 Next.js 16 前端与 FastAPI AI 接入层组成，前端不直连任何模型；文本推理走 DeepSeek Chat，商品图理解走 GLM-4V-Flash，检索由 jieba BM25 与 fastembed BGE-small-zh 向量经 RRF 融合完成。

项目已落地 1 个客户入口（客服对话 `/chat`）、1 个商家知识库后台（`/kb`）、1 个系统概览页（`/overview`）与 1 个坐席工作台（`/workbench`），另有 43 篇知识库语料、12 段可复现场景、20 单种子订单、7 个客服工具（`kb_search` 售前售后共用，按工具位计 8 个）与 3 个运营向工具（注册表共 10 个，其中 4 个经 MCP 暴露）。Agent 由 LangGraph StateGraph 编排：Router 按四类意图（售前咨询、售后处理、投诉升级、追问澄清）分流，并输出置信度与情绪，售前售后各自隔离工具集，统一汇入终审防幻觉。退款改为只读资格预检与受阻诊断，不在对话内执行；改地址、拦截物流、退换货三类敏感操作仍走 validate → 用户确认 → execute 的两段式门控，模型不直接动钱。转人工由 5 条确定性规则命中后持久化为工单，坐席在 `/workbench` 领取与结单。检索自测 top-3 相关率 90%，交付冒烟 13/13，前端 tsc、eslint、build 全部通过。

**关键词**：电商智能客服；LangGraph；多 Agent；RAG；工具调用；退款预检；两段式门控；可溯源引用

---

## 1 项目概述

### 1.1 产品定位

店智 Copilot 的定位是**面向客户的电商智能客服 Agent**，形态是浏览器打开即用的对话式客服。产品分为客户前台与商家后台：客户只使用 `/chat` 客服对话；商家通过 `/kb` 知识库后台维护 Agent 的商品知识与售后政策，坐席在 `/workbench` 工作台处理转人工工单；另有 `/overview` 系统概览页。根路径 `/` 重定向到客户对话。基于 LangGraph 多 Agent 编排：Router 自动分流售前/售后/投诉/澄清，售前售后各自隔离的工具集，终审防幻觉。

它不是通用聊天机器人，不是传统工单系统，也不是单纯的数据看板。聊天机器人只给建议，工单系统只排队，看板只展示数字；店智 Copilot 把「看见问题」和「把问题办掉」放在同一条对话链路里。核心主张是**咨询即办理，但不是越权代办**：退款由平台订单页承接，Agent 查状态、讲规则、诊断受阻；改址、拦截、退换等敏感操作才走「校验 → 用户确认 → 执行」，落库后返回回执。

### 1.2 目标用户与两类场景

系统服务两类用户：**电商店铺的客户**（下单前咨询商品、比价选款；下单后查物流、问退款/退货规则、处理售后受阻、投诉）与**商家**（在知识库后台维护商品知识与售后政策，Agent 据此接客）。

客户问题归为两类场景：**售前**（商品咨询、智能推荐、查库存）与**售后**（查订单、退款/退货受阻诊断、投诉升级工单）。LangGraph Router 自动分流，售前售后各自隔离工具集，终审统一审查防幻觉。

两类场景共享同一套会话、工具与引用机制。查完订单可以继续问退款规则；退款被拒可以查售后状态与政策、拿申诉路径；规则答完可以把新规则补进知识库，用户不用切换心智模型。

### 1.3 事实基线

本文所有数字均可在仓库内复核，未使用推测值或行业均值。

| 项 | 当前值 |
|---|---|
| 知识库与场景 | **43 篇**语料，覆盖 10 个类目；**12 段**场景案例 |
| 数据与入口 | **20 单**种子订单、**12 个** SKU；**4 个**页面（`/chat`、`/kb`、`/overview`、`/workbench`）加 `/` 重定向 |
| Agent 与 MCP | 主链路 **8 个**工具（售前 2 + 售后 6）、单轮最多 **5 步**；MCP 另暴露 **4 个** |
| 质量门禁 | 检索 top-3 **90%**；交付冒烟 **13/13** |
| 关键样例 | 011 退款被拒诊断；009 圆通 **YT9182736455102** |



### 1.4 与同类方案的边界

与通用聊天机器人相比，店智 Copilot 的回答有 `[n]` 角标可回查原文，工具调用以「多 Agent 处理过程」面板留痕，敏感操作有后端门控；与传统工单系统相比，它不把问题推给排队：退款在对话内诊断、引导平台自助申请，改址/拦截/退换在客户确认后执行；转人工命中规则即落库为工单，坐席在工作台领取结单，而不是只丢一句「已转接」。边界同样明确：订单与商品查询读本地 30 天种子库，售后操作作用于种子订单，不接平台真实授权。

---

## 2 需求分析

### 2.1 行业痛点

电商客户的困难不在于「没有地方问」，而在于问题分散在不同入口，且每个都要重新描述一遍。

**规则查询难。** 退货政策、运费谁承担、发货时效、退款多久到账这类规则分散在商品页、店铺公告与平台帮助中心，口径还随大促调整。客户问一句要翻三个页面；通用模型的回答看起来合理，却无法核对依据，规则一旦更新，模型记忆反而成为风险。

**订单状态不透明。** 客户最常问的「我的订单到哪了」横跨订单页、物流页与售后页。订单号、物流单号、售后进度各在一处，客服要来回切换才能拼出完整状态。

**售后办理步骤繁琐。** 退款规则解释、改地址、拦截物流、退换货步骤固定、打断频繁；投诉则通常只能留言排队，等人工回访。两类工作都不难，但都要在多个后台之间复制粘贴，容易漏步骤、也难以审计。

项目因此把「可查单、可引用、可办理、过程可见」作为需求起点。

### 2.2 四类用户意图

把客户请求按 Router 的判定重新分组，可以得到四类意图：售前咨询、售后处理、投诉升级、追问澄清。意图不决定「用不用工具」，而决定由哪个专业 Agent 接：售前 Agent 持有商品与知识检索工具，售后 Agent 持有订单与四类办理工具，投诉升级走安抚 + 工单，信息不足时先追问。

四类意图对应不同的成功判据：售前要求推荐有依据、库存真实；售后要求不误操作、可审计、重复提交不重复扣款；投诉要求先处理情绪、再给可执行方案；澄清要求问清订单号、金额、时间等关键实体后再分流。Router 同时输出情绪标签（angry / anxious / frustrated / neutral / positive），非平静情绪在进入专业 Agent 前先加安抚前缀。

### 2.3 功能需求

| 模块 | 需求与验收 |
|---|---|
| 客服对话 | LangGraph 多 Agent 编排，Router 分流售前/售后/投诉/澄清，思维链过程可视化 |
| 售前 | 商品咨询、智能推荐、查库存；`[n]` 角标引用可溯源 |
| 售后 | 订单与物流查询；退款只读预检；改址、拦截、退换三类两段式门控；投诉升级生成工单 |
| 知识库 | 43 篇检索、`[n]` 角标、切片编辑保存即生效 |
| 多模态与开放 | 商品图文案、语音输入；MCP 暴露 4 个工具 |
### 2.4 非功能需求

| 编号 | 类别 | 要求 | 实现与证据 |
|---|---|---|---|
| NFR-01 | 可溯源 | 每条知识型回答能回到原文 | system 注入带编号片段，`/v1/rag/search` 同源回查 |
| NFR-02 | 安全 | 模型不得直接执行资金操作 | 后端校验 + 一次性令牌 + 用户确认 + 幂等 |
| NFR-03 | 可控 | 单轮工具调用不得无限循环 | `MAX_STEPS=5`，超限返回明确错误 |
| NFR-04 | 可用 | 缺密钥、缺索引、上游故障时不白屏；回答逐字呈现 | 中文错误 JSON + 降级；SSE `step` / `delta` / `done` |
| NFR-05 | 可维护 | 新增工具不改循环；索引与种子数据可复现 | 全局注册表；`pipeline build`、`seed_store` |
| NFR-06 | 成本 | 嵌入与语音不产生额外 API 费用 | fastembed 本地嵌入，Web Speech 浏览器识别 |

### 2.5 约束与不做的事

接入规范要求后端服务仅作为 AI 能力的接入层，因此所有模型调用、密钥读取、检索与工具执行都放在 FastAPI，前端只做界面与协议转换。项目按单机部署设计，不引入账号体系、多租户与权限模型。明确不做的功能包括真实平台授权与资金流、RPA 自动回复、跨渠道消息聚合（微信 / 电话 / 邮件）、LoRA 微调、暗色模式与 TTS；第 8 章把值得继续做的部分列入路线图，并标注「未实现」。

---

## 3 系统架构设计

### 3.1 分层架构

系统分四层：浏览器界面、Next.js 同源代理、FastAPI AI 接入层、外部模型与本地索引。前端永远不直连模型 API，浏览器也永远不直连 8000 端口；所有 `/api/*` 请求经 Next.js 同源代理转发到 FastAPI。

```
浏览器  Next.js 16  /chat /kb
  │  流式 Markdown · 多 Agent 面板 · [n] 引用 · 图片/语音
  ▼  同源 /api/* 代理（浏览器不直连模型）
FastAPI  backend/app/    AI 能力唯一接入层
  ├─ api/        agent · vision · sessions · kb · data
  ├─ agent/      LangGraph StateGraph（Router→售前/售后/投诉→终审）+ 工具注册表
  ├─ rag/        分块 → 嵌入 → LanceDB → BM25+向量 RRF
  ├─ store       SQLite 会话库 + 30 天经营种子库
  └─ mcp_server/ 独立进程（stdio，4 工具，复用注册表）
  ▼
DeepSeek Chat（文本 + function calling）
GLM-4V-Flash（商品图，可选）
```

分层带来的直接好处是密钥只存在于 `backend/.env`。浏览器拿不到 `DEEPSEEK_API_KEY`，前端代码里也没有任何模型端点。即使有人打开开发者工具，也只能看到同源 `/api/*` 请求。

### 3.2 一次请求的数据流

客户请求经同源代理进入 FastAPI，由 LangGraph 编排分流到售前/售后/投诉/澄清。下面的流程覆盖主路径与工具回填分支。

```
用户输入
  → Next.js /api/agent（同源代理；另有 /api/v1/* 代理会话与溯源）
  → FastAPI /v1/agent/chat（SSE）
  → LangGraph router：DeepSeek json_object 返回 {intent, confidence, sentiment}
       presales   → 售前 Agent（product_lookup + kb_search）
       aftersales → 售后 Agent（order_lookup + 4 类办理 + kb_search）
       escalation → 投诉方案（安抚 + 摘要 + 建议 + 话术）
       clarify    → 直接追问，不进工具
  → specialist：最多 5 轮 tool_calls
        → 工具结果回填 tool message（轨迹随 done 下发）
  → review：无工具证据拒答；有命中但缺 [n] 告警
  → SSE delta 流式文本 → done（含 citations、router、thought_chain）
  → 前端渲染多 Agent 面板、订单卡、[n] 角标
```

RAG 检索在请求进入上游前完成，命中片段前置到 system；`/v1/chat/completions` 作为独立的 RAG 问答接口保留，供评测与外部调用，前端主链路统一走 `/v1/agent/chat`。Agent 每轮非流式调用以完整拿到 `tool_calls`，最终答案才按 8 字符块通过 `delta` 推送。

### 3.3 技术选型

| 层 | 选型 | 版本 | 选择理由 |
|---|---|---|---|
| 前端 | Next.js + React + TypeScript + Tailwind + Vercel AI SDK | 16.4.2 / 19.3.1 / 6.0.3 / 3.4.19 / 7.0.148 | App Router 与同源代理成熟；SSE 由自研 `agentRun` 解析，不依赖框架状态机 |
| 后端 | Python + FastAPI + uvicorn | 3.12 / 0.115+ / 0.32+ | 与 RAG、Agent、MCP 同语言，接入层边界清晰 |
| AI 能力 | DeepSeek Chat；GLM-4V-Flash（可选） | OpenAI 兼容接口 | 中文与 function calling 稳定；视觉走免费档 |
| 检索 | fastembed BGE-small-zh + LanceDB + jieba BM25 | 512 维 / 0.40+ / k1=1.5 | 零密钥本地嵌入，嵌入式向量库，双通道同进程融合 |
| 协议与存储 | FastMCP stdio；SQLite | 1.x；stdlib | Inspector 可测；会话与种子库零部署 |

### 3.4 关键架构决策

| 编号 | 决策 | 理由 | 代价 |
|---|---|---|---|
| D1 | LangGraph StateGraph 编排，不手写多 Agent 循环 | Router 分流、专业 Agent、终审是显式状态图；多分支与状态合并交给框架，checkpointer 可替换 | 引入框架版本约束（锁定 0.2.8） |
| D2 | `backend/app/` 分层包结构 | api / agent / rag / store 职责分离，加工具不污染入口 | 文件数与导入路径变长 |
| D3 | BM25 + 向量 RRF 融合 | 规则依赖关键词，口语依赖语义，单通道会漏 | 两路候选与融合需自实现 |
| D4 | MCP 独立进程 stdio | 不与 FastAPI 端口冲突，Inspector 可直接连 | 进程生命周期需单独管理 |
| D5 | Agent 步骤可视化 | 工具调用是信任来源，也是体验差异 | 前端需解析结构化 summary |
| D6 | 评测 v2 按引用有据性评分 | 裸模型常识题已很强，优势须在防编造与可溯源维度评 | 需设计 15 题与裁判口径 |

---

## 4 AI 技术方案

### 4.1 LLM 与技术组件选型理由

选型的第一原则是**能力边界与接入层边界一致**。文本、视觉、嵌入三类能力分别选型，不追求一个模型包打天下；每一类都保留可替换实现，避免被单一供应商锁死。

文本模型选 DeepSeek Chat。它提供 OpenAI 兼容接口，`tools` 参数与 `tool_calls` 返回结构稳定，适合 LangGraph 中按节点组织的工具调用；中文表达与技术术语准确，退款、物流、平台规则这类语境不需要额外微调；按 token 计费，演示与评测成本可控。备选是 GLM-4-Flash 与 GPT-4o-mini，前者作为免费兜底，后者成本更高且对本地化规则无额外优势。

视觉模型选 GLM-4V-Flash。DeepSeek 文本模型没有视觉能力，商品图必须先转成属性文本。GLM-4V-Flash 有免费档，接口格式与 OpenAI 兼容，返回 JSON 后可直接进入 `copywriting` 工具。它是可选链路，未配置 `VISION_API_KEY` 时返回 400 中文提示，不影响文本与 Agent 主链路。

嵌入选 fastembed 的 BGE-small-zh-v1.5，512 维，本地运行。理由有三条：不需要嵌入 API 密钥，评审拉下仓库即可重建索引；中文语义检索质量足够支撑 43 篇语料的 top-4 召回；离线可复现，不受网络与限流影响。需要更大上下文时可用 `EMBED_PROVIDER=siliconflow` 切到 BGE-M3，代价是引入密钥与网络依赖。

向量库选 LanceDB。演示规模只有几十个切片，Milvus、Postgres/pgvector、Redis 都带来额外部署与运维成本。LanceDB 以嵌入式方式与 Python 同进程，索引落盘为 `data/index/local/chunks.lance`，重建命令一条，评审可复现。

关键词通道选 jieba 加自实现 BM25，而不是 Elasticsearch。规则条文里「保证金」「体验分」「直通车」这类专有词，分词后命中很直接；BM25 的 k1 与 b 可调，代码不足百行，和向量通道共享同一批候选，RRF 融合不需要跨服务调用。

编排层选 LangGraph StateGraph，不引 Dify/FastGPT。多 Agent 分流、共享状态、可替换 checkpointer 正是 LangGraph 的主场；如果手写循环，分支路由、状态合并与会话恢复都要自己维护，收益低于框架成本。低代码平台会让「自研 Agent」这一叙事失效，工具循环、事件流与错误处理也会被包进黑盒，因此不选。当前图结构只有 6 个节点、7 个客服工具（按工具位 8 个），版本锁定在 0.2.8，升级风险可控。

| 组件 | 备选 | 不选的原因 |
|---|---|---|
| DeepSeek Chat | GPT-4o-mini、GLM-4-Flash | 成本更高，或 function calling 与中文稳定性未验证 |
| GLM-4V-Flash | GPT-4V | 需要额外付费，商品图任务不需要更强视觉推理 |
| fastembed 本地嵌入 | OpenAI Embedding、BGE-M3 云 | 引入密钥与网络依赖，43 篇语料本地已够 |
| LanceDB | FAISS、Chroma、Milvus | 需额外服务或缺少持久化，演示规模过重 |
| LangGraph StateGraph | 手写循环、Dify | 手写要自维护分支与状态恢复；Dify 黑盒削弱可控性与自研叙事 |
| FastMCP stdio | HTTP MCP | 本地进程更简单，Inspector 直接可用 |

### 4.2 Prompt 设计

Prompt 分四类资产：RAG 注入模板、Agent 系统提示、意图分类提示、视觉文案提示。四类都遵守同一组约束：角色明确、输出结构固定、缺依据时允许说「不知道」、不把内部实现细节暴露给用户。

RAG 注入模板在检索命中后前置为 system 消息。片段带编号、标题、分类与来源，回答要求句末标注角标，检索不足时明确说「知识库未覆盖」。

```
以下是内部知识库的检索结果，仅用于参考回答：

[1] 《DSR 评分规则解读》（分类：平台规则，来源：知识库）
<片段原文>

[2] 《体验分与店铺权益》（分类：账号与体验分，来源：知识库）
<片段原文>

要求：引用依据时在句末标注 [1][2] 形式的角标；
如果检索结果不足以回答问题，请明确说明"知识库未覆盖"，不要编造。
```

Agent 系统提示只保留行为原则，不写具体业务规则。业务规则放在后端工具里，模型无法通过提示词绕过校验。

| 提示词 | 关键约束 | 设计意图 |
|---|---|---|
| Agent system | 先查工具再建议；数字与规则带角标；给可执行下一步 | 把「查证」放在「表达」之前 |
| 情绪前缀 | 非平静情绪在用户消息前加「先安抚」提示 | 投诉与焦虑场景先处理情绪再办事 |
| 意图分类 | 四类意图 + 置信度 + 情绪标签，json_object 强制 JSON，温度 0 | 输出可解析，路由稳定，非法值降级 clarify |
| 视觉文案 | 标题 30 字内、3 至 5 个卖点、一句短描述、JSON 字段固定 | 直接把模型输出接到 UI 与 copywriting |
| RAG 注入 | 编号片段 + 角标要求 + 未覆盖声明 | 让引用可回查，让拒答有出口 |

意图分类是唯一使用 `temperature=0` 的调用。它不需要创造力，只需要稳定复现同一路由。分类失败或返回非法意图时不抛错，降级为 `clarify`，先追问订单号、金额、时间等关键实体再分流；这条降级路径保证意图服务故障不会让整个对话不可用。

### 4.3 Agent 与 LangGraph 编排

Agent 内核是一张 `StateGraph`，共 6 个节点：`router`、`clarify`、`presales`、`aftersales`、`escalation`、`review`。路由入口固定，售前 / 售后 / 投诉三个 specialist 统一汇入终审，澄清直接结束。

```
START → router ─┬→ clarify   → END
                ├→ presales   → review → END
                ├→ aftersales → review → END
                └→ escalation → review → END
```

`router` 用 `json_object` 强制模型输出 `{intent, confidence, sentiment}`，非法意图回落 `clarify`。三个 specialist 节点内部各跑一个受 `MAX_STEPS=5` 约束的工具循环：每轮把当前消息与该 Agent 的工具 Schema 发给 DeepSeek，有 `tool_calls` 就执行并回填 `tool` 消息，没有就把 `content` 作为该节点输出。售前只拿商品与知识工具，售后只拿订单与办理工具，职责隔离在工具集层面完成，而不是靠提示词约束。

```
# specialist 节点内部（售前/售后各自持有不同工具集）
for step in 1..MAX_STEPS:
    resp = DeepSeek(messages, tools=本 Agent 的工具集, stream=false)
    if resp.tool_calls:
        for call in resp.tool_calls:
            result = REGISTRY[call.name].call(call.args)   # 超过 4000 字符截断
            trace.append((call.name, summary(result)))     # 随 done 下发到多 Agent 面板
            messages.append(tool_message(call.id, result))
        continue
    return resp.content
emit error("已达最大工具调用步数 5")
```

`review` 节点做两道硬校验：本轮没有任何工具证据、且回复不是追问式 → 强制替换为拒答；有知识库命中但答案缺 `[n]` → 记录警告日志。追问判定按「请提供 / 麻烦 / 需要您」等标记，避免把正常的澄清回复误伤成拒答。

会话状态由 `SqliteSaver` 持久化到 `data/checkpoints.db`，`thread_id` 与前端 `sessions.activeId` 全链路一致，刷新或换实例仍能恢复。`SqliteSaver` 的异步方法未实现，`graph.py` 用 `asyncio.to_thread` 适配层代理同步方法后再 `compile(checkpointer=...)`。

| SSE 事件 | 载荷 | 前端行为 |
|---|---|---|
| `delta` | `{text}` | 追加到当前消息，逐字渲染 |
| `done` | `{citations, router, thought_chain, kb_hits}` | 结束加载态；挂载引用角标与意图 chip；用 `thought_chain` 渲染「多 Agent 处理过程」面板 |
| `error` | `{message}` | 内联错误提示，保留已输出内容 |

工具调用不逐条推事件。专家节点执行完后，把工具名与关键返回字段写进 `thought_chain`，随 `done` 一次下发；前端据此渲染专家接手、handoff、工具轨迹与终审裁决，避免工具耗时抖动导致半成品卡片。

注册表共 10 个工具：7 个客服工具（`kb_search`、`product_lookup`、`order_lookup`、`refund_flow`、`modify_address`、`intercept_logistics`、`return_exchange`），其中 `kb_search` 售前售后共用，按工具位算售前 2 + 售后 6；另 3 个是运营向能力（`data_query`、`copywriting`、`policy_check`），保留在注册表并经 MCP 暴露，不参与客户主链路。客服工具按职责分三组：知识检索、商品/订单查询、办理组；查询走 `DataProvider`；办理组中的改址/拦截/退换采用两段式协议，`refund_flow` 只读预检。MCP 共暴露 4 个工具（`kb_search` + 3 个运营向）。

| 工具 | 归属 | 参数 | 返回 | 用途 |
|---|---|---|---|---|
| `kb_search` | 售前 + 售后 | query | top-3 片段（标题、分类、正文 400 字） | 知识库检索，回答引用来源 |
| `product_lookup` | 售前 | keyword | 价格、库存、上下架、低库存提示 | 商品与库存查询 |
| `order_lookup` | 售后 | order_id?, status? | orders[] + aftersales[] | 订单与售后状态查询 |
| `refund_flow` | 售后 | action, order_id, amount? | preview / violations | 退款资格预检（只读，不执行） |
| `modify_address` | 售后 | action, order_id, new_address?, token? | preview、token、receipt | 两段式改收货地址 |
| `intercept_logistics` | 售后 | action, order_id, token? | preview、token、receipt | 两段式拦截物流 |
| `return_exchange` | 售后 | action, order_id, return_type?, reason?, token? | preview、token、receipt | 两段式退换货建单 |
| `data_query` | MCP | query | GMV、订单、访客、转化率、退款率、热销品、流量来源 | 经营快照，带 source 标明数据来源 |
| `copywriting` | MCP | product_name, selling_points | title、short_desc、bullet_points | 商品文案生成 |
| `policy_check` | MCP | scenario | risk_level、suggestion | 场景合规检查，内部走检索 |

工具异常不抛给前端。未知工具名、参数缺失、后端业务拒绝都转成可读字符串回填给模型，模型可以据此改写回答或换一条路径。这条约定让单次工具失败不会中断整条 SSE。

实测案例：「SO20261027011 的退款被拒了，为什么？我该怎么办？」。Router 判为售后，售后 Agent 先调 `order_lookup` 拿订单与售后单状态并渲染订单卡，再调 `kb_search` 检索退款/售后政策，必要时调 `refund_flow(validate)` 做金额与售后期只读校验；回答给出受阻原因、证据清单与订单页重新申请/申诉路径。多轮工具调用由模型在 specialist 节点内自行决定，LangGraph 只约束可用工具集与最大步数。

### 4.4 RAG 检索与 90% 评测

#### 4.4.1 语料与索引管线

语料是 43 篇 Markdown，覆盖 10 个类目。每篇先解析 frontmatter，再做文本清洗，然后按段落累积到 800 字符切块，块间重叠 200 字符。重叠的作用是避免一条规则被切断后，前半句在上一块、后半句在下一块，检索只命中半条。

```
原始 .md
  → frontmatter 解析（title / source / url / category）
  → 清洗（空行、重复标点、页眉页脚）
  → 分块（目标 800 字符，重叠 200）
  → fastembed BGE-small-zh-v1.5（512 维，batch=32）
  → LanceDB 持久化（data/index/local/chunks.lance）
```

索引构建是幂等的。`python -m backend.app.rag.pipeline build` 每次从 `data/raw` 全量重跑，覆盖同名表。评审可以删掉 `data/index` 后从零重建，不依赖任何预置二进制。

#### 4.4.2 混合检索

检索有两条通道，各自取前 2k 个候选，再用 RRF 融合。

向量通道把查询嵌入后做余弦相似度检索。它擅长处理口语化表达，比如「客户老拿这个说事」与「DSR 评分」之间的语义关联。关键词通道用 jieba 分词，带字符 bigram 兜底，自实现 BM25，参数 k1=1.5、b=0.75。它擅长专有词与数值型条文，比如「保证金」「7 天售后期」「直通车」。

融合公式为 `score(d) = Σ 1 / (60 + rank_i(d))`，k 取 60。RRF 不比较两路分数的绝对值，只比较排名，避免向量相似度与 BM25 分数量纲不一致的问题。默认返回 top-4；`kb_search` 工具只取 top-3，减少 tool message 长度。

RRF 之后还有一层轻量 rerank：对 top-8 按 `0.50×RRF 归一 + 0.35×查询词覆盖率 + 0.15×标题/类目命中` 重排（`RAG_RERANK=0` 可关），并用 `RAG_MIN_RELEVANCE=0.30` 过滤——低于阈值的切片丢弃，全低分时返回空列表让上层敢拒答。检索排序质量由 `python -m backend.app.rag.retrieval_metrics` 报告 Hit@k 与 MRR。

#### 4.4.3 生成端注入

命中片段按 RRF 顺序编号，注入 system。编号顺序与 `/v1/rag/search` 返回顺序完全一致，这是引用能回查的前提。请求体带 `rag=false` 时跳过注入，评测脚本用这个开关做有 RAG 与无 RAG 的对照。

#### 4.4.4 评测结果

评测分两版。v1 是 20 题通用对比，0/1/2 分制，满分 40；v2 是 15 题引用有据性评分，要求「正确 + 有引用 + 引用与原文一致」，满分 30。

| 版本 | 组别 | 总分 | 均分 | 说明 |
|---|---|---|---|---|
| v1（20 题） | 有 RAG | 26 / 40 | 1.30 | 5 题因上游限流记为 -1，未计入有效对比 |
| v1（20 题） | 无 RAG | 23 / 40 | 1.15 | 通用常识题裸模型已能答对，差距有限 |
| v2（15 题） | 有 RAG | 29 / 30 | 1.93 | run3，裁判上下文与生成端对齐 |
| v2（15 题） | 无 RAG | 30 / 30 | 2.00 | 仅 Q15 语料空白题裸模型靠常识得分 |

v2 迭代过三轮，过程比结论更有信息量。

| 轮次 | 改动 | 有 RAG | 无 RAG | 失败题 |
|---|---|---|---|---|
| run1 | 基线，裁判只读片段前 300 字 | 27 | 30 | Q3 标题字符数、Q5 FABE、Q11 退款率 |
| run2 | 新增 3 篇语料，语料达 **43 篇** | 28 | 29 | Q5 裁判误伤、Q15 随机波动 |
| run3 | 裁判上下文改为完整原文，与生成端同序 | **29** | **30** | 仅 Q15 |

run1 的 Q3 与 Q11 是真实语料空白：模型诚实说「知识库未覆盖」，裁判按「无确切答案」给 1 分。补入标题字符限制与退款率后果两篇后，两题稳定拿到 2 分。这说明补语料的有效方向是补**数值型规则原文**，不是补方法论文章。

Q5 是评测 bug，不是产品 bug。生成端拿到完整 chunk，裁判端只拿到前 300 字，FABE 的 3C 认证示例恰好在 300 字之后，裁判看不到模型实际看到的内容，把正确引用误判为「超出片段」。把裁判上下文改成完整原文并对齐编号后，Q5 恢复 2 分。

Q15 是当前唯一真实语料空白：满减与店铺券能否叠加。RAG 组如实回答「知识库未覆盖」并给出相关引用，行为正确但不给确定规则；无 RAG 组凭预训练常识给出平台通用规则，裁判给 2 分。这题恰好说明 RAG 的价值不在公开常识，而在私有数据、新鲜数据、防编造与可溯源。

#### 4.4.5 检索质量自测

`python -m backend.app.rag.selftest` 跑 10 条查询，覆盖 10 个类目，判定标准是 top-3 中至少出现一次期望类目。

| 指标 | 结果 | 阈值 |
|---|---|---|
| 通过条数 | **9 / 10** | ≥ 8 / 10 |
| top-3 相关率 | **90%** | ≥ 80% |
| 未通过项 | 1 条，类目边界模糊导致 top-3 落在相邻类目 | 记录，不隐藏 |

90% 是检索层的自测，不是端到端答案准确率。它证明混合检索在 43 篇语料上可用，不证明所有回答都正确；端到端质量由 v1 与 v2 两套评测共同约束。

### 4.5 多模态

多模态有两条链路：商品图理解与语音输入。两条都属于输入侧增强，不改变 Agent 与 RAG 的主链路。

| 能力 | 实现 | 输入 | 输出 | 降级 |
|---|---|---|---|---|
| 商品图文案 | `POST /v1/vision/caption` → GLM-4V-Flash | `image_url` 或 `image_base64` | title、selling_points、description | 未配 key 返回 400 中文提示，主链路不受影响 |
| 语音输入 | 浏览器 Web Speech API | 麦克风，`zh-CN` | 文本写入输入框 | 浏览器不支持时按钮隐藏或提示 |

视觉端点的提示词要求返回 JSON，字段固定为 title、selling_points、description。GLM-4V 有时会把 JSON 包在 ```json 代码块里，解析时用正则提取第一个 `{...}` 块；解析失败则返回原文，前端把原文显示在识别结果卡里，不阻塞用户继续编辑。识别结果中的标题会自动回填输入框，用户可以改两个字再发送。

语音走浏览器原生识别，零服务端成本。它解决的是移动端与快捷输入，不参与工具调用，也不做声纹或情绪识别。

### 4.6 MCP 工具暴露

MCP Server 是独立进程，用 FastMCP 的 stdio 传输，启动命令为 `python -m backend.mcp_server`。它从 `backend/app/agent/tools` 的注册表导入实现，暴露 4 个工具：`kb_search`、`data_query`、`copywriting`、`policy_check`。

| 工具 | 参数 | 复用实现 |
|---|---|---|
| `kb_search` | query | RAG 混合检索 |
| `data_query` | query | `DataProvider` 经营快照 |
| `copywriting` | product_name, selling_points | 文案生成 |
| `policy_check` | scenario | 检索 + 风险分级 |

同一份工具实现同时服务两个场景：主链路下由 LangGraph specialist 节点调用，生态场景下由任意 MCP 客户端调用。新增工具只需在注册表注册一次，两个通道同时获得能力。验证命令是 `npx @modelcontextprotocol/inspector python -m backend.mcp_server`，Inspector 中可直接调用 `kb_search` 并看到检索结果。

### 4.7 AI 安全与可控性

安全设计的核心是**不信任模型传参**。模型可以决定「调哪个工具」，但不能决定「校验是否通过」。所有业务规则在后端执行；退款只返回预检结果，改址/拦截/退换才由模型把预览复述给用户并征求确认。

| 控制点 | 机制 | 失败时行为 |
|---|---|---|
| 资金操作 | 改址、拦截、退换货统一 validate → execute；退款只读预检 | 退款返回 preview/violations，不执行；办理类校验不过不签发令牌 |
| 确认 | 一次性令牌，10 分钟有效，订单与金额锁定 | 过期、复用、订单不匹配一律拒绝 |
| 幂等 | 办理类重复 execute 返回既有回执 | 不重复退款，不重复建单 |
| 审计 | 售后单号、订单状态、金额、时间落库 | 可按订单号回查 |
| 引用 | `[n]` 角标 + `/v1/rag/search` 同源回查 | 无覆盖时明确说「知识库未覆盖」 |
| 密钥 | 仅存 `backend/.env`，已 gitignore | 缺 key 返回 400 中文说明，页面不白屏 |
| 参数 | JSON Schema 校验 | 缺参、多参、未知工具返回可读错误 |
| 错误 | 上游错误转中文 JSON，工具异常转字符串回填 | SSE 不中断，模型可自我修正 |

办理类门控的规则表如下。改址/拦截/退换共享同一套骨架，差异只在业务校验函数；退款只走第一段预检，不进入落库。

| 操作 | 第一段校验 | 第二段落库 | 幂等键 |
|---|---|---|---|
| 退款（仅预检） | 订单存在、已付款、未退过、金额 ≤ 实付、7 天售后期内 | 不落库；引导平台订单页自助申请 | 不适用 |
| 改地址 | 订单存在、已付款、未发货 | 更新收货地址 | 订单号 + 地址版本 |
| 拦截物流 | 订单存在、已发货在途、每单限一次 | 标记拦截，写售后记录 | 订单号 + 拦截状态 |
| 退换货 | 订单存在、已确认收货、7 天退货期内 | 生成退换单据，状态「待寄回」 | 订单号 + 单据号 |

### 4.8 优化策略

优化集中在五处：分块、融合、缓存、上下文裁剪、流式与成本。每一条都对应一个具体问题，不做无证据的性能承诺。

| 优化点 | 做法 | 解决的问题 | 可验证结果 |
|---|---|---|---|
| 分块 | 800 字符、200 重叠、按段落边界 flush | 规则条文被切断，检索只命中半条 | 43 篇语料可重建索引 |
| RRF | 两路各取 2k 候选，按排名融合 | 单通道漏召回，向量与 BM25 量纲不一致 | 自测 9/10 = 90% |
| 缓存 | `Retriever` 进程内单例；切片保存后 `invalidate` | 每次请求重复加载索引与 BM25 统计 | 知识库保存后下一次检索即生效 |
| 上下文裁剪 | `kb_search` 每片段 400 字；步骤摘要 120 字；工具结果统一 4000 字截断 | tool message 膨胀，多步循环挤爆上下文 | 7 个客服工具（按工具位 8 个）、5 步上限内稳定 |
| 流式 | 工具阶段非流式解析，最终答案按 8 字符块推送 | 既要完整 `tool_calls`，又要逐字呈现 | 实测 138 段 delta |
| 成本 | 本地嵌入、免费视觉档、步数上限、缺 key 降级 | API 费用与失控循环 | 无密钥也能启动与演示非 AI 页面 |

延迟方面只做结构性优化，不写未测量的毫秒数。检索在请求进入上游前完成，命中才注入；Agent 每轮工具调用都是短请求，最终答案才流式；前端在等待首字时显示处理中状态，工具轨迹随 `done` 挂到面板，而不是空白转圈。这些做法改善的是感知等待，不是伪造吞吐。

---

## 5 核心功能实现

### 5.1 多 Agent 编排与客服对话

客服对话是核心入口。页面顶栏是会话标题与新建会话按钮，下方是消息流。空状态是「不只是聊天，是能把事办完」演示导览：「三条高频任务」3 行（拦截物流 / 售后异常 / 投诉建单，点「开始」直接发送）与 4 张能力卡（售前推荐 / 拦截物流 / 退款受阻 / 投诉升级，每张卡一行场景说明）；右栏「四步把事办完」按客户视角写办事流程。每条 Agent 回复上方有「多 Agent 处理过程」面板（默认折叠，点开可见）：4 个专家花名册（命中高亮）、Router 意图与置信度、`Router → 专家` 的 handoff 行、专家调用的工具轨迹（工具名 + 关键返回字段）与终审裁决（通过 / 拒答 / 追问 / 转人工）；投诉会话还显示工单号、类别与紧急度。消息支持 Markdown、`[1][2]` 角标溯源、复制与重新生成，会话栏支持新建、改名与两步确认删除。

LangGraph 编排在 `backend/app/agent/graph.py`：`intent_router` 用 json_object 强制输出 `{intent, confidence}`，分流到 presales / aftersales / escalation / clarify 四个节点，统一汇入 `review` 终审。售前工具集为 product_lookup + kb_search，售后为 order_lookup / refund_flow / modify_address / intercept_logistics / return_exchange + kb_search，**职责隔离**。终审做两道硬校验：无工具证据强制拒答；有知识库命中但答案缺 `[n]` 记警告日志（幻觉防御）。

数据来自 `DataProvider` 查询种子库：12 个 SKU、20 单种子订单。商品查询返回价格、库存与上下架状态，库存低于阈值时带提示（如儿童保温杯仅 2 件）；订单查询返回状态、物流方与运单号，直接渲染成订单卡。

### 5.2 投诉升级与工单方案

投诉类请求由 Router 判为 `escalation`，进入独立节点。节点用 `chat_json` 把本轮对话结构化成工单：工单号、情况摘要、问题类别、紧急度、建议动作；终审节点再把「已受理 + 工单号」用温和语气回给客户。「多 Agent 处理过程」面板会显示投诉专家接手、类别、紧急度与工单号；页头另有「投诉处理方案」按钮（仅当前会话出现过投诉时显示），可单独触发完整工单卡。

同样的能力另有独立接口 `POST /v1/escalate`，供前端或外部系统单独触发；投诉统计走 `GET /v1/escalation/stats`。这样复杂投诉不必推到系统外排队，处理过程本身也留在会话里可回看。

确定性命中（5.9 节规则 R1–R5）或 escalation 节点产出后，工单经 `backend/app/agent/tickets.py` 持久化到 `data/app.db` 的 `transfer_tickets` 表（60 秒会话幂等），并经 SSE `done` 事件的 `transfer_ticket` 字段回传前端；坐席在 `/workbench` 工作台领取与结单，闭环见 5.12 节。

### 5.3 商家知识库后台

知识库后台是商家侧页面，不是客户入口；客户只在 `/chat` 间接受益。页面展示 43 篇文档与切片列表。点开文档展开切片，正文在 textarea 中可直接编辑。保存时 `PUT /v1/kb/chunks/{id}` 做三件事：重新嵌入该切片、写回 LanceDB、让检索单例失效。下一次提问会重新加载索引，读到新文本，不需要重启服务。

演示路径用《退款率过高的后果与控制》验证：把「类目均值」改成「8%」，保存后回对话问「退款率控制在多少比较安全」，回答出现 8%，`[1]` 仍能溯源到该文档。验证完点「重建索引」，从 `data/raw` 全量重跑，把语料恢复原样。难点不在写入，而在让进程内缓存与 BM25 统计同步失效：`Retriever` 做成单例，保存后 `invalidate_retriever()`，下次 `get_retriever()` 惰性重建。

### 5.4 退款只读预检与受阻诊断

退款是风险最高的操作，但平台订单页已经支持客户自助申请。客服 Agent 不再在对话内执行退款，也不替客户做「确认即退款」；它只负责三件事：查订单与售后状态、解释退款/退货规则、诊断申请被拒或超时等受阻原因，并给申诉/升级路径。

主链路的 `refund_flow` 只暴露 `validate`，不返回令牌、不落库：

```
用户：SO20261027011 的退款被拒了，为什么？我该怎么办？
  → order_lookup(order_id=SO20261027011)：订单 + 售后单状态
  → kb_search("退款 被拒 申诉")：命中退款/售后政策
  → refund_flow(action=validate, order_id, amount)（可选）：只读预检
  → 后端规则：存在 / 已付款 / 未退过 / 金额≤实付 / 7 天售后期
  → ok=true：preview（金额、实付、剩余）；ok=false：violations
  → 模型解释原因、证据清单、订单页重新申请或升级投诉
```

以 011 为例。订单已收货，退款申请状态为「被拒」。Agent 先查订单与售后单，再查政策，回答说明可能原因、需要补充的证据，以及回订单页重新申请、发起申诉或升级投诉的路径；它不会说「我帮你退款」或「已退款」。

正常退款同样走平台自助：用户说「帮我退 80 块」，Agent 可以复述规则、做只读资格预检，但最终动作由客户在订单页完成。`execute` 已从工具 schema 移除，`/v1/refund/*` 路由与 `RefundDialog` 组件已删除。

改地址、拦截物流、退换货仍保留两段式门控：validate 返回 preview 与一次性令牌，用户确认后 execute 落库。退款与这三类操作的分层，是「不越权动钱」与「咨询即办理」之间的边界。

校验失败仍有明确出口。用户要求 001 退 418，`refund_flow(validate)` 返回 `ok=false`，`violations` 为「退款金额 418.0 超过实付金额 159.8」；模型原样转述拒因，并给出按实付整单退或走价保补差价的合规替代。

### 5.5 订单卡与结构化工具结果

`order_lookup` 返回结构化 JSON：`{ok, order_count, orders[], aftersales_count, aftersales[]}`。前端从工具结果中解析 `orders[0]`、`order` 或顶层 `order_id`，渲染成订单卡，展示订单号、买家、商品、实付、状态、物流方与运单号。009 的卡片显示郑\*、不锈钢保温饭盒 ×2、¥178、已发货、圆通速递 YT9182736455102。

订单卡是只读详情，退款不依赖卡片按钮：用户看着订单卡继续说「退 80 块」，Agent 结合上下文里的订单号做只读资格预检，说明金额与剩余可退，并引导客户去平台订单页自助申请；不会在对话里等待「确认」后执行。查询结果与下一步动作在同一个对话里衔接，用户不用重输订单号。

### 5.6 引用溯源

引用链路的关键是「生成用什么，回查就返回什么」。生成端调用 `retrieve(query)` 得到 top-4，按 RRF 顺序编号注入 system；回查端 `GET /v1/rag/search?q=<原问题>&k=4` 调用同一个 `retrieve`，同一个 `top_k`，同一个排序。因此 `[2]` 一定对应生成时看到的第 2 个片段，不会出现「生成时是 A 文档，点开变成 B 文档」。

前端 `MarkdownText` 把 `[1][2]` 预处理成可点角标，点击后 `CitationCard` 在右下弹出，显示标题、分类、来源与原文片段。角标只在有检索上下文时出现；没有命中的回答不会伪造引用。

### 5.7 流式渲染与会话状态

Agent 主链路是**事件级真流式**，一条 SSE 连接内先后发四类事件：`step`（节点/专家进度，如 router 路由、售后专家接手、终审校验）、`step_result`（工具名 + 关键返回摘要 + `ok|error` 状态）、`delta`（终稿按 LLM token 级追加）、`done`（终稿 + 思维链 + 引用）。图执行期间节点通过线程本地发射器把 `step`/`step_result` 写入 `asyncio.Queue`，生成器同时消费队列与等待图任务，因此工具轨迹在调用当下就出现在「多 Agent 处理过程」面板，而不是等 `done` 一次性挂载；终稿由 DeepSeek `stream=True` 逐 token 回传，前端 `agentRun` 按 `requestAnimationFrame` 合批 setState，既不丢字也不因高频渲染掉帧。`thread_id` 从浏览器 → Next 代理 → FastAPI → LangGraph checkpointer 端到端透传，同一会话第二轮能引用第一轮的订单号与上下文。RAG 问答接口保留同构的 SSE 字节流转发，供评测与外部调用。

会话切换有四层防护：debounce 1.5s 延迟 `PUT` 全量覆盖并在切换前 flush；`signature(id, messages)` 与 `savedSigRef` 比对，相同则跳过；`loadingRef` 在加载窗口内禁止 flush；`activeIdRef` 让回调闭包读 ref 而非 state。会话 API 用 `PUT /messages` 覆盖消息，`PATCH` 改标题或模式，`DELETE` 删除；删除是两步确认，自动标题在首条消息发送时写入。

### 5.8 挽单引擎 Save-the-Sale

客户提出退款/退货时，售后链路先走挽单而不是直接退款：`save_sale(action=create, order_id)` 生成 2–4 个替代方案（换尺码 / 换同款 / 延期发货 / 优惠券补偿，模板在 `OFFER_TEMPLATES` 可运营配置），落库 `data/app.db` 的 `save_sale_offers` 表；前端 `OfferCard` 渲染方案卡，点「选这个」或回复关键词（「换 XL」「要优惠券」）由 `detect_reply` 命中 → `accept` 置 `accepted` 并确认换货/延期/补偿，**不执行退款**；明确拒绝（「直接退」「就要退」）→ `reject` 置 `rejected`，才继续原退款链路。方案卡状态与历史消息对齐（同一 assistant 消息 id 绑定卡片，切换会话后状态一致）。HTTP 面：`GET /v1/save-sale/offers`、`POST .../accept`、`POST .../reject`。

### 5.9 确定性转人工规则引擎

转人工不只靠 LLM 意图判断，另有零 LLM、可审计的规则引擎 `escalation.py`：**R1** 显式要求人工、**R2** 愤怒且连续 ≥2 轮、**R3** 同一意图重复 ≥3 轮未解决、**R4** 退款意图且金额 >500 元、**R5** 连续第 3 次低置信 clarify。命中即返回规则名与理由，可直接写入 SSE `step_result` 与思维链；阈值与词典集中在「可运营配置位」。自测 `python -m backend.app.agent.escalation_selftest` 覆盖 5 条规则，**5/5 命中**。

### 5.10 主动服务闭环

被动等问之外，系统可按事件主动触达：`POST /v1/proactive/events` 接入 `logistics_delay` / `refund_failed`，规则层（纯函数、无 IO、可单测）判定四件事——是否打扰、去重键、风险等级、触达对象。硬约束：静默时段 22:00–08:00 延后、同用户 24h 最多 1 次、同 `dedupe_key` 幂等只建一单、物流延迟须 >24h 才播、退款 opt-out 抑制。`low` 风险自动写入会话草稿，`high` 待人工 `approve` 后触达；另有 `GET /v1/proactive/cases`、`POST .../suppress`。草拟优先 LLM，失败降级模板文案。自测 `python -m backend.app.proactive.selftest`：**11/11 PASS**。

### 5.11 经营指标看板

`GET /v1/metrics/dashboard` 只读聚合三个库：`data/app.db`（今日会话、消息、意图分布、转人工率、首响、挽单率）、`data/store.db`（订单/售后基线与 30 日趋势）、`data/proactive.db`（已触达数）。口径不估算不虚构——缺失即 0 且 `degraded=true` 并列出 `degraded_fields`；首响从前端消息 id 时间戳还原。`/overview` 页 `OverviewDashboard` 经同源代理拉取，渲染 KPI、意图分布、日趋势与边界说明。

### 5.12 坐席工作台与工单闭环

转人工不止于话术回执。规则引擎（5.9）或 escalation 节点产出工单后，由 `backend/app/agent/tickets.py` 持久化到 `data/app.db` 的 `transfer_tickets` 表：`create` 对同一 `session_id` 做 60 秒幂等；状态机为 `pending → claimed → resolved`，领取写 `claimed_by/claimed_at`，结单必填 `resolve_note` 并记 `resolved_at`；`list/filter/stats` 供队列与顶部统计。`_invoke_graph` 在进入图前设置线程本地 `CURRENT_SESSION_ID`，结束后复位，避免串会话。

HTTP 面 `backend/app/api/routes_tickets.py` 挂载 `/v1/tickets`：`GET /` 队列（状态/紧急度过滤）、`GET /stats`、`POST /{id}/claim`、`POST /{id}/resolve`。前端 `lib/ticketsClient.ts` 类型化走同源代理 `/api/v1`；`/workbench` 页面渲染队列卡片（规则名、紧急度、摘要、会话号）、状态筛选、领取与结单（备注必填）、待处理/已领取/已结单统计；侧栏与移动导航常驻入口。SSE `done` 事件带 `transfer_ticket`，对话里可见工单号，坐席侧同源可领。

验收：`python -m backend.app.agent.tickets_selftest` **16 项 PASS**；端到端对话「我要转人工」→ `done.transfer_ticket`（`R1_EXPLICIT_HUMAN`）→ 队列总数 +1 → 工作台可见；`node scripts/smoke.mjs` 覆盖 `/workbench`、`/v1/tickets`、`/v1/tickets/stats`。

---

## 6 测试与部署

### 6.1 测试矩阵

测试分六层：静态检查、构建、接口冒烟、检索与效果评测、浏览器验收、关键资金路径。每层都有可执行命令或可复核证据，不靠主观描述。

| 层次 | 内容 | 命令或方法 | 结果 |
|---|---|---|---|
| 静态检查与构建 | tsc、ESLint、next build | `tsc --noEmit`、`lint`、`build` | 三项退出码 0 |
| 接口与会话 | 冒烟接口 + 页面（含工作台）；会话 CRUD | `smoke.mjs`、手工脚本 | **13/13** |
| 检索质量 | 10 条查询 top-3 | `python -m backend.app.rag.selftest` | **9/10 = 90%** |
| 检索指标 | 10 条查询排序质量 | `python -m backend.app.rag.retrieval_metrics` | **Hit@1 90% · MRR 0.925 · 域外拒答 5/5** |
| RAG 效果 | 20 题 + 15 题对照 | `eval.py`、`eval_v2.py` | 26 vs 23；引用有据 29/30 |
| MCP | Inspector 调 4 工具 | `npx @modelcontextprotocol/inspector` | 4 tools 可用 |
| 浏览器验收 | 4 页 × 1440/390 | Playwright | 无横向滚动，console error 为空 |
| 退款路径 | 只读预检 + 平台自助引导 | 001 退 80，预览 80 / 159.8 / 79.8 | 不执行退款，不越权动钱 |
| 转人工规则 | 5 条确定性规则 | `python -m backend.app.agent.escalation_selftest` | **5/5 命中** |
| 工单持久化 | 幂等/领取/结单/状态机 | `python -m backend.app.agent.tickets_selftest` | **16 项 PASS** |
| 工单端到端 | 对话→SSE→队列→工作台 | 「我要转人工」+ `GET /v1/tickets` | `R1_EXPLICIT_HUMAN` 落库，总数 +1 |
| 主动服务 | 去重/静默/频控/风险/降级 | `python -m backend.app.proactive.selftest` | **11/11 PASS** |
| 挽单两段式 | 方案生成→接受/拒绝，不直退 | 对话回归 + `GET /v1/save-sale/offers` | 拒绝后才进退款链 |
| 经营看板 | 三库只读聚合 | `GET /v1/metrics/dashboard` | degraded 字段如实上报 |

### 6.2 结果说明

`tsc`、`eslint`、`next build` 退出码均为 0。冒烟 13/13 覆盖接口与页面（含 `/workbench`、`/v1/tickets`、`/v1/tickets/stats`），脚本对 `/v1/intent` 的 `{message}` 与 `{q}` 契约差异做了兼容。检索自测 9/10，未通过的一条是类目边界模糊。排序质量另用 `retrieval_metrics` 报告：**Hit@1 = 90%（9/10 首位即正确类目）、MRR = 0.925、域外问题拒答 5/5**——低于 `RAG_MIN_RELEVANCE=0.30` 的切片被过滤，全低分时返回空让上层敢说「知识库未覆盖」。端到端评测 v1 为 26 比 23，v2 引用有据性为 29/30。公开常识题裸模型已很强，RAG 的增量在「有据可查、无据敢说不知道、私有数据可注入」，排序层的 rerank（RRF + 覆盖率 + 标题命中）保证高分片段排在前面，阈值保证无据时拒答而不是编造。工单自测 16 项覆盖幂等、状态机与结单必填；端到端「我要转人工」验证规则命中 → `done.transfer_ticket` → 队列 +1。

### 6.3 浏览器端验收

当前提供 1 个客户入口 `/chat`、1 个商家知识库后台 `/kb`、`/overview` 系统概览页与 `/workbench` 坐席工作台；验收用 Playwright 在 1440×900 与 390×844 两个视口复跑页面。首轮暴露的四类问题——横向滚动、退款确认金额空白、聊天内订单卡不渲染、旧会话白屏——均已修复，终检结论为 APPROVE。

| 验收项 | 结果 | 证据 |
|---|---|---|
| `/chat` 1440 与 390 无横向滚动 | 通过 | `scrollWidth == clientWidth` |
| 订单卡与退款预览 | 通过 | 009 卡片展示物流；001 对话内给出 80 / 159.8 / 79.8 预览 |
| 退款预览金额可见 | 通过 | 「退款 ¥80，剩余 ¥79.8」 |
| 投诉场景多 Agent 面板 | 通过 | 投诉 Agent 接手 + 类别/紧急度 + TK 工单号 |
| 坐席工作台队列 | 通过 | `/workbench` 200；`/v1/tickets` 返回落库工单 |
| 四页 console error | 通过 | 均为空数组 |
| 知识库保存与还原 | 通过 | 8% 生效后还原为类目均值 |

### 6.4 部署步骤

项目按双服务部署。Python 服务提供 AI 能力，Next.js 提供界面与同源代理。两个服务都在项目根目录启动，`backend` 作为 Python 包被导入。

```powershell
# 终端 1：Python AI 接入层
pip install -r backend/requirements.txt
Copy-Item backend/.env.example backend/.env   # 填入 DEEPSEEK_API_KEY
python -m backend.app.agent.seed_store        # 生成 30 天种子库（幂等）
python -m backend.app.rag.pipeline build      # 构建 LanceDB 索引
uvicorn backend.app.main:app --port 8000

# 终端 2：Next.js 前端
npm install
npm run build
npm run start                                  # 生产模式，默认 3000
```

打开 `http://localhost:3000`，根路径自动跳转 `/chat`。开发模式用 `npm run dev`。`data/index`、`data/app.db`、`data/store.db`、`backend/.env` 都不入库，首次运行需按上面命令生成。

### 6.5 部署所需的最小变量集

部署最少只需配置 `DEEPSEEK_API_KEY`；`BACKEND_URL`、`AI_BASE_URL`、`DATA_PROVIDER`、`VISION_API_KEY` 均有默认值或可留空。完整变量、默认值与降级行为见附录 B。

### 6.6 降级与容错

| 场景 | 系统行为 | 用户看到 |
|---|---|---|
| 缺 `DEEPSEEK_API_KEY` | 聊天与 Agent 返回 400 | 中文提示「请在 backend/.env 配置后重启后端」 |
| 缺索引或 `store.db` | `retrieve` 返回空；`DataProvider` 回退 mock | 正常聊天，取数返回 mock 样例 |
| 缺 `VISION_API_KEY` | 视觉端点返回 400 | 图片识别失败提示，文本与 Agent 不受影响 |
| 上游限流或 502 | 返回带中文说明的 JSON | 消息内联错误，页面不白屏 |
| 超过 5 步 | 返回明确错误事件 | 「已达最大工具调用步数，请简化问题」 |

### 6.7 已知问题与处置

| 问题 | 影响 | 处置 |
|---|---|---|
| 长会话中模型偶发不调工具，直接给文字结论 | 售后诊断可能不出现订单卡/引用 | 演示用新会话；提示「先查订单和售后单，再查退款政策」 |
| 1440 视口订单详情抽屉覆盖发送按钮 | 鼠标点击受限，Enter 仍可用 | 记录为 UX 待修 |

这些问题是真实存在的，不影响主链路验收，但演示前应知道兜底路径在哪里。

---

## 7 创新点说明

### 7.1 技术创新点

**T1 分层权限与两段式门控。** 退款只做只读预检，执行权留在平台订单页；改址、拦截、退换拆成 validate 与 execute，中间插入用户确认与一次性令牌。模型不持有资金操作执行权，后端不信任模型传参，重复提交走幂等。这把「Agent 能不能动钱」从提示词约束变成结构约束。对应评分点：AI 安全可控 4%、Agent/工作流 8%。

**T2 单注册表双通道。** 工具注册一次，同时服务 LangGraph specialist 节点与 MCP Server（主链路 8 个，MCP 4 个）；新增工具不改编排、不改协议、不改前端。对应评分点：MCP/工具集成 4%、技术方案创新 8%。

**T3 同源引用溯源。** 生成端与回查端共用同一个检索器、同一组参数、同一种排序，`[n]` 编号在两端一致。对应评分点：RAG 6%、AI 大模型集成 8%。

**T4 编辑即生效的商家知识库。** 切片保存后重新嵌入、写回 LanceDB、失效检索单例，下一次提问即读到新文本。对应评分点：RAG 6%、实用性 30%。

### 7.2 应用创新点

**A1 咨询即办理。** 对话里查单、诊断退款受阻、改址、拦截、退换货；退款执行留在平台订单页，办理类敏感操作有门控，回执可核对，用户不用在「问」和「做」之间切换系统。对应评分点：选题创新 10%、实用性 30%。

**A2 客户前台与商家知识库后台闭环。** 客户在 `/chat` 解决问题，商家在 `/kb` 沉淀规则；两端共享同一套检索与工具，改完知识库下一句提问即用上新口径。对应评分点：交互创新 7%、前端工程 10%。

**A3 投诉处理方案。** 复杂投诉不推到系统外，直接在对话里生成情况摘要、建议动作、可复制话术。对应评分点：实用性 30%、选题创新 10%。

**A4 结构化结果直接变界面。** 工具 JSON 不只喂给模型，还渲染成订单卡、退款预览、引用卡，并把工具轨迹写进「多 Agent 处理过程」面板。对应评分点：交互创新 7%、前端工程 10%。

**A5 前端工程的可验收质量。** 前端不是「能跑就行」：TypeScript strict 全量类型检查与 ESLint 9 native flat config 退出码 0；`app/error.tsx`、`global-error.tsx`、`not-found.tsx` 三层错误边界保证渲染异常有可操作出口（重试/回首页）而不是白屏；流式渲染用 `requestAnimationFrame` 合批 setState、消息组件 React.memo，长回答不掉帧；会话切换四层防护（debounce flush、签名比对、loading 窗口禁写、闭包读 ref）消除竞态丢消息；1440/990 与 390 双视口 Playwright 验收无横向滚动、console error 为空。对应评分点：前端工程 10%、交互创新 7%。

**A6 DataProvider 把「种子演示」变成「可换真实数据的产品」。** 所有经营数据查询（订单、商品、售后、快照）统一走 `DataProvider` Protocol，业务代码只依赖契约不依赖存储；`DATA_PROVIDER=sqlite|mock|自定义` 一个环境变量切换数据源，接 MySQL/ERP API 只需实现协议并在工厂注册。这回答了「演示数据怎么变成真实系统」的落地问题：换源不改编排、不改工具签名、不改前端，回执与工具轨迹照常展示。对应评分点：实用性 30%、技术方案创新 8%。

**A7 社会价值：中小商家可负担的智能客服。** 传统智能客服按坐席或按量收费，中小商家既用不起也养不起。店智 Copilot 走「本地部署 + 开源模型接入 + 种子数据可换真实源」路线：LLM 只需一个 API Key，RAG 嵌入用本地 fastembed 不依赖付费向量库，SQLite 单文件存储零运维；咨询即办理把「问完再转人工办」压缩成一问一答，减少客服排队与重复解释；投诉方案生成让新手客服也能按标准口径安抚与升级，降低培训成本；两段式门控与退款只读预检把误操作风险挡在结构层，保护消费者资金安全。对应评分点：实用性 30%、选题创新 10%。

**A8 挽单引擎把「退款流失」变成「留客机会」。** 对标电商挽单实践：退/换诉求先出 2–4 个可点选替代方案（换码/换款/延期/券），接受即登记不执行退款，拒绝才放行原链路——流失率从「一键退」变成可运营漏斗，方案模板与识别规则可配置。对应评分点：实用性 30%、Agent/工作流 8%。

**A9 规则引擎 + 工单工作台 + 主动服务构成企业级运营闭环。** 转人工 5 条确定性规则零 LLM、可审计可自测，命中即落库 `transfer_tickets` 并经 `done.transfer_ticket` 透传；坐席在 `/workbench` 领取与结单（状态机 + 结单必填备注），不是只回一句「已转接」。主动服务按物流延迟/退款失败事件在静默、频控、去重、风险分级约束下触达，低风险自动进会话、高风险人工审批。加上三库只读经营看板，形成「被动办理 → 落库转接 → 主动关怀 → 指标回看」闭环，而不是单点聊天演示。对应评分点：Agent/工作流 8%、AI 安全可控 4%、实用性 30%。

### 7.3 创新点与评分维度映射

| 评分维度 | 权重 | 对应创新点 | 可演示证据 |
|---|---|---|---|
| 选题创新 | 10% | A1、A3 | 退款受阻诊断、投诉处理方案 |
| 技术方案创新 | 8% | T2、T3 | 双通道注册表、同源引用 |
| 交互创新 | 7% | A2、A4 | 两入口、多 Agent 过程面板、订单卡、挽单方案卡 |
| 实用性 | 30% | A1、A2、A3、A6、A8、A9、T4 | 12 段场景、知识库编辑即生效、DataProvider 换源、挽单漏斗、工单工作台、主动服务 |
| AI 大模型集成 | 8% | T3 | 流式回答、结构化输出、角标 |
| Agent/工作流 | 8% | T1、T2、A8、A9 | 8 个客服工具、LangGraph、两段式、规则引擎、工单工作台、主动服务 |
| RAG | 6% | T3、T4 | 90% 自测、v1/v2 评测、溯源 |
| 多模态 | 5% | 4.5 节 | 商品图生成文案、语音输入 |
| AI 安全可控 | 4% | T1、A9 | 令牌、确认、幂等、审计、静默/频控/审批 |
| MCP/工具集成 | 4% | T2 | Inspector 调 4 工具 |
| 前端工程 | 10% | A2、A4、A5 | TS strict、三层错误边界、rAF 合批、双视口、组件化、看板 |

社会价值不是独立计分项，但贯穿 A1、A3、A6、A7、A9：咨询即办理与投诉方案降低商家人力成本，挽单与主动服务减少流失与重复进线，本地部署与可换数据源降低中小商家接入门槛，门控与只读预检保护消费者资金安全。

---

## 8 总结与展望

### 8.1 成果

项目完成了一个可运行的智能客服 Agent，而不是演示用的聊天页。LangGraph 多 Agent 编排（Router→售前/售后/投诉升级→终审）、1 个客户入口 + 1 个商家知识库后台 + 1 个系统概览页 + 1 个坐席工作台、43 篇语料、12 段场景、20 单种子订单、7 个客服工具（按工具位 8 个）、3 个运营向工具（MCP 暴露 4 个）全部落地；退款只读预检，改址/拦截/退换走两段式门控，模型不直接动钱；转人工规则命中即落库，坐席工作台领取结单；RAG 回答带可点角标，检索自测 90%，交付冒烟 13/13，前端构建与类型检查全绿。前端不直连模型，密钥只在 Python 层，工具异常不中断 SSE，缺密钥与缺索引都有降级路径。

### 8.2 局限

**数据是种子数据。** 商品与订单查询读 30 天本地种子库，售后操作作用于 20 单种子订单，不接平台真实授权，不触发真实资金流。`DataProvider` 已插件化，但当前没有接真实源。

**语料以方法论为主。** 43 篇覆盖 10 个类目，数值型平台规则原文仍不足。v2 的 Q15 说明这一点：满减与店铺券叠加规则没有语料，模型只能靠常识。

**评测样本小。** v1 20 题、v2 15 题，裁判是 LLM，存在采样波动与误判，绝对分数不宜过度解读。

**单机与单用户。** 没有账号体系、多租户与云端同步；长会话混合话题时模型偶发跳过工具直接给结论，产品用后端预检/门控校验与多轮确认兜底。

### 8.3 路线图

| 阶段 | 目标 | 关键工作 | 验收 |
|---|---|---|---|
| P6 | 接真实店铺数据 | 实现 `DataProvider` 的 ERP/API 分支，保留 mock 兜底 | 切换 `DATA_PROVIDER` 后经营数据与订单查询走真实源 |
| P7 | 提升 RAG 上限 | ✅ 已完成：轻量 rerank（RRF+覆盖率+标题命中）、相关度阈值拒答、检索指标 `retrieval_metrics`（Hit@k / MRR） | Hit@1 90%、MRR 0.925、域外拒答 5/5，指标可复跑报告 |
| P8 | 长会话可用 | 按 token 预算裁剪历史，工具结果先剥离，再做摘要 | 数百轮会话不撞上下文窗口，刷新可恢复 |
| P9 | 产品化 | 账号、多租户、权限、审计导出、图表可视化 | 多店铺隔离，操作可导出，指标可下钻 |

P8 的长会话压缩目前只是设计储备，未实现；当前采用全量重放，演示规模下简单可靠。

---

## 附录

### 附录 A API 清单

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/health` | 健康检查 |
| POST | `/v1/chat/completions` | RAG 问答，流式 |
| POST | `/v1/agent/chat` | Agent SSE |
| POST | `/v1/vision/caption` | 商品图文案 |
| GET | `/v1/rag/search` | 引用溯源 |
| POST | `/v1/intent` | 意图分类 |
| GET | `/v1/workspace/summary` | 经营概览数据接口（冒烟覆盖，前端已不展示该页面） |
| GET | `/v1/data/orders`、`/products`、`/aftersales` | 三张只读表 |
| GET | `/v1/data/order/{id}` | 订单详情 |
| GET | `/v1/kb/docs` | 文档列表 |
| GET/PUT | `/v1/kb/chunks` | 切片读写 |
| POST | `/v1/kb/rebuild` | 重建索引 |
| GET/POST | `/v1/sessions` | 会话列表/新建 |
| GET/PATCH/DELETE | `/v1/sessions/{id}` | 恢复/改名/删除 |
| PUT | `/v1/sessions/{id}/messages` | 覆盖消息 |
| POST | `/v1/escalate` | 投诉方案 |
| GET | `/v1/tickets` | 转人工工单队列（状态/紧急度过滤） |
| GET | `/v1/tickets/stats` | 工单统计（待处理/已领取/已结单） |
| POST | `/v1/tickets/{id}/claim` | 坐席领取工单 |
| POST | `/v1/tickets/{id}/resolve` | 结单（备注必填） |
| GET | `/v1/save-sale/offers` | 挽单方案列表 |
| POST | `/v1/save-sale/offers/{id}/accept` | 接受挽单（不退款） |
| POST | `/v1/save-sale/offers/{id}/reject` | 拒绝挽单，放行退款链 |
| POST | `/v1/proactive/events` | 主动服务事件接入（幂等） |
| GET | `/v1/proactive/cases` | 主动工单列表 |
| POST | `/v1/proactive/cases/{id}/approve` | 高风险审批并触达 |
| POST | `/v1/proactive/cases/{id}/suppress` | 人工抑制工单 |
| GET | `/v1/metrics/dashboard` | 经营指标看板（只读聚合） |

### 附录 B 环境变量清单

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | 无 | 必填，文本模型与 Agent |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | 上游基址 |
| `DEEPSEEK_MODEL` | `deepseek-chat` | 文本模型名 |
| `RAG_ENABLED` | `true` | 总开关，请求体 `rag` 可覆盖 |
| `EMBED_PROVIDER` | `local` | `local` 或 `siliconflow` |
| `SILICONFLOW_API_KEY` | 空 | 仅 `siliconflow` 时需要 |
| `VISION_API_KEY` | 空 | 缺失时视觉端点返回 400 |
| `VISION_MODEL` | `glm-4v-flash` | 视觉模型名 |
| `VISION_BASE_URL` | `https://open.bigmodel.cn/api/paas/v4` | 视觉上游基址 |
| `DATA_PROVIDER` | `sqlite` | `sqlite` 真查，`mock` 兜底 |
| `AI_BASE_URL` | `http://127.0.0.1:8000/v1` | 前端 provider 基址 |
| `BACKEND_URL` | `http://127.0.0.1:8000` | 同源代理目标 |

### 附录 C 复现命令

```powershell
# 索引与种子数据
python -m backend.app.rag.pipeline build
python -m backend.app.agent.seed_store

# 质量门禁
python -m backend.app.rag.selftest
python -m backend.app.rag.eval
python -m backend.app.rag.eval_v2
python -m backend.app.agent.escalation_selftest
python -m backend.app.agent.tickets_selftest
python -m backend.app.proactive.selftest
npx tsc --noEmit
npm run lint
npm run build
node scripts/smoke.mjs

# MCP
npx @modelcontextprotocol/inspector python -m backend.mcp_server
```

---

_文档版本 v1.6 · 2026-12-25 · 按客户侧智能客服 Agent 重构：LangGraph 多 Agent 编排、1 个客户入口 + 1 个商家知识库后台 + 1 个系统概览页 + 1 个坐席工作台、售前 2 + 售后 6 个主链路工具、四类 Router 意图、转人工工单闭环与冒烟 13/13 口径同步。_
