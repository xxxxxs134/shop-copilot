import Link from 'next/link';

/**
 * 404 页面（App Router not-found.tsx）
 * 找不到路由时显示，保留全局壳，引导回客服对话或查看系统概览。
 */
export default function NotFound() {
  return (
    <main className="flex min-h-[60vh] flex-1 items-center justify-center px-4 py-12">
      <div className="w-full max-w-md rounded-card border border-line bg-surface p-6 text-center shadow-card">
        <p className="text-xs font-semibold tracking-[0.18em] text-brand-600">404</p>
        <h1 className="mt-2 text-lg font-semibold text-ink">页面不存在</h1>
        <p className="mt-2 text-sm leading-relaxed text-ink-muted">
          你访问的地址可能已更名或不存在。回到客服对话，继续查订单、办售后或处理投诉。
        </p>
        <div className="mt-5 flex items-center justify-center gap-2">
          <Link
            href="/chat"
            className="inline-flex items-center justify-center rounded-control bg-brand-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-brand-700"
          >
            返回客服对话
          </Link>
          <Link
            href="/overview"
            className="inline-flex items-center justify-center rounded-control border border-line bg-surface px-4 py-2 text-sm font-medium text-ink transition hover:bg-surface-muted"
          >
            查看系统概览
          </Link>
        </div>
      </div>
    </main>
  );
}
