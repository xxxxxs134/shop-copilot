/**
 * Agent 单轮执行器（从 ChatWindow 抽取，保持组件 <250 LOC）
 *
 * 职责：调 streamAgent 消费 SSE，把步骤/文本增量通过回调推回组件。
 * 状态搬运（setAgentMessages）由调用方实现，本模块不持有 React 状态。
 *
 * 渐进式思考链：
 *   - 新契约 step{agent, detail} → 追加节点行到 thoughtChain（流式中实时可见）
 *   - step_result{tool, summary, status} → 落成工具结果行；
 *     旧契约 step{tool, args} 先建 running 行，结果到达后原地更新
 *   - done 若带完整 thought_chain 则整体替换；不带则保留流式累积，避免面板清空
 */

import { streamAgent } from './agentClient';
import type { RouterInfo, ThoughtStep } from './agentClient';
import type { AgentStep } from '@/components/AgentSteps';

export interface SaveSaleOffer {
  offer_id: string;
  session_id?: string;
  order_id?: string;
  type: string;
  title: string;
  reason: string;
  status: string;
  created_at?: string;
}

export interface SaveSaleCard {
  order_id: string;
  session_id?: string;
  status: string;
  offers: SaveSaleOffer[];
  accepted_offer?: SaveSaleOffer;
}

export interface AgentRunState {
  text: string;
  steps: AgentStep[];
  thoughtChain: ThoughtStep[];
  kbHits: Array<{ title: string; category: string; text: string }>;
  /** 路由意图+情绪（done 时到达，前端回填到 user 消息 chip） */
  routerInfo?: RouterInfo;
  /** 挽单方案卡（done 时到达；无则 null/undefined） */
  saveSale?: SaveSaleCard | null;
}

/** 任意 SSE 字段值 → 可渲染字符串（后端字段偶发非 string 时兜底，避免对象直接进 JSX） */
function asText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || value === undefined) return '';
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

/** 工具参数摘要（流式 running 行展示用，与 AgentSteps 的 argsBrief 同口径） */
function argsBrief(args: Record<string, unknown> | undefined): string {
  if (!args) return '';
  return Object.entries(args)
    .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
    .join(' · ');
}

/** done 事件里的 save_sale 结构校验（仅接受带 offers 的对象；字段缺失兜底为空串） */
function parseSaveSale(raw: unknown): SaveSaleCard | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Record<string, unknown>;
  if (!Array.isArray(r.offers)) return null;
  const text = (v: unknown) => (typeof v === 'string' ? v : '');
  const offers: SaveSaleOffer[] = [];
  for (const item of r.offers) {
    if (!item || typeof item !== 'object') continue;
    const o = item as Record<string, unknown>;
    const offer_id = text(o.offer_id);
    if (!offer_id) continue;
    offers.push({
      offer_id,
      session_id: text(o.session_id),
      order_id: text(o.order_id),
      type: text(o.type),
      title: text(o.title),
      reason: text(o.reason),
      status: text(o.status) || 'pending',
      created_at: text(o.created_at),
    });
  }
  if (offers.length === 0) return null;
  const acceptedRaw = r.accepted_offer;
  const acceptedId =
    acceptedRaw && typeof acceptedRaw === 'object'
      ? text((acceptedRaw as Record<string, unknown>).offer_id)
      : '';
  const accepted_offer = acceptedId
    ? offers.find((o) => o.offer_id === acceptedId)
    : undefined;
  return {
    order_id: text(r.order_id) || offers[0]?.order_id || '',
    session_id: text(r.session_id),
    status: text(r.status) || 'pending',
    offers,
    ...(accepted_offer ? { accepted_offer } : {}),
  };
}

/**
 * 执行一轮 Agent 流式对话。
 *
 * @param message  本轮 user 消息
 * @param history  之前轮次（role/content，不含本轮）
 * @param onUpdate 每次步骤/文本变化回调（调用方替换最后一条 assistant 消息）
 * @param onError  错误回调（含模型返回的 error 事件；AbortError 静默）
 */
export async function runAgentStream(
  message: string,
  history: Array<{ role: string; content: string }>,
  onUpdate: (state: AgentRunState) => void,
  onError: (message: string) => void,
  signal: AbortSignal,
  threadId?: string,
): Promise<void> {
  let text = '';
  let steps: AgentStep[] = [];
  let thoughtChain: ThoughtStep[] = [];
  let kbHits: Array<{ title: string; category: string; text: string }> = [];
  let routerInfo: RouterInfo | undefined;
  let saveSale: SaveSaleCard | null = null;
  let counter = 0;
  // 记录每个步骤的开始时刻，step_result 到达时算出耗时
  const stepStartedAt = new Map<string, number>();
  const emit = () => onUpdate({ text, steps, thoughtChain, kbHits, routerInfo, saveSale });

  try {
    for await (const evt of streamAgent(message, history, signal, threadId)) {
      if (evt.type === 'step') {
        if (evt.agent) {
          // 新契约：Agent 节点进度 → 实时写入 ThoughtChain
          thoughtChain = [
            ...thoughtChain,
            { agent: asText(evt.agent), detail: asText(evt.detail) },
          ];
          emit();
        } else if (evt.tool) {
          // 旧契约：工具开始 → steps（AgentSteps 兜底）+ ThoughtChain running 行
          const id = `step-${counter++}`;
          stepStartedAt.set(id, Date.now());
          steps = [...steps, { id, tool: evt.tool, args: evt.args ?? {}, done: false }];
          thoughtChain = [
            ...thoughtChain,
            {
              agent: 'tool',
              tool: evt.tool,
              detail: argsBrief(evt.args),
              status: 'running',
            },
          ];
          emit();
        }
      } else if (evt.type === 'step_result') {
        const summary = asText(evt.summary);
        const next = [...steps];
        for (let i = next.length - 1; i >= 0; i--) {
          if (next[i].tool === evt.tool && !next[i].done) {
            const startedAt = stepStartedAt.get(next[i].id);
            next[i] = {
              ...next[i],
              summary,
              done: true,
              durationMs: startedAt === undefined ? undefined : Date.now() - startedAt,
            };
            break;
          }
        }
        steps = next;

        // ThoughtChain：把最近一个同名 running 行原地改为结果；无 running 行则追加
        const status = evt.status ?? 'ok';
        const chain = [...thoughtChain];
        let matched = false;
        for (let i = chain.length - 1; i >= 0; i--) {
          const s = chain[i];
          if (s.agent === 'tool' && s.tool === evt.tool && s.status === 'running') {
            chain[i] = { ...s, detail: summary, summary, status };
            matched = true;
            break;
          }
        }
        if (!matched) {
          chain.push({
            agent: 'tool',
            tool: evt.tool,
            detail: summary,
            summary,
            status,
          });
        }
        thoughtChain = chain;
        emit();
      } else if (evt.type === 'delta') {
        // 新旧字段双兼容：新契约 content，旧契约 text
        const chunk = asText(evt.text) || asText(evt.content);
        if (chunk) {
          text += chunk;
          emit();
        }
      } else if (evt.type === 'error') {
        onError(evt.message);
        break;
      }
      if (evt.type === 'done') {
        // 后端随 done 下发完整思考链 + 知识库命中 + 路由意图；
        // thought_chain 缺失时保留流式累积，避免面板突然清空
        if (evt.thought_chain && evt.thought_chain.length > 0) {
          thoughtChain = evt.thought_chain;
        }
        kbHits = evt.kb_hits ?? [];
        routerInfo = evt.router;
        saveSale = parseSaveSale((evt as { save_sale?: unknown }).save_sale);
        emit();
        break;
      }
    }
  } catch (err) {
    // 用户主动停止不作为错误
    if (err instanceof Error && err.name !== 'AbortError') {
      onError(err.message);
    }
  }
}
