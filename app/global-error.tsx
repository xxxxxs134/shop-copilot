'use client';

import { useEffect } from 'react';
import './globals.css';

/**
 * 根级错误边界（App Router global-error.tsx）
 *
 * 只在整个根布局崩溃时兜底：必须自带 <html>/<body>，
 * 此时侧栏导航不可用，因此「重试」与「返回客服对话」都走整页跳转。
 */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error('应用根级出错:', error);
  }, [error]);

  return (
    <html lang="zh-CN">
      <body>
        <main className="flex min-h-screen items-center justify-center bg-surface-muted px-4 py-12">
          <div className="w-full max-w-md rounded-card border border-line bg-surface p-6 text-center shadow-card">
            <p className="text-xs font-semibold tracking-[0.18em] text-danger">ERROR</p>
            <h1 className="mt-2 text-lg font-semibold text-ink">应用遇到了一点问题</h1>
            <p className="mt-2 text-sm leading-relaxed text-ink-muted">
              页面暂时无法显示。请重试；如果仍然失败，返回客服对话重新进入。
            </p>

            {error.digest && (
              <p className="mt-4 rounded-control border border-line bg-surface-muted px-3 py-2 font-mono text-[11px] text-ink-subtle">
                错误编号：{error.digest}
              </p>
            )}

            <div className="mt-5 flex items-center justify-center gap-2">
              <button
                type="button"
                onClick={reset}
                className="inline-flex items-center justify-center rounded-control bg-brand-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-brand-700"
              >
                重试
              </button>
              <a
                href="/chat"
                className="inline-flex items-center justify-center rounded-control border border-line bg-surface px-4 py-2 text-sm font-medium text-ink transition hover:bg-surface-muted"
              >
                返回客服对话
              </a>
            </div>
          </div>
        </main>
      </body>
    </html>
  );
}
