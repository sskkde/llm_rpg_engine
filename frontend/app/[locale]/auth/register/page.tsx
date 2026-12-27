'use client';

import { Link } from '@/i18n/navigation';
import { useTranslations } from 'next-intl';
import { Card } from '@/components/ui/Card';
import { RegisterForm } from '@/components/auth/RegisterForm';

export default function RegisterPage() {
  const t = useTranslations('Auth');

  return (
    <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center px-4 py-12 bg-canvas ink-atmosphere">
      <div className="w-full max-w-md">
        <div className="text-center mb-8">
          <div className="w-11 h-11 rounded-lg seal-badge text-lg font-bold mx-auto mb-4">
            卷
          </div>
          <h1 className="font-display text-3xl font-bold text-ink tracking-wide">
            {t('registerTitle')}
          </h1>
          <p className="mt-2 text-sm text-ink-secondary">
            {t('createAccount')}
          </p>
        </div>

        <Card variant="elevated" padding="lg">
          <RegisterForm />
        </Card>

        <p className="mt-6 text-center text-sm text-ink-secondary">
          {t('hasAccount')}{' '}
          <Link
            href="/auth/login"
            className="font-medium text-gold hover:text-gold-hover underline-offset-4 hover:underline"
          >
            {t('loginToAccount')}
          </Link>
        </p>
      </div>
    </div>
  );
}
