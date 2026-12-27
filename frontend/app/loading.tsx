import { useTranslations } from 'next-intl';
import { Loading } from '@/components/ui/Loading';

export default function RootLoading() {
  const t = useTranslations('Common');

  return (
    <div className="min-h-screen flex items-center justify-center bg-canvas ink-atmosphere">
      <Loading size="xl" variant="spinner" text={t('loadingAdventure')} />
    </div>
  );
}
