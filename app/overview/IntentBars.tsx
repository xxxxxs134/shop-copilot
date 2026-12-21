import { intentLabel, type IntentCount } from './metrics';

/**
 * 意图分布水平条（纯 CSS，不引入图表库）。
 * 每行同时给出中文标签、次数与占比，颜色只作辅助，不单独承载信息。
 */
export function IntentBars({ items }: { items: readonly IntentCount[] }) {
  const total = items.reduce((sum, item) => sum + item.count, 0);
  const max = items.reduce((m, item) => Math.max(m, item.count), 1);

  return (
    <ul className="space-y-3.5">
      {items.map((item) => {
        const share = total > 0 ? Math.round((item.count / total) * 100) : 0;
        const width = Math.max(4, Math.round((item.count / max) * 100));
        return (
          <li key={item.intent}>
            <div className="flex items-baseline justify-between gap-3 text-xs">
              <span className="font-medium text-ink">{intentLabel(item.intent)}</span>
              <span className="tabular-nums text-ink-muted">
                {item.count} 次 · {share}%
              </span>
            </div>
            <div
              aria-hidden="true"
              className="mt-1.5 h-2.5 w-full overflow-hidden rounded-full bg-surface-subtle"
            >
              <div
                className="h-full rounded-full bg-brand-500 transition-[width] duration-500"
                style={{ width: `${width}%` }}
              />
            </div>
          </li>
        );
      })}
    </ul>
  );
}
