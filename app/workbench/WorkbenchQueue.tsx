/**
 * 坐席工作台 — 转人工工单队列（领取 / 结单 / 过滤 / 统计）
 *
 * 数据源：GET/POST /api/v1/tickets/*（同源代理 → FastAPI → data/app.db transfer_tickets）
 * 由 graph.py escalation_node 在规则命中或模型升级时落库。
 */
'use client';

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardBody } from '@/components/ui/Card';
import { EmptyState } from '@/components/ui/EmptyState';
import { SkeletonCard } from '@/components/ui/Skeleton';
import {
  STATE_META,
  URGENCY_META,
  claimTicket,
  formatTicketTime,
  getTicketStats,
  listTickets,
  resolveTicket,
  type TicketState,
  type TicketStats,
  type TransferTicket,
} from '@/lib/ticketsClient';

type Filter = TicketState | 'all';

const FILTERS: { key: Filter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'pending', label: '待领取' },
  { key: 'claimed', label: '处理中' },
  { key: 'resolved', label: '已结单' },
];

function StatsBar({ stats }: { stats: TicketStats | null }) {
  const items = [
    { label: '待领取', value: stats?.pending ?? '—', tone: 'text-warning' as const },
    { label: '处理中', value: stats?.claimed ?? '—', tone: 'text-info' as const },
    { label: '已结单', value: stats?.resolved ?? '—', tone: 'text-success' as const },
    {
      label: '结单率',
      value: stats ? `${Math.round(stats.resolve_rate * 100)}%` : '—',
      tone: 'text-ink' as const,
    },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4" data-testid="ticket-stats">
      {items.map((it) => (
        <Card key={it.label} className="p-4">
          <p className="text-xs font-medium text-ink-muted">{it.label}</p>
          <p className={`mt-1.5 text-2xl font-semibold tabular-nums ${it.tone}`}>{it.value}</p>
        </Card>
      ))}
    </div>
  );
}

function TicketRow({
  ticket,
  busyId,
  error,
  onClaim,
  onResolve,
}: {
  ticket: TransferTicket;
  busyId: string | null;
  error: string | null;
  onClaim: (id: string) => void;
  onResolve: (id: string, note: string) => void;
}) {
  const [note, setNote] = useState('');
  const [showResolve, setShowResolve] = useState(false);
  const stateMeta = STATE_META[ticket.state] ?? STATE_META.pending;
  const urgency = URGENCY_META[ticket.urgency] ?? URGENCY_META.medium;
  const busy = busyId === ticket.ticket_id;

  return (
    <Card className="p-4" data-ticket-id={ticket.ticket_id} data-state={ticket.state}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm font-semibold text-ink">{ticket.ticket_id}</span>
            <Badge tone={stateMeta.tone}>{stateMeta.label}</Badge>
            <Badge tone={urgency.tone}>紧急度 {urgency.label}</Badge>
            <Badge tone="neutral">{ticket.category}</Badge>
          </div>
          <p className="mt-2 text-sm text-ink">{ticket.summary || ticket.reason || '（无摘要）'}</p>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-subtle">
            <span>规则：{ticket.rule_name}</span>
            <span>会话：{ticket.session_id}</span>
            <span>创建：{formatTicketTime(ticket.created_at)}</span>
            {ticket.resolved_at && <span>结单：{formatTicketTime(ticket.resolved_at)}</span>}
          </div>
          {ticket.agent_note && (
            <p className="mt-1.5 text-xs text-ink-muted" title={ticket.agent_note}>
              备注：{ticket.agent_note}
            </p>
          )}
        </div>

        <div className="flex shrink-0 flex-col items-end gap-2">
          {ticket.state === 'pending' && (
            <Button size="sm" disabled={busy} onClick={() => onClaim(ticket.ticket_id)}>
              {busy ? '领取中…' : '领取'}
            </Button>
          )}
          {(ticket.state === 'pending' || ticket.state === 'claimed') && !showResolve && (
            <Button
              size="sm"
              variant="secondary"
              disabled={busy}
              onClick={() => setShowResolve(true)}
            >
              结单
            </Button>
          )}
          {showResolve && (
            <div className="flex w-56 flex-col gap-2">
              <label className="sr-only" htmlFor={`note-${ticket.ticket_id}`}>
                处理备注
              </label>
              <textarea
                id={`note-${ticket.ticket_id}`}
                className="h-16 w-full resize-none rounded-control border border-line bg-surface px-2 py-1.5 text-xs text-ink placeholder:text-ink-subtle focus:border-brand-500 focus:outline-none"
                placeholder="处理备注（必填）"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={500}
              />
              <div className="flex justify-end gap-2">
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => setShowResolve(false)}>
                  取消
                </Button>
                <Button
                  size="sm"
                  disabled={busy || !note.trim()}
                  onClick={() => onResolve(ticket.ticket_id, note)}
                >
                  {busy ? '提交中…' : '确认结单'}
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>
      {error && (
        <p className="mt-2 text-xs text-danger" role="alert">
          {error}
        </p>
      )}
    </Card>
  );
}

async function fetchQueue(filter: Filter): Promise<{
  tickets: TransferTicket[];
  stats: TicketStats;
}> {
  const [list, stats] = await Promise.all([
    listTickets({ state: filter === 'all' ? undefined : filter, limit: 200 }),
    getTicketStats(),
  ]);
  return { tickets: list, stats };
}

function loadErrorMessage(err: unknown): string {
  return err instanceof Error && err.message ? err.message : '加载工单失败';
}

export function WorkbenchQueue() {
  const [filter, setFilter] = useState<Filter>('all');
  const [tickets, setTickets] = useState<TransferTicket[]>([]);
  const [stats, setStats] = useState<TicketStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  // 与 OverviewDashboard 同款：fetch 在 effect 发起，setState 落在 .then 回调
  useEffect(() => {
    let cancelled = false;
    fetchQueue(filter).then(
      (result) => {
        if (cancelled) return;
        setTickets(result.tickets);
        setStats(result.stats);
        setListError(null);
        setLoading(false);
      },
      (err: unknown) => {
        if (cancelled) return;
        setListError(loadErrorMessage(err));
        setLoading(false);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [filter, reloadToken]);

  const reload = useCallback(() => {
    setLoading(true);
    setListError(null);
    setReloadToken((n) => n + 1);
  }, []);

  const onClaim = useCallback((id: string) => {
    setBusyId(id);
    setRowError(null);
    setActionMsg(null);
    claimTicket(id, '坐席A').then(
      () => {
        setActionMsg(`已领取 ${id}`);
        setBusyId(null);
        setReloadToken((n) => n + 1);
      },
      (err: unknown) => {
        setRowError(loadErrorMessage(err));
        setBusyId(null);
      },
    );
  }, []);

  const onResolve = useCallback((id: string, note: string) => {
    setBusyId(id);
    setRowError(null);
    setActionMsg(null);
    resolveTicket(id, note).then(
      () => {
        setActionMsg(`已结单 ${id}`);
        setBusyId(null);
        setReloadToken((n) => n + 1);
      },
      (err: unknown) => {
        setRowError(loadErrorMessage(err));
        setBusyId(null);
      },
    );
  }, []);

  return (
    <div className="space-y-5" data-testid="workbench-queue">
      <StatsBar stats={stats} />

      <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label="工单状态过滤">
        {FILTERS.map((f) => {
          const active = filter === f.key;
          return (
            <button
              key={f.key}
              type="button"
              role="tab"
              aria-selected={active}
              className={`rounded-control px-3 py-1.5 text-sm transition ${
                active
                  ? 'bg-brand-50 font-medium text-brand-700'
                  : 'text-ink-muted hover:bg-surface-muted'
              }`}
              onClick={() => {
                setLoading(true);
                setFilter(f.key);
              }}
            >
              {f.label}
            </button>
          );
        })}
        <Button size="sm" variant="ghost" className="ml-auto" onClick={reload}>
          刷新
        </Button>
      </div>

      {actionMsg && (
        <p className="text-sm text-success" role="status">
          {actionMsg}
        </p>
      )}
      {listError && (
        <Card className="border-danger/40 p-4">
          <p className="text-sm text-danger" role="alert">
            {listError}
          </p>
          <Button size="sm" variant="secondary" className="mt-3" onClick={reload}>
            重试
          </Button>
        </Card>
      )}

      {loading && !listError && (
        <div role="status" aria-busy="true" className="space-y-3">
          <span className="sr-only">正在加载工单队列…</span>
          <SkeletonCard rows={2} />
          <SkeletonCard rows={2} />
        </div>
      )}

      {!loading && !listError && tickets.length === 0 && (
        <Card>
          <CardBody>
            <EmptyState
              title={filter === 'all' ? '暂无转人工工单' : `没有${FILTERS.find((f) => f.key === filter)?.label}的工单`}
              hint="客户触发转人工规则或模型升级时，工单会自动落入此队列"
              action={
                <Link
                  href="/chat"
                  className="inline-flex rounded-control bg-brand-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-brand-700"
                >
                  去客服对话触发
                </Link>
              }
            />
          </CardBody>
        </Card>
      )}

      {!loading && tickets.length > 0 && (
        <div className="space-y-3">
          {tickets.map((t) => (
            <TicketRow
              key={t.ticket_id}
              ticket={t}
              busyId={busyId}
              error={busyId === t.ticket_id ? rowError : null}
              onClaim={onClaim}
              onResolve={onResolve}
            />
          ))}
        </div>
      )}
    </div>
  );
}

