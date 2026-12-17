'use client';

import { useEffect } from 'react';
import Link from 'next/link';
import { Button } from '@/components/ui/Button';

/**
 * 路由级错误边界（App Router error.tsx）
 *
 * 捕获页面渲染/数据加载异常，保留全局壳（侧栏导航），给出错误说明与「重试」。
 * reset() 会重新渲染出错的路由段；若错误来自一次性异常即可恢复。
 */
export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error('页面渲染出错:', error);
  }, [error]);

  return (
    <main className="flex min-h-[60vh] flex-1 items-center justify-center px-4 py-12">
      <div className="w-full max-w-md rounded-card border border-line bg-surface p-6 text-center shadow-card">
        <p className="text-xs font-semibold tracking-[0.18em] text-danger">ERROR</p>
        <h1 className="mt-2 text-lg font-semibold text-ink">页面出了点问题</h1>
        <p className="mt-2 text-sm leading-relaxed text-ink-muted">
          刚才的操作没有完成。可以点「重试」重新加载，或回到客服对话继续。
        </p>

        <div className="mt-4 rounded-control border border-line bg-surface-muted px-3 py-2 text-left text-xs text-ink-subtle">
          <p className="break-words">{error.message || '未知错误'}</p>
          {error.digest && (
            <p className="mt-1 font-mono text-[11px]">错误编号：{error.digest}</p>
          )}
        </div>

        <div className="mt-5 flex items-center justify-center gap-2">
          <Button onClick={reset}>重试</Button>
          <Link
            href="/chat"
            className="inline-flex items-center justify-center rounded-control border border-line bg-surface px-4 py-2 text-sm font-medium text-ink transition hover:bg-surface-muted"
          >
            返回客服对话
          </Link>
        </div>
      </div>
    </main>
  );
}
