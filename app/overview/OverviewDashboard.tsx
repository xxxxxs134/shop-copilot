'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardBody, CardHeader, CardTitle } from '@/components/ui/Card';
import { EmptyState } from '@/components/ui/EmptyState';
import { Skeleton } from '@/components/ui/Skeleton';
import { parseProblem, problemMessage } from '@/lib/errors';
import { IntentBars } from './IntentBars';
import { TrendChart } from './TrendChart';
import {
  degradedReason,
  formatCurrency,
  formatGeneratedAt,
  formatKpiValue,
  formatNumber,
  parseDashboard,
  sourceLabel,
  type DashboardData,
  type MetricKpi,
} from './metrics';

const LINK_ACTION =
  'inline-flex items-center justify-center rounded-control border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink transition hover:bg-surface-muted';

function KpiTile({ kpi }: { kpi: MetricKpi }) {
  const { text, unit } = formatKpiValue(kpi);
  return (
    <Card className="flex h-full flex-col p-4" data-kpi={kpi.key}>
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-medium text-ink-muted">{kpi.label}</p>
        {kpi.degraded && <Badge tone="warning">降级</Badge>}
      </div>
      <p className="mt-2 flex items-baseline gap-1">
        <span className="text-2xl font-semibold tracking-tight tabular-nums text-ink sm:text-3xl">
          {text}
        </span>
        {unit && <span className="text-xs text-ink-muted">{unit}</span>}
      </p>
      <p className="mt-1.5 truncate text-[11px] text-ink-subtle" title={sourceLabel(kpi.source)}>
        来源：{sourceLabel(kpi.source)}
      </p>
    </Card>
  );
}

function StatRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-xs text-ink-muted">{label}</dt>
      <dd className="text-sm font-medium tabular-nums text-ink">{value}</dd>
    </div>
  );
}

function formatMs(ms: number): string {
  if (ms <= 0) return '—';
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${formatNumber(ms)} ms`;
}

function DashboardSkeleton() {
  return (
    <div role="status" aria-busy="true" aria-live="polite" className="space-y-5">
      <span className="sr-only">正在加载经营指标…</span>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        {Array.from({ length: 6 }).map((_, i) => (
          <Card key={i} className="p-4">
            <Skeleton className="h-3 w-16" />
            <Skeleton className="mt-3 h-7 w-20" />
            <Skeleton className="mt-2.5 h-3 w-24" />
          </Card>
        ))}
      </div>
      <div className="grid gap-5 lg:grid-cols-12">
        <Card className="lg:col-span-7">
          <CardBody className="space-y-4">
            <Skeleton className="h-4 w-24" />
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="space-y-2">
                <Skeleton className="h-3 w-full" />
                <Skeleton className="h-2.5 w-full rounded-full" />
              </div>
            ))}
          </CardBody>
        </Card>
        <Card className="lg:col-span-5">
          <CardBody className="space-y-4">
            <Skeleton className="h-4 w-24" />
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-4 w-full" />
            ))}
          </CardBody>
        </Card>
      </div>
      <Card>
        <CardBody className="space-y-3">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-28 w-full" />
        </CardBody>
      </Card>
    </div>
  );
}

async function requestDashboard(): Promise<DashboardData> {
  const res = await fetch('/api/v1/metrics/dashboard', {
    cache: 'no-store',
    headers: { accept: 'application/json' },
  });
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) {
    throw new Error(problemMessage(parseProblem(body)));
  }
  return parseDashboard(body);
}

function errorMessage(err: unknown): string {
  return err instanceof Error && err.message
    ? err.message
    : '无法连接指标服务，请确认后端已启动后重试';
}

export function OverviewDashboard() {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    requestDashboard().then(
      (result) => {
        if (cancelled) return;
        setData(result);
        setError(null);
        setLoading(false);
      },
      (err: unknown) => {
        if (cancelled) return;
        setData(null);
        setError(errorMessage(err));
        setLoading(false);
      },
    );
    return () => {
      cancelled = true;
    };
  }, []);

  const retry = async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await requestDashboard());
    } catch (err) {
      setData(null);
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  };

  if (loading) return <DashboardSkeleton />;

  if (error) {
    return (
      <Card role="alert">
        <CardBody className="flex flex-col items-start gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <p className="text-sm font-medium text-ink">经营指标加载失败</p>
            <p className="mt-1 break-words text-xs leading-relaxed text-ink-muted">{error}</p>
          </div>
          <Button variant="secondary" size="sm" onClick={() => void retry()}>
            重试
          </Button>
        </CardBody>
      </Card>
    );
  }

  if (!data) return null;

  const isEmpty =
    data.kpis.length === 0 &&
    data.intent_distribution.length === 0 &&
    data.sessions_total === 0 &&
    data.daily_trend.length === 0;

  const reasons = data.degraded_fields.map((field) =>
    field === 'app.db' ? '会话库 app.db 不可读' : degradedReason(field),
  );
  const samples = data.intent_distribution.reduce((sum, item) => sum + item.count, 0);
  const sessionsQuiet = data.sessions_total === 0 && data.sessions_today === 0;
  const trendDays = data.daily_trend.length;
  const totalGmv = data.daily_trend.reduce((sum, p) => sum + p.gmv, 0);
  const avgConv = trendDays
    ? data.daily_trend.reduce((sum, p) => sum + p.conversion_rate, 0) / trendDays
    : 0;
  const avgRefund = trendDays
    ? data.daily_trend.reduce((sum, p) => sum + p.refund_rate, 0) / trendDays
    : 0;

  return (
    <section aria-labelledby="live-heading" className="space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <div>
          <h2 id="live-heading" className="text-sm font-semibold text-ink">
            实时经营指标
          </h2>
          <p className="mt-0.5 text-[11px] leading-relaxed text-ink-subtle">
            由后端从 data/*.db 实时聚合；算不出的项按 0 展示并标注降级，不做估算。
          </p>
        </div>
        <p className="text-[11px] tabular-nums text-ink-subtle">
          数据生成于 {formatGeneratedAt(data.generated_at)}
        </p>
      </div>

      {data.degraded && (
        <div
          role="status"
          className="rounded-card border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-relaxed text-warning"
        >
          部分数据源尚未就绪：{reasons.join('；') || '未知数据源'}。对应指标按 0 展示，数据源就绪后自动恢复。
        </div>
      )}

      {isEmpty ? (
        <Card>
          <CardBody>
            <EmptyState
              title="还没有可统计的经营数据"
              hint="会话库为空，种子库也暂无可用记录；去对话页发起一次咨询后再回来查看。"
              action={
                <Link href="/chat" className={LINK_ACTION}>
                  去对话页
                </Link>
              }
            />
          </CardBody>
        </Card>
      ) : (
        <>
          <ul className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            {data.kpis.map((kpi) => (
              <li key={kpi.key} className="min-w-0">
                <KpiTile kpi={kpi} />
              </li>
            ))}
          </ul>

          <div className="grid gap-5 lg:grid-cols-12">
            <Card className="min-w-0 lg:col-span-7">
              <CardHeader>
                <CardTitle>意图分布</CardTitle>
                <Badge tone="brand">来自会话消息</Badge>
              </CardHeader>
              <CardBody>
                {data.intent_distribution.length === 0 ? (
                  <EmptyState
                    title="暂无意图分布"
                    hint="会话里出现 Router 意图标注后，这里会按意图汇总次数与占比。"
                    action={
                      <Link href="/chat" className={LINK_ACTION}>
                        去对话页发起咨询
                      </Link>
                    }
                  />
                ) : (
                  <>
                    <IntentBars items={data.intent_distribution} />
                    <p className="mt-4 border-t border-line pt-3 text-[11px] leading-relaxed text-ink-subtle">
                      按带 intent 标注的用户消息计数，共 {samples} 条样本。
                    </p>
                  </>
                )}
              </CardBody>
            </Card>

            <Card className="min-w-0 lg:col-span-5">
              <CardHeader>
                <CardTitle>会话服务</CardTitle>
                <span className="text-[11px] text-ink-subtle">来源：app.db</span>
              </CardHeader>
              <CardBody>
                {sessionsQuiet ? (
                  <EmptyState
                    title="还没有会话记录"
                    hint="在对话页发起咨询后，今日会话、平均首响与转人工率会自动统计。"
                    action={
                      <Link href="/chat" className={LINK_ACTION}>
                        去对话页发起咨询
                      </Link>
                    }
                  />
                ) : (
                  <dl className="space-y-3">
                    <StatRow label="今日会话" value={`${formatNumber(data.sessions_today)} 次`} />
                    <StatRow label="累计会话" value={`${formatNumber(data.sessions_total)} 个`} />
                    <StatRow label="消息总数" value={`${formatNumber(data.messages_total)} 条`} />
                    <StatRow
                      label="平均首响"
                      value={`${formatMs(data.avg_first_response_ms)}（${formatNumber(data.first_response_samples)} 个样本）`}
                    />
                    <StatRow
                      label="转人工"
                      value={`${data.transfer_rate.toFixed(1)}%（${formatNumber(data.transferred_sessions)} / ${formatNumber(data.sessions_total)}）`}
                    />
                  </dl>
                )}
              </CardBody>
            </Card>
          </div>

          <div className="grid gap-3 sm:grid-cols-3">
            <Card className="min-w-0 p-4">
              <div className="flex items-start justify-between gap-2">
                <h3 className="text-xs font-medium text-ink-muted">主动服务触达</h3>
                {data.kpis.find((k) => k.key === 'proactive_sent')?.degraded && (
                  <Badge tone="warning">降级</Badge>
                )}
              </div>
              <p className="mt-2 flex items-baseline gap-1">
                <span className="text-2xl font-semibold tabular-nums text-ink">
                  {formatNumber(data.proactive_sent)}
                </span>
                <span className="text-xs text-ink-muted">次</span>
              </p>
              <p className="mt-1.5 text-[11px] leading-relaxed text-ink-subtle">
                {data.kpis.find((k) => k.key === 'proactive_sent')?.degraded
                  ? '主动服务库尚未就绪，按 0 展示，不估算。'
                  : '高危场景经人工审批后成功发送的触达数（contact_log.status = sent）。'}
              </p>
            </Card>

            <Card className="min-w-0 p-4">
              <div className="flex items-start justify-between gap-2">
                <h3 className="text-xs font-medium text-ink-muted">挽单率</h3>
                {data.kpis.find((k) => k.key === 'save_sale_rate')?.degraded && (
                  <Badge tone="warning">降级</Badge>
                )}
              </div>
              <p className="mt-2 flex items-baseline gap-1">
                <span className="text-2xl font-semibold tabular-nums text-ink">
                  {data.save_sale_rate.toFixed(1)}
                </span>
                <span className="text-xs text-ink-muted">%</span>
              </p>
              <p className="mt-1.5 text-[11px] leading-relaxed text-ink-subtle">
                {data.kpis.find((k) => k.key === 'save_sale_rate')?.degraded
                  ? '挽单表 save_sale_offers 尚未建立，按 0 展示，不估算。'
                  : `挽单成功 ${formatNumber(data.save_sale_saved)} / 已发起 ${formatNumber(data.save_sale_offers_total)}。`}
              </p>
            </Card>

            <Card className="min-w-0 p-4">
              <div className="flex items-start justify-between gap-2">
                <h3 className="text-xs font-medium text-ink-muted">售后完结率</h3>
                <Badge tone="neutral">种子基线</Badge>
              </div>
              <p className="mt-2 flex items-baseline gap-1">
                <span className="text-2xl font-semibold tabular-nums text-ink">
                  {data.resolution_rate.toFixed(1)}
                </span>
                <span className="text-xs text-ink-muted">%</span>
              </p>
              <p className="mt-1.5 text-[11px] leading-relaxed text-ink-subtle">
                已完成 {formatNumber(data.aftersales_resolved)} / 售后单{' '}
                {formatNumber(data.aftersales_total)}，种子订单 {formatNumber(data.orders_total)} 单（store.db）。
              </p>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>近 30 天经营基线</CardTitle>
              <Badge tone="neutral">种子数据 · store.db</Badge>
            </CardHeader>
            <CardBody className="space-y-4">
              {trendDays === 0 ? (
                <EmptyState title="暂无趋势数据" hint="种子库 store.db 的 daily_metrics 表尚无记录。" />
              ) : (
                <>
                  <dl className="grid grid-cols-3 gap-3">
                    <div>
                      <dt className="text-[11px] text-ink-muted">{trendDays} 天 GMV</dt>
                      <dd className="mt-0.5 text-lg font-semibold tabular-nums text-ink">
                        {formatCurrency(totalGmv)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-ink-muted">日均转化率</dt>
                      <dd className="mt-0.5 text-lg font-semibold tabular-nums text-ink">
                        {avgConv.toFixed(2)}%
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-ink-muted">日均退款率</dt>
                      <dd className="mt-0.5 text-lg font-semibold tabular-nums text-ink">
                        {avgRefund.toFixed(2)}%
                      </dd>
                    </div>
                  </dl>
                  <TrendChart points={data.daily_trend} />
                  <p className="text-[11px] leading-relaxed text-ink-subtle">
                    来自本地 30 天种子经营数据（{data.daily_trend[0].date} 至{' '}
                    {data.daily_trend[trendDays - 1].date}），用于演示商家经营背景，不代表线上实时成交。
                  </p>
                </>
              )}
            </CardBody>
          </Card>
        </>
      )}
    </section>
  );
}
