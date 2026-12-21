/**
 * /overview 经营指标看板的类型、遥测响应解析与展示格式化。
 * 数据来自 GET /v1/metrics/dashboard（backend/app/api/routes_metrics.py），
 * 不在此处估算或补造任何指标：缺失/降级字段由后端显式标记。
 */

export interface MetricKpi {
  key: string;
  label: string;
  value: number;
  unit: string;
  delta?: number;
  source: string;
  degraded: boolean;
}

export interface IntentCount {
  intent: string;
  count: number;
}

export interface TrendPoint {
  date: string;
  gmv: number;
  orders: number;
  conversion_rate: number;
  refund_rate: number;
}

export interface DashboardData {
  kpis: MetricKpi[];
  intent_distribution: IntentCount[];
  sessions_today: number;
  avg_first_response_ms: number;
  transfer_rate: number;
  save_sale_rate: number;
  proactive_sent: number;
  resolution_rate: number;
  generated_at: string;
  sessions_total: number;
  messages_total: number;
  transferred_sessions: number;
  first_response_samples: number;
  orders_total: number;
  aftersales_total: number;
  aftersales_resolved: number;
  save_sale_offers_total: number;
  save_sale_saved: number;
  daily_trend: TrendPoint[];
  degraded: boolean;
  degraded_fields: string[];
  sources: Record<string, string>;
}

/** 意图键 → 中文标签（与 components/IntentChip.tsx 的 INTENT_LABELS 保持同口径）。 */
export const INTENT_LABELS: Record<string, string> = {
  presales: '售前咨询',
  aftersales: '售后处理',
  complaint: '投诉升级',
  escalation: '投诉升级',
  clarify: '待澄清',
  knowledge: '规则咨询',
  data: '经营数据',
  policy: '政策解读',
  copywriting: '文案创作',
  general: '一般咨询',
};

export function intentLabel(intent: string): string {
  return INTENT_LABELS[intent] ?? intent;
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 }).format(value);
}

export function formatCurrency(value: number): string {
  return `¥${new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 }).format(value)}`;
}

/** 把 KPI 数值拆成「主数字 + 单位」，例如 2000ms → 2.0 s。 */
export function formatKpiValue(kpi: MetricKpi): { text: string; unit: string } {
  if (kpi.key === 'avg_first_response_ms') {
    if (kpi.value <= 0) return { text: '—', unit: '' };
    return kpi.value >= 1000
      ? { text: (kpi.value / 1000).toFixed(1), unit: 's' }
      : { text: formatNumber(kpi.value), unit: 'ms' };
  }
  const text = Number.isInteger(kpi.value)
    ? formatNumber(kpi.value)
    : kpi.value.toFixed(1);
  return { text, unit: kpi.unit };
}

export function formatGeneratedAt(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** 数据源 → 中文标注（让每个数字都能对上存储位置）。 */
export function sourceLabel(source: string): string {
  switch (source) {
    case 'app.db':
      return '会话库 app.db';
    case 'seed':
      return '种子基线 seed';
    case 'proactive.db':
      return '主动服务库 proactive.db';
    case 'save_sale_offers':
      return '挽单表 save_sale_offers';
    default:
      return source || '未知来源';
  }
}

const DEGRADED_REASON: Record<string, string> = {
  'app.db': '会话库 app.db 不可读',
  proactive_sent: '主动服务库 proactive.db 尚未就绪',
  resolution_rate: '种子库 store.db 缺少售后单',
  save_sale_rate: '挽单表 save_sale_offers 尚未建立',
};

export function degradedReason(field: string): string {
  return DEGRADED_REASON[field] ?? `${field} 数据源不可用`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function num(rec: Record<string, unknown>, key: string, fallback = 0): number {
  const v = rec[key];
  return typeof v === 'number' && Number.isFinite(v) ? v : fallback;
}

function str(rec: Record<string, unknown>, key: string, fallback = ''): string {
  const v = rec[key];
  return typeof v === 'string' ? v : fallback;
}

function parseKpi(raw: unknown): MetricKpi | null {
  if (!isRecord(raw)) return null;
  const key = str(raw, 'key');
  if (!key) return null;
  const delta = raw.delta;
  return {
    key,
    label: str(raw, 'label', key),
    value: num(raw, 'value'),
    unit: str(raw, 'unit'),
    ...(typeof delta === 'number' && Number.isFinite(delta) ? { delta } : {}),
    source: str(raw, 'source'),
    degraded: raw.degraded === true,
  };
}

function parseIntent(raw: unknown): IntentCount | null {
  if (!isRecord(raw)) return null;
  const intent = str(raw, 'intent');
  if (!intent) return null;
  return { intent, count: Math.max(0, num(raw, 'count')) };
}

function parseTrend(raw: unknown): TrendPoint | null {
  if (!isRecord(raw)) return null;
  const date = str(raw, 'date');
  if (!date) return null;
  return {
    date,
    gmv: num(raw, 'gmv'),
    orders: num(raw, 'orders'),
    conversion_rate: num(raw, 'conversion_rate'),
    refund_rate: num(raw, 'refund_rate'),
  };
}

function parseSources(raw: unknown): Record<string, string> {
  if (!isRecord(raw)) return {};
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(raw)) {
    if (typeof v === 'string') out[k] = v;
  }
  return out;
}

/** 严格校验根结构；可选字段缺失时给安全默认值，根结构不符直接抛错走错误态。 */
export function parseDashboard(raw: unknown): DashboardData {
  if (!isRecord(raw) || !Array.isArray(raw.kpis)) {
    throw new Error('指标响应格式与预期不符（缺少 kpis 数组）');
  }
  return {
    kpis: raw.kpis.map(parseKpi).filter((k): k is MetricKpi => k !== null),
    intent_distribution: Array.isArray(raw.intent_distribution)
      ? raw.intent_distribution.map(parseIntent).filter((i): i is IntentCount => i !== null)
      : [],
    sessions_today: num(raw, 'sessions_today'),
    avg_first_response_ms: num(raw, 'avg_first_response_ms'),
    transfer_rate: num(raw, 'transfer_rate'),
    save_sale_rate: num(raw, 'save_sale_rate'),
    proactive_sent: num(raw, 'proactive_sent'),
    resolution_rate: num(raw, 'resolution_rate'),
    generated_at: str(raw, 'generated_at'),
    sessions_total: num(raw, 'sessions_total'),
    messages_total: num(raw, 'messages_total'),
    transferred_sessions: num(raw, 'transferred_sessions'),
    first_response_samples: num(raw, 'first_response_samples'),
    orders_total: num(raw, 'orders_total'),
    aftersales_total: num(raw, 'aftersales_total'),
    aftersales_resolved: num(raw, 'aftersales_resolved'),
    save_sale_offers_total: num(raw, 'save_sale_offers_total'),
    save_sale_saved: num(raw, 'save_sale_saved'),
    daily_trend: Array.isArray(raw.daily_trend)
      ? raw.daily_trend.map(parseTrend).filter((t): t is TrendPoint => t !== null)
      : [],
    degraded: raw.degraded === true,
    degraded_fields: Array.isArray(raw.degraded_fields)
      ? raw.degraded_fields.filter((f): f is string => typeof f === 'string')
      : [],
    sources: parseSources(raw.sources),
  };
}
