'use client';

import { useTranslations } from 'next-intl';
import { useRouter } from '@/i18n/navigation';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';

export default function GamePage() {
  return (
    <ProtectedRoute>
      <GameContent />
    </ProtectedRoute>
  );
}

function GameContent() {
  const router = useRouter();
  const t = useTranslations('Game');

  return (
    <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center px-4 py-12 bg-canvas ink-atmosphere">
      <Card variant="elevated" padding="lg" className="max-w-lg w-full text-center">
        <div className="w-14 h-14 mx-auto mb-5 rounded-xl bg-gold/12 border border-gold/30 flex items-center justify-center text-gold">
          <svg className="w-7 h-7" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={1.75}
              d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"
            />
          </svg>
        </div>
        <h1 className="font-display text-3xl font-bold text-ink tracking-wide mb-3">
          {t('gameSessions')}
        </h1>
        <p className="text-ink-secondary mb-8 leading-relaxed">
          {t('loadSessionPrompt')}
        </p>
        <Button size="lg" onClick={() => router.push('/saves')}>
          {t('goToSaves')}
        </Button>
      </Card>
    </div>
  );
}
