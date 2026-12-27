import { AdminRoute } from '@/components/ui/ProtectedRoute';
import { ContentPackValidationPanel } from '@/components/admin/ContentPackValidationPanel';
import { MvpDraftEditor } from '@/components/admin/MvpDraftEditor';

export default function ContentPacksPage() {
  return (
    <AdminRoute>
      <div className="min-h-[calc(100vh-4rem)] bg-canvas ink-atmosphere">
        <main className="mx-auto max-w-7xl space-y-8 px-4 py-10 sm:px-6 lg:px-8">
          <MvpDraftEditor />
          <details className="rounded-2xl border border-line bg-surface p-5 shadow-[var(--shadow-card)]">
            <summary className="cursor-pointer font-display font-semibold text-ink">
              旧版路径导入工具（兼容保留，不是草稿编辑真相）
            </summary>
            <p className="my-4 text-sm text-ink-secondary">
              此入口仍用于已有内容包的校验与导入；MVP 新内容请在上方创建并保存数据库草稿。
            </p>
            <ContentPackValidationPanel />
          </details>
        </main>
      </div>
    </AdminRoute>
  );
}
