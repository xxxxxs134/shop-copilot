import type { ReactNode } from 'react';
import Link from 'next/link';
import { Badge } from '@/components/ui/Badge';
import { Card } from '@/components/ui/Card';
import { cn } from '@/lib/cn';

/**
 * 原 /overview 的仓库事实基线（请求流程 / 质量边界 / 工具注册表 / 演示路线），
 * 下移到看板之后并默认折叠；内容与演示路线完整保留，不做删减。
 */

const SCALE: readonly { value: string; label: string; detail: string }[] = [
  { value: '6', label: '编排节点', detail: 'Router、澄清、售前、售后、投诉、终审' },
  { value: '10', label: '注册工具', detail: '7 个客服工具 + 3 个运营向工具' },
  { value: '43', label: '知识库语料', detail: '覆盖平台规则与售后政策' },
  { value: '20', label: '种子订单', detail: '30 天本地演示数据' },
];

const STAGES: readonly { no: string; name?: string; title: string; desc: string }[] = [
  { no: '01', name: 'Router', title: '判意图', desc: '售前 / 售后 / 投诉 / 澄清，先分流再回答，带置信度与情绪' },
  { no: '02', title: '专家调工具', desc: '单轮命中 1 个专家，工具轨迹与 handoff 留痕' },
  { no: '03', name: 'Review', title: '校验', desc: '无工具证据拒答；有知识命中但缺 [n] 记录告警' },
  { no: '04', title: '回执或引用', desc: '订单卡、售后诊断、TK 工单号、[n] 来源卡片' },
];

const EXPERTS: readonly string[] = ['售前', '售后', '投诉', '澄清'];

const QUALITY_ROWS: readonly {
  label: string;
  value?: string;
  badge?: string;
  detail?: string;
  mono?: boolean;
}[] = [
  { label: '检索自测', value: '90%', detail: '9 / 10' },
  { label: 'RAG 评测 v2', value: '29 / 30', detail: '无 RAG 30/30，增量在私有规则与引用' },
  { label: '交付冒烟', value: '10 / 10' },
  { label: 'tsc · eslint · build', badge: '全绿', mono: true },
];

const TOOL_GROUPS: readonly { label: string; tools: readonly { name: string; mcp?: boolean }[] }[] = [
  {
    label: '客服',
    tools: [
      { name: 'product_lookup' },
      { name: 'kb_search', mcp: true },
      { name: 'order_lookup' },
      { name: 'refund_flow' },
      { name: 'modify_address' },
      { name: 'intercept_logistics' },
      { name: 'return_exchange' },
    ],
  },
  {
    label: '运营向',
    tools: [
      { name: 'data_query', mcp: true },
      { name: 'copywriting', mcp: true },
      { name: 'policy_check', mcp: true },
    ],
  },
];

const DEMO_ROUTES: readonly { no: string; title: string; prompt: string; result: string }[] = [
  {
    no: '01',
    title: '拦截物流',
    prompt: 'SO20261027007 地址填错了，已经发货了，能帮我拦截吗？',
    result: '订单预览 + 二次确认 + 拦截回执',
  },
  {
    no: '02',
    title: '售后异常',
    prompt: 'SO20261027011 的退款被拒了，为什么？我该怎么办？',
    result: '售后状态 + 政策依据 + 申诉建议',
  },
  {
    no: '03',
    title: '投诉建单',
    prompt: '等了一周还没到，太失望了，我要投诉！',
    result: '情绪识别 + TK 工单号 + 处理方案',
  },
];

function ChevronIcon({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <path d="m9 6 6 6-6 6" />
    </svg>
  );
}

function DetailItem({
  title,
  badge,
  defaultOpen = false,
  children,
}: {
  title: string;
  badge?: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  return (
    <Card>
      <details open={defaultOpen} className="group">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-3 rounded-card px-5 py-3.5 [&::-webkit-details-marker]:hidden">
          <span className="flex items-center gap-2">
            <ChevronIcon className="h-3.5 w-3.5 shrink-0 text-ink-subtle transition-transform group-open:rotate-90" />
            <h3 className="text-sm font-semibold text-ink">{title}</h3>
          </span>
          {badge ?? <span className="text-[11px] text-ink-subtle">展开</span>}
        </summary>
        <div className="border-t border-line px-5 py-4">{children}</div>
      </details>
    </Card>
  );
}

export function OverviewDetails() {
  return (
    <section aria-labelledby="facts-heading" className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id="facts-heading" className="text-sm font-semibold text-ink">
          系统事实基线
        </h2>
        <p className="text-[11px] text-ink-subtle">请求流程 · 质量边界 · 工具注册表 · 演示路线</p>
      </div>

      <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {SCALE.map((item) => (
          <li
            key={item.label}
            className="flex items-baseline gap-2 rounded-card border border-line bg-surface px-3 py-2"
          >
            <span className="text-lg font-semibold tabular-nums text-ink">{item.value}</span>
            <span className="text-xs text-ink-muted">{item.label}</span>
            <span className="sr-only">：{item.detail}</span>
          </li>
        ))}
      </ul>

      <div className="space-y-3">
        <DetailItem title="一次请求怎么走" badge={<Badge tone="brand">LangGraph</Badge>} defaultOpen>
          <ol>
            {STAGES.map((stage, index) => {
              const hasNext = index < STAGES.length - 1;
              return (
                <li key={stage.no} className="grid grid-cols-[2rem_1fr] gap-x-3">
                  <div className="flex flex-col items-center">
                    <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-control border border-brand-100 bg-brand-50 text-[11px] font-semibold tabular-nums text-brand-700">
                      {stage.no}
                    </span>
                    {hasNext && <span aria-hidden="true" className="mt-1 w-px flex-1 bg-line" />}
                  </div>
                  <div className={cn('min-w-0 pt-1.5', hasNext ? 'pb-4' : 'pb-0')}>
                    <p className="text-sm font-semibold text-ink">
                      {stage.name && <span className="mr-1 font-mono text-[13px]">{stage.name}</span>}
                      {stage.title}
                    </p>
                    <p className="mt-1 text-xs leading-relaxed text-ink-muted">{stage.desc}</p>
                  </div>
                </li>
              );
            })}
          </ol>
          <div className="mt-4 border-t border-line pt-4">
            <ul className="flex flex-wrap gap-1.5">
              {EXPERTS.map((expert) => (
                <li
                  key={expert}
                  className="rounded-full border border-line bg-surface-muted px-2.5 py-1 text-xs text-ink-muted"
                >
                  {expert}
                </li>
              ))}
            </ul>
            <p className="mt-2.5 text-xs leading-relaxed text-ink-subtle">
              4 个专家常驻，单轮只命中 1 个；谁接手、调了什么、是否放行，面板里都能看到。
            </p>
          </div>
        </DetailItem>

        <DetailItem title="质量与边界" badge={<Badge tone="success">全绿</Badge>}>
          <ul className="space-y-3.5">
            {QUALITY_ROWS.map((row) => (
              <li key={row.label} className="space-y-0.5">
                <div className="flex items-baseline justify-between gap-3">
                  <span className={cn('text-xs text-ink-muted', row.mono && 'font-mono text-[11px]')}>
                    {row.label}
                  </span>
                  {row.badge ? (
                    <Badge tone="success">{row.badge}</Badge>
                  ) : (
                    <span className="text-sm font-semibold tabular-nums text-ink">{row.value}</span>
                  )}
                </div>
                {row.detail && (
                  <p className="text-[11px] leading-relaxed text-ink-subtle">{row.detail}</p>
                )}
              </li>
            ))}
          </ul>
          <p className="mt-4 border-t border-line pt-3.5 text-[11px] leading-relaxed text-ink-subtle">
            演示使用本地 20 单种子数据，售后状态为本地模拟；退款请走平台订单页自助申请，Agent 只做诊断与升级建议。接真实店铺时实现 DataProvider 契约即可。
          </p>
        </DetailItem>

        <DetailItem
          title="工具注册表（10 个）"
          badge={<span className="text-[11px] text-ink-subtle">MCP 暴露 4 个</span>}
        >
          <div className="grid gap-4 md:grid-cols-2">
            {TOOL_GROUPS.map((group) => (
              <div key={group.label}>
                <div className="flex items-baseline justify-between gap-2">
                  <h4 className="text-xs font-semibold text-ink-muted">{group.label}</h4>
                  <span className="text-[11px] tabular-nums text-ink-subtle">
                    {group.tools.length} 个
                  </span>
                </div>
                <ul className="mt-2 flex flex-wrap gap-1.5">
                  {group.tools.map((tool) => (
                    <li
                      key={tool.name}
                      className={cn(
                        'inline-flex items-center gap-1.5 rounded-control border px-2 py-1 font-mono text-[11px] leading-none',
                        tool.mcp
                          ? 'border-brand-200 bg-brand-50 text-brand-700'
                          : 'border-line bg-surface-muted text-ink-muted',
                      )}
                    >
                      {tool.name}
                      {tool.mcp && (
                        <span className="rounded-full bg-brand-100 px-1.5 py-0.5 font-sans text-[10px] font-semibold text-brand-700">
                          MCP
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
          <p className="mt-4 border-t border-line pt-3 text-[11px] leading-relaxed text-ink-subtle">
            MCP 独立进程暴露其中 4 个：<span className="font-mono">kb_search</span> + 3 个运营向工具。
            <span className="font-mono">refund_flow</span> 仅做只读预检，不执行退款。
          </p>
        </DetailItem>

        <DetailItem
          title="演示路线"
          badge={<span className="text-[11px] text-ink-subtle">进入对话页点「开始」即可复现</span>}
          defaultOpen
        >
          <div className="grid gap-3 sm:grid-cols-3">
            {DEMO_ROUTES.map((route) => (
              <Card key={route.no} className="p-0 transition-colors hover:border-brand-200">
                <Link
                  href="/chat"
                  aria-label={`进入客服对话复现：${route.title}`}
                  className="group flex h-full flex-col rounded-card p-4"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold tabular-nums text-brand-600">
                      {route.no}
                    </span>
                    <ChevronIcon className="h-3.5 w-3.5 text-ink-subtle transition-colors group-hover:text-brand-600" />
                  </div>
                  <p className="mt-1 text-sm font-semibold text-ink group-hover:text-brand-700">
                    {route.title}
                  </p>
                  <p className="mt-2 break-words rounded-control bg-surface-muted px-2 py-1.5 font-mono text-[11px] leading-relaxed text-ink-muted">
                    {route.prompt}
                  </p>
                  <p className="mt-auto pt-2 text-[11px] leading-relaxed text-ink-subtle">
                    {route.result}
                  </p>
                </Link>
              </Card>
            ))}
          </div>
        </DetailItem>
      </div>
    </section>
  );
}
