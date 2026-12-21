import { Button } from './ui/Button';
import { cn } from '@/lib/cn';
import type { SaveSaleCard, SaveSaleOffer } from '@/lib/agentRun';

const STATUS_LABEL: Record<string, string> = {
  pending: '待选择',
  accepted: '已接受',
  rejected: '已拒绝',
};

function confirmLabel(type: string): string {
  if (type === 'exchange_size' || type === 'exchange_style') return '换货';
  if (type === 'delay_delivery') return '延期收货';
  if (type === 'coupon') return '优惠券补偿';
  return '挽单方案';
}

/**
 * 挽单方案卡：展示 Save-the-Sale 生成的 2-4 个替代方案。
 * 仅 pending 状态显示「选这个」按钮；点击由 ChatWindow 把 offer_id 作为用户消息发回后端。
 */
export function OfferCard({
  card,
  busy = false,
  onSelect,
}: {
  card: SaveSaleCard;
  busy?: boolean;
  onSelect: (offer: SaveSaleOffer) => void;
}) {
  const accepted = card.accepted_offer ?? card.offers.find((o) => o.status === 'accepted');
  const pending = card.offers.filter((o) => o.status === 'pending');
  const isPending = card.status === 'pending' && pending.length > 0;

  return (
    <section
      aria-label="挽单方案"
      className={cn(
        'w-full max-w-full space-y-3 rounded-card border p-4 shadow-card sm:max-w-[80%]',
        card.status === 'pending' ? 'border-brand-200 bg-brand-50' : 'border-line bg-surface',
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-ink">为您保留订单 · 挽单方案</p>
          <p className="mt-0.5 text-xs text-ink-muted">
            订单 {card.order_id} · 接受方案将登记换货/延期/补偿，不会发起退款
          </p>
        </div>
        <span
          className={cn(
            'shrink-0 rounded-full px-2 py-0.5 text-xs font-medium',
            card.status === 'accepted' && 'bg-surface-muted text-success',
            card.status === 'rejected' && 'bg-surface-muted text-ink-muted',
            card.status === 'pending' && 'bg-surface text-brand-700',
          )}
        >
          {STATUS_LABEL[card.status] ?? card.status}
        </span>
      </div>

      {card.status === 'accepted' && accepted && (
        <p role="status" className="rounded-control border border-line bg-surface px-3 py-2 text-xs text-success">
          已为您登记{confirmLabel(accepted.type)}：{accepted.title}
        </p>
      )}
      {card.status === 'rejected' && (
        <p role="status" className="rounded-control border border-line bg-surface px-3 py-2 text-xs text-ink-muted">
          已拒绝挽单方案，将继续原退款/退货流程。
        </p>
      )}

      <ul className="space-y-2">
        {card.offers.map((offer) => {
          const active = isPending && offer.status === 'pending';
          return (
            <li
              key={offer.offer_id}
              className={cn(
                'flex items-start justify-between gap-3 rounded-control border px-3 py-2',
                active ? 'border-line bg-surface' : 'border-line bg-surface-muted',
              )}
            >
              <div className="min-w-0">
                <p className="text-sm font-medium text-ink">{offer.title}</p>
                <p className="mt-0.5 text-xs text-ink-muted">{offer.reason}</p>
              </div>
              {active ? (
                <Button
                  variant="primary"
                  size="sm"
                  disabled={busy}
                  onClick={() => onSelect(offer)}
                  className="shrink-0"
                >
                  选这个
                </Button>
              ) : (
                <span className="shrink-0 pt-1 text-xs text-ink-subtle">
                  {STATUS_LABEL[offer.status] ?? offer.status}
                </span>
              )}
            </li>
          );
        })}
      </ul>

      {isPending && (
        <p className="text-xs text-ink-subtle">
          点击「选这个」，或直接回复如「换XL」；也可以回复「直接退款」拒绝挽单。
        </p>
      )}
    </section>
  );
}
