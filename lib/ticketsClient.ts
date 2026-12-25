/**
 * 转人工工单客户端（坐席工作台）— 走 /api/v1/* 同源代理 → FastAPI /v1/tickets
 *
 * 契约（backend/app/api/routes_tickets.py）：
 *   GET  /v1/tickets?state=&session_id=&limit=  → TransferTicket[]
 *   GET  /v1/tickets/stats                      → TicketStats
 *   GET  /v1/tickets/{ticket_id}                → TransferTicket
 *   POST /v1/tickets/{ticket_id}/claim  {agent} → {ok, ticket}
 *   POST /v1/tickets/{ticket_id}/resolve {note} → {ok, ticket}
 *
 * 错误走统一 problem+json（lib/errors）；本层只做类型与边界校验，不吞错。
 */

import { parseProblem, problemMessage } from './errors';

export type TicketState = 'pending' | 'claimed' | 'resolved';

export interface TransferTicket {
  ticket_id: string;
  session_id: string;
  rule_id: string;
  rule_name: string;
  reason: string;
  category: string;
  urgency: 'low' | 'medium' | 'high' | string;
  summary: string;
  state: TicketState;
  agent_note: string;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
}

export interface TicketStats {
  total: number;
  pending: number;
  claimed: number;
  resolved: number;
  resolve_rate: number;
}

export class TicketApiError extends Error {
  readonly status: number;
  readonly retryable: boolean;

  constructor(message: string, status: number, retryable = false) {
    super(message);
    this.name = 'TicketApiError';
    this.status = status;
    this.retryable = retryable;
  }
}

async function parseBody(res: Response): Promise<unknown> {
  const text = await res.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, {
      cache: 'no-store',
      ...init,
      headers: {
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new TicketApiError('网络异常，工作台暂时不可用', 0, true);
  }
  const body = await parseBody(res);
  if (!res.ok) {
    const problem = parseProblem(body);
    throw new TicketApiError(problemMessage(problem), res.status, problem.retryable);
  }
  return body as T;
}

function isTicket(v: unknown): v is TransferTicket {
  if (typeof v !== 'object' || v === null) return false;
  const t = v as Record<string, unknown>;
  return typeof t.ticket_id === 'string' && typeof t.state === 'string';
}

export async function listTickets(opts?: {
  state?: TicketState | '';
  session_id?: string;
  limit?: number;
}): Promise<TransferTicket[]> {
  const qs = new URLSearchParams();
  if (opts?.state) qs.set('state', opts.state);
  if (opts?.session_id) qs.set('session_id', opts.session_id);
  if (opts?.limit) qs.set('limit', String(opts.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  const data = await request<unknown>(`/tickets${suffix}`);
  if (!Array.isArray(data)) {
    throw new TicketApiError('工单列表响应格式异常', 500, true);
  }
  return data.filter(isTicket);
}

export async function getTicketStats(): Promise<TicketStats> {
  const data = await request<unknown>('/tickets/stats');
  if (typeof data !== 'object' || data === null) {
    throw new TicketApiError('统计响应格式异常', 500, true);
  }
  const d = data as Record<string, unknown>;
  const num = (k: string): number => (typeof d[k] === 'number' ? (d[k] as number) : 0);
  return {
    total: num('total'),
    pending: num('pending'),
    claimed: num('claimed'),
    resolved: num('resolved'),
    resolve_rate: num('resolve_rate'),
  };
}

export async function claimTicket(ticketId: string, agent = '坐席A'): Promise<TransferTicket> {
  const data = await request<{ ok?: boolean; ticket?: unknown; violations?: string[] }>(
    `/tickets/${encodeURIComponent(ticketId)}/claim`,
    { method: 'POST', body: JSON.stringify({ agent }) },
  );
  if (!data?.ok || !isTicket(data.ticket)) {
    throw new TicketApiError(data?.violations?.join('；') || '领取失败', 409);
  }
  return data.ticket;
}

export async function resolveTicket(ticketId: string, note: string): Promise<TransferTicket> {
  const clean = note.trim();
  if (!clean) {
    throw new TicketApiError('结单必须填写处理备注', 400);
  }
  const data = await request<{ ok?: boolean; ticket?: unknown; violations?: string[] }>(
    `/tickets/${encodeURIComponent(ticketId)}/resolve`,
    { method: 'POST', body: JSON.stringify({ note: clean }) },
  );
  if (!data?.ok || !isTicket(data.ticket)) {
    throw new TicketApiError(data?.violations?.join('；') || '结单失败', 409);
  }
  return data.ticket;
}

/** 状态 → 展示徽章语气（与 components/ui/Badge Tone 对齐） */
export const STATE_META: Record<TicketState, { label: string; tone: 'warning' | 'info' | 'success' }> = {
  pending: { label: '待领取', tone: 'warning' },
  claimed: { label: '处理中', tone: 'info' },
  resolved: { label: '已结单', tone: 'success' },
};

export const URGENCY_META: Record<string, { label: string; tone: 'danger' | 'warning' | 'neutral' }> = {
  high: { label: '高', tone: 'danger' },
  medium: { label: '中', tone: 'warning' },
  low: { label: '低', tone: 'neutral' },
};

/** ISO 时间戳 → 本地可读（后端 datetime.now().isoformat() 无时区，按本地解析） */
export function formatTicketTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
