import {AdminRoute} from '@/components/ui/ProtectedRoute';
import {ContentPackValidationPanel} from '@/components/admin/ContentPackValidationPanel';
import {MvpDraftEditor} from '@/components/admin/MvpDraftEditor';

export default function ContentPacksPage() {
  return (
    <AdminRoute>
      <main className="mx-auto max-w-7xl space-y-10 px-4 py-8 sm:px-6 lg:px-8">
        <MvpDraftEditor />
        <details className="rounded-lg border border-slate-300 bg-white p-5 dark:border-slate-700 dark:bg-slate-800">
          <summary className="cursor-pointer font-semibold text-slate-800 dark:text-slate-100">
            旧版路径导入工具（兼容保留，不是草稿编辑真相）
          </summary>
          <p className="my-4 text-sm text-slate-600 dark:text-slate-300">
            此入口仍用于已有内容包的校验与导入；MVP 新内容请在上方创建并保存数据库草稿。
          </p>
          <ContentPackValidationPanel />
        </details>
      </main>
    </AdminRoute>
  );
}
