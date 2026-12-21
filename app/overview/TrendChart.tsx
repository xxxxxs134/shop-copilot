import { formatCurrency, type TrendPoint } from './metrics';

const W = 300;
const H = 96;
const PAD_Y = 8;

/** 近 30 天种子 GMV 趋势（内联 SVG，零依赖）。数据全部来自 store.db 的 daily_metrics 种子行。 */
export function TrendChart({ points }: { points: readonly TrendPoint[] }) {
  if (points.length < 2) return null;
  const values = points.map((p) => p.gmv);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const stepX = W / (points.length - 1);
  const coords = points.map((p, i) => {
    const x = i * stepX;
    const y = H - PAD_Y - ((p.gmv - min) / span) * (H - PAD_Y * 2);
    return [x, Number(y.toFixed(1))] as const;
  });
  const line = coords.map(([x, y]) => `${x.toFixed(1)},${y}`).join(' ');
  const area = `M0,${H} L${line.replace(/ /g, ' L')} L${W},${H} Z`;

  return (
    <div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={`近 ${points.length} 天种子 GMV 趋势，最低 ${formatCurrency(min)}，最高 ${formatCurrency(max)}`}
        className="h-28 w-full text-brand-500"
      >
        <path d={area} fill="currentColor" opacity="0.1" />
        <polyline
          points={line}
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinejoin="round"
          strokeLinecap="round"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <div className="mt-1 flex justify-between text-[11px] tabular-nums text-ink-subtle">
        <span>{points[0].date}</span>
        <span>{points[points.length - 1].date}</span>
      </div>
    </div>
  );
}
