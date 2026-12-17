'use client';

import { Fragment, memo, useState } from 'react';
import type { ThoughtStep } from '@/lib/agentClient';
import { cn } from '@/lib/cn';
import { TOOL_ICONS, TOOL_LABELS } from './AgentSteps';

/** 专家花名册：一次请求只会命中其中一个，面板里全部列出、命中的高亮 */
const EXPERTS = [
  { key: 'presales', icon: '🛍️', label: '售前', title: '售前 Agent' },
  { key: 'aftersales', icon: '📦', label: '售后', title: '售后 Agent' },
  { key: 'escalation', icon: '🚨', label: '投诉', title: '投诉 Agent' },
  { key: 'clarify', icon: '❓', label: '澄清', title: '澄清 Agent' },
] as const;

const EXPERT_KEYS = EXPERTS.map((e) => e.key) as readonly string[];

/** 各节点展示名：Router / 专家 / Review，强调「不同角色交接」 */
const AGENT_META: Record<string, { icon: string; label: string }> = {
  router: { icon: '🧭', label: 'Router Agent' },
  presales: { icon: '🛍️', label: '售前 Agent' },
  aftersales: { icon: '📦', label: '售后 Agent' },
  escalation: { icon: '🚨', label: '投诉 Agent' },
  clarify: { icon: '❓', label: '澄清 Agent' },
  review: { icon: '✅', label: 'Review Agent' },
};

/**
 * 多 Agent 处理过程面板。
 * 顶部列出 4 个专家并高亮本轮命中者；Router 与专家之间显示 handoff；
 * 专家步骤展示工具调用轨迹；Review 只给裁决，不重复整段回复。
 *
 * 渐进式：streaming=true 时自动展开、不可折叠，并用 step / step_result 实时追加
 * 节点行与工具结果行（agent='tool'，带 tool/summary/status）；结束后可折叠。
 * 历史消息（streaming=false）默认折叠，流式期间展开过的保持展开。
 */
export const ThoughtChain = memo(function ThoughtChain({
  steps,
  streaming = false,
}: {
  steps: ThoughtStep[];
  streaming?: boolean;
}) {
  const [open, setOpen] = useState(streaming);
  if (steps.length === 0) return null;

  const expanded = streaming || open;
  const specialist = steps.find((s) => EXPERT_KEYS.includes(s.agent));
  const specialistIndex = specialist ? steps.indexOf(specialist) : -1;
  const review = steps.find((s) => s.agent === 'review');
  const refused = Boolean(review?.detail?.includes('拒答'));

  return (
    <div
      className="w-full max-w-[80%] rounded-lg border border-line bg-surface-muted/50 text-xs"
      aria-busy={streaming}
    >
      <button
        type="button"
        onClick={() => {
          // 流式中自动展开且锁定；结束后恢复可折叠
          if (!streaming) setOpen((v) => !v);
        }}
        className={cn(
          'flex w-full items-center gap-1.5 px-3 py-2 text-ink-muted transition',
          !streaming && 'hover:text-ink',
        )}
        aria-expanded={expanded}
      >
        <span className="shrink-0" aria-hidden="true">🧠</span>
        <span className="font-medium">多 Agent 处理过程</span>
        <span className="text-ink-subtle">· {steps.length} 步</span>
        {streaming && (
          <span className="inline-flex items-center gap-1 text-brand-600">
            <span
              className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-brand-500"
              aria-hidden="true"
            />
            处理中…
          </span>
        )}
        {specialist && (
          <span className="rounded-full bg-brand-50 px-1.5 py-0.5 text-[10px] font-medium text-brand-600">
            {AGENT_META[specialist.agent]?.label ?? specialist.agent} 接手
          </span>
        )}
        <span className="ml-auto text-ink-subtle" aria-hidden="true">
          {expanded ? '▾' : '▸'}
        </span>
      </button>

      {expanded && (
        <div className="border-t border-line">
          {/* 专家花名册：4 个角色都在，命中者高亮 */}
          <div className="flex flex-wrap items-center gap-1.5 px-3 py-2">
            <span className="text-[10px] uppercase tracking-wider text-ink-subtle">4 个专家</span>
            {EXPERTS.map((expert) => {
              const active = specialist?.agent === expert.key;
              return (
                <span
                  key={expert.key}
                  title={expert.title}
                  className={cn(
                    'rounded-full border px-1.5 py-0.5 text-[10px]',
                    active
                      ? 'border-brand-600 bg-brand-50 font-medium text-brand-600'
                      : 'border-line text-ink-subtle',
                  )}
                >
                  {expert.icon} {expert.label}
                </span>
              );
            })}
            <span className="ml-auto text-[10px] text-ink-subtle">按意图选 1 个</span>
          </div>

          <ol className="border-t border-line/60">
            {steps.map((step, index) => {
              const tool = step.tool;
              const meta = tool
                ? { icon: TOOL_ICONS[tool] ?? '🔧', label: TOOL_LABELS[tool] ?? tool }
                : AGENT_META[step.agent] ?? { icon: '🤖', label: step.agent };
              const isRouter = !tool && step.agent === 'router';
              const isReview = !tool && step.agent === 'review';
              const toolStatus = tool ? step.status ?? 'ok' : null;
              const showHandoff =
                specialistIndex >= 0 &&
                index === specialistIndex &&
                steps.some((s) => s.agent === 'router');

              return (
                <Fragment key={`${step.agent}-${step.tool ?? ''}-${index}`}>
                  {showHandoff && (
                    <li className="border-b border-line/60 bg-surface px-3 py-1 pl-9 text-[10px] text-ink-subtle">
                      ↳ Router → {AGENT_META[step.agent]?.label ?? step.agent}（handoff）
                    </li>
                  )}
                  <li
                    className={cn(
                      'flex items-start gap-2 px-3 py-2',
                      index < steps.length - 1 && 'border-b border-line/60',
                    )}
                  >
                    <span className="mt-0.5 shrink-0" aria-hidden="true">{meta.icon}</span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-medium text-ink">{meta.label}</span>
                        {step.detail && (
                          <span
                            className={cn(
                              'min-w-0 break-words',
                              tool
                                ? toolStatus === 'error'
                                  ? 'text-danger'
                                  : 'text-ink-muted'
                                : isReview
                                  ? refused
                                    ? 'text-danger'
                                    : 'text-success'
                                  : 'text-ink-subtle',
                            )}
                          >
                            · {step.detail}
                          </span>
                        )}
                        {tool && (
                          <span
                            className={cn(
                              'ml-auto shrink-0',
                              toolStatus === 'error'
                                ? 'text-danger'
                                : toolStatus === 'running'
                                  ? 'text-ink-subtle'
                                  : 'text-success',
                            )}
                          >
                            {toolStatus === 'running' ? (
                              <span className="inline-flex items-center gap-1">
                                <span
                                  className="inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-ink-subtle"
                                  aria-hidden="true"
                                />
                                运行中
                              </span>
                            ) : toolStatus === 'error' ? (
                              '✗ 失败'
                            ) : (
                              '✓'
                            )}
                          </span>
                        )}
                      </div>

                      {isRouter && step.output && (
                        <p className="mt-0.5 text-ink-muted">
                          意图 <span className="font-mono text-ink">{step.output}</span>
                        </p>
                      )}

                      {!isRouter && !isReview && !tool && step.output && (
                        <p className="mt-1 whitespace-pre-wrap break-all rounded-control bg-surface px-2 py-1 font-mono text-[10px] leading-relaxed text-ink-muted">
                          {step.output}
                        </p>
                      )}
                    </div>
                  </li>
                </Fragment>
              );
            })}
          </ol>
        </div>
      )}
    </div>
  );
});
