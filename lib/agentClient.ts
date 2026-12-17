/**
 * Agent 模式 SSE 客户端
 *
 * 协议（与 backend/app/agent/graph.py 对齐，新旧字段双兼容）：
 *   data: {"type":"step","agent":"...","detail":"..."}         — 节点进度（新契约）
 *   data: {"type":"step","tool":"...","args":{...}}            — 工具开始（旧契约，保留）
 *   data: {"type":"step_result","tool":"...","summary":"...","status":"ok|error"} — 工具结果
 *   data: {"type":"delta","content":"..."} / {"type":"delta","text":"..."}        — 流式文本片段
 *   data: {"type":"done","citations":[...],...}                — 结束
 *   data: {"type":"error","message":"...","code":"...","retryable":bool}  — 错误（友好文案）
 */

import { parseProblem, problemMessage } from './errors';

export interface AgentStepEvent {
  type: 'step';
  /** 工具开始（旧契约）：tool + args */
  tool?: string;
  args?: Record<string, unknown>;
  /** 节点进度（新契约）：agent + detail */
  agent?: string;
  detail?: string;
}

export interface AgentStepResultEvent {
  type: 'step_result';
  tool: string;
  summary: string;
  /** 新契约：工具执行状态 ok / error；旧后端缺省视为 ok */
  status?: string;
}

export interface AgentDeltaEvent {
  type: 'delta';
  /** 旧契约字段 */
  text?: string;
  /** 新契约字段（后端同批改为 content，两者兼容读取） */
  content?: string;
}

export interface ThoughtStep {
  agent: string;
  status?: string;
  input?: string;
  output?: string;
  detail?: string;
  /** 流式 step_result 工具结果（前端渐进填充用，done 后由完整 thought_chain 替换） */
  tool?: string;
  summary?: string;
}

/** 路由意图 + 情绪（后端 router 节点产出，chip 与实际路由同源） */
export interface RouterInfo {
  intent: string;
  confidence?: number;
  sentiment?: { label: string; score: number; cues: string[] } | null;
}

export interface AgentDoneEvent {
  type: 'done';
  citations: Array<{ title?: string; category?: string }>;
  thought_chain?: ThoughtStep[];
  /** 知识库命中（供 [n] 引用溯源 → CitationCard） */
  kb_hits?: Array<{ title: string; category: string; text: string }>;
  /** 路由意图（前端回填到 user 消息 chip，与实际分流同源） */
  router?: RouterInfo;
}

export interface AgentErrorEvent {
  type: 'error';
  message: string;
  code?: string;
  retryable?: boolean;
}

export type AgentEvent =
  | AgentStepEvent
  | AgentStepResultEvent
  | AgentDeltaEvent
  | AgentDoneEvent
  | AgentErrorEvent;

/** 解析单行 SSE data；非 data 行 / 空载荷 / 非 JSON 返回 null（容错） */
function parseLine(line: string): AgentEvent | null {
  const trimmed = line.trim();
  if (!trimmed.startsWith('data:')) return null;
  const payload = trimmed.slice(5).trim();
  if (!payload || payload === '[DONE]') return null;
  try {
    return JSON.parse(payload) as AgentEvent;
  } catch {
    // 忽略非 JSON 行（如心跳、注释）
    return null;
  }
}

/**
 * 流式调用 Agent 接口，逐事件 yield。
 * 用法：
 *   for await (const evt of streamAgent('查店铺数据并建议')) { ... }
 */
export async function* streamAgent(
  message: string,
  history: Array<{ role: string; content: string }> = [],
  signal?: AbortSignal,
  threadId?: string,
): AsyncGenerator<AgentEvent> {
  const res = await fetch('/api/agent', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, history, thread_id: threadId }),
    signal,
  });

  if (!res.ok) {
    let errBody: unknown = null;
    try {
      errBody = await res.json();
    } catch {
      // ignore
    }
    throw new Error(problemMessage(parseProblem(errBody)));
  }

  if (!res.body) {
    throw new Error('响应无 body');
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      // 按行拆分，处理跨 chunk 的不完整行
      const lines = buffer.split('\n');
      buffer = lines.pop() ?? '';

      for (const line of lines) {
        const evt = parseLine(line);
        if (evt) yield evt;
      }
    }
    // 末尾无换行的最后一行（部分代理/服务端不补 \n）
    const tail = parseLine(buffer);
    if (tail) yield tail;
  } finally {
    reader.releaseLock();
  }
}
