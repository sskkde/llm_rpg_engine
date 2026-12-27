'use client';

import { useSearchParams } from 'next/navigation';
import { Link } from '@/i18n/navigation';
import { useTranslations } from 'next-intl';
import { Card } from '@/components/ui/Card';
import { LoginForm } from '@/components/auth/LoginForm';

export default function LoginPage() {
  const t = useTranslations('Auth');
  const searchParams = useSearchParams();
  const registrationSucceeded = searchParams.get('registered') === '1';

  return (
    <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center px-4 py-12 bg-canvas ink-atmosphere">
      <div className="w-full max-w-md">
        <div className="text-center mb-8">
          <div className="w-11 h-11 rounded-lg seal-badge text-lg font-bold mx-auto mb-4">
            卷
          </div>
          <h1 className="font-display text-3xl font-bold text-ink tracking-wide">
            {t('loginTitle')}
          </h1>
          <p className="mt-2 text-sm text-ink-secondary">
            {t('loginToAccount')}
          </p>
        </div>

        {registrationSucceeded && (
          <div
            className="mb-4 rounded-xl border border-jade/35 bg-jade/10 px-4 py-3 text-sm text-jade"
            data-testid="registration-success"
          >
            {t('registrationSuccess')}
          </div>
        )}

        <Card variant="elevated" padding="lg">
          <LoginForm />
        </Card>

        <p className="mt-6 text-center text-sm text-ink-secondary">
          {t('noAccount')}{' '}
          <Link
            href="/auth/register"
            className="font-medium text-gold hover:text-gold-hover underline-offset-4 hover:underline"
          >
            {t('createAccount')}
          </Link>
        </p>
      </div>
    </div>
  );
}
