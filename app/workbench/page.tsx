import type { Metadata } from 'next';
import Link from 'next/link';
import { PageContainer } from '@/components/ui/PageContainer';
import { PageHeader } from '@/components/ui/PageHeader';
import { cn } from '@/lib/cn';
import { WorkbenchQueue } from './WorkbenchQueue';

export const metadata: Metadata = {
  title: '坐席工作台 - 店智 Copilot',
  description: '转人工工单队列：领取、处理、结单，与对话内升级规则同一数据源。',
};

// 与 components/ui/Button 同款样式（Link 不能包 button）
const ACTION_BASE =
  'inline-flex items-center justify-center gap-1.5 rounded-control px-4 py-2 text-sm font-medium transition';
const ACTION_PRIMARY = 'bg-brand-600 text-white hover:bg-brand-700';
const ACTION_SECONDARY = 'border border-line bg-surface text-ink hover:bg-surface-muted';

export default function WorkbenchPage() {
  return (
    <main className="min-h-screen">
      <PageContainer>
        <div className="-mx-2 w-auto space-y-6 sm:mx-0">
          <PageHeader
            title="坐席工作台"
            description="转人工规则命中或模型判定升级后，工单自动落入此队列：领取 → 处理 → 结单（必填备注）。与对话内 escalation 节点写入同一 transfer_tickets 表。"
            actions={
              <>
                <Link href="/chat" className={cn(ACTION_BASE, ACTION_PRIMARY)}>
                  打开客服对话
                </Link>
                <Link href="/overview" className={cn(ACTION_BASE, ACTION_SECONDARY)}>
                  经营指标
                </Link>
              </>
            }
          />

          <WorkbenchQueue />
        </div>
      </PageContainer>
    </main>
  );
}
