import type { Metadata } from 'next';
import Link from 'next/link';
import { PageContainer } from '@/components/ui/PageContainer';
import { PageHeader } from '@/components/ui/PageHeader';
import { cn } from '@/lib/cn';
import { OverviewDashboard } from './OverviewDashboard';
import { OverviewDetails } from './OverviewDetails';

export const metadata: Metadata = {
  title: '经营指标看板 - 店智 Copilot',
  description: '从会话库、主动服务库与种子经营库实时聚合的客服经营指标看板。',
};

// 与 components/ui/Button 的 primary / secondary 同款样式（Link 不能包 button）
const ACTION_BASE =
  'inline-flex items-center justify-center gap-1.5 rounded-control px-4 py-2 text-sm font-medium transition';
const ACTION_PRIMARY = 'bg-brand-600 text-white hover:bg-brand-700';
const ACTION_SECONDARY = 'border border-line bg-surface text-ink hover:bg-surface-muted';

export default function OverviewPage() {
  return (
    <main className="min-h-screen">
      <PageContainer>
        <div className="-mx-2 w-auto space-y-6 sm:mx-0">
          <PageHeader
            title="经营指标看板"
            description="每一格数字都由后端从本地数据库实时算出：会话与首响来自 data/app.db，主动触达来自 proactive.db，售后与趋势来自种子基线 store.db；算不出的项明确标注降级，不做估算。"
            actions={
              <>
                <Link href="/chat" className={cn(ACTION_BASE, ACTION_PRIMARY)}>
                  打开客服对话
                </Link>
                <Link href="/kb" className={cn(ACTION_BASE, ACTION_SECONDARY)}>
                  知识库后台
                </Link>
              </>
            }
          />

          <OverviewDashboard />
          <OverviewDetails />
        </div>
      </PageContainer>
    </main>
  );
}
