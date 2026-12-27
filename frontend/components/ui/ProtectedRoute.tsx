'use client';

import React from 'react';
import { useTranslations } from 'next-intl';
import { useAuth } from '@/hooks/useAuth';
import { Loading } from './Loading';
import { Button } from './Button';
import { Card } from './Card';
import { Link } from '@/i18n/navigation';

interface ProtectedRouteProps {
  children: React.ReactNode;
  fallback?: React.ReactNode;
  redirectTo?: string;
}

export function ProtectedRoute({
  children,
  fallback,
  redirectTo = '/auth/login',
}: ProtectedRouteProps) {
  const { isAuthenticated, isLoading } = useAuth();
  const t = useTranslations('ProtectedRoute');
  const tAuth = useTranslations('Auth');

  if (isLoading) {
    return (
      <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center bg-canvas ink-atmosphere">
        <Loading size="lg" text={t('loginMessage')} />
      </div>
    );
  }

  if (!isAuthenticated) {
    if (fallback) {
      return <>{fallback}</>;
    }

    return (
      <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center p-4 bg-canvas ink-atmosphere">
        <Card variant="elevated" padding="lg" className="max-w-md w-full text-center">
          <div className="w-16 h-16 bg-gold/12 border border-gold/30 rounded-full flex items-center justify-center mx-auto mb-5">
            <svg
              className="w-8 h-8 text-gold"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.75}
                d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"
              />
            </svg>
          </div>

          <h2 className="text-2xl font-display font-bold text-ink mb-2">
            {t('loginRequired')}
          </h2>

          <p className="text-ink-secondary mb-6">
            {t('loginMessage')}
          </p>

          <div className="flex justify-center gap-3">
            <Link href={redirectTo}>
              <Button>{tAuth('loginButton')}</Button>
            </Link>
            <Link href="/auth/register">
              <Button variant="outline">{tAuth('registerButton')}</Button>
            </Link>
          </div>
        </Card>
      </div>
    );
  }

  return <>{children}</>;
}

interface AdminRouteProps extends ProtectedRouteProps {
  children: React.ReactNode;
}

export function AdminRoute({ children }: AdminRouteProps) {
  const { isAuthenticated, isLoading, user } = useAuth();
  const t = useTranslations('ProtectedRoute');
  const tAuth = useTranslations('Auth');
  const tNav = useTranslations('Navigation');

  if (isLoading) {
    return (
      <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center bg-canvas ink-atmosphere">
        <Loading size="lg" text={t('adminMessage')} />
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center p-4 bg-canvas ink-atmosphere">
        <Card variant="elevated" padding="lg" className="max-w-md w-full text-center">
          <div className="w-16 h-16 bg-gold/12 border border-gold/30 rounded-full flex items-center justify-center mx-auto mb-5">
            <svg
              className="w-8 h-8 text-gold"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.75}
                d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"
              />
            </svg>
          </div>
          <h2 className="text-2xl font-display font-bold text-ink mb-2">
            {t('loginRequired')}
          </h2>
          <p className="text-ink-secondary mb-6">
            {t('adminMessage')}
          </p>
          <Link href="/auth/login">
            <Button>{tAuth('loginButton')}</Button>
          </Link>
        </Card>
      </div>
    );
  }

  const isAdmin = user?.is_admin === true;

  if (!isAdmin) {
    return (
      <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center p-4 bg-canvas ink-atmosphere">
        <Card variant="elevated" padding="lg" className="max-w-md w-full text-center">
          <div className="w-16 h-16 bg-cinnabar/12 border border-cinnabar/30 rounded-full flex items-center justify-center mx-auto mb-5">
            <svg
              className="w-8 h-8 text-cinnabar"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.75}
                d="M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728A9 9 0 015.636 5.636m12.728 12.728L5.636 5.636"
              />
            </svg>
          </div>

          <h2 className="text-2xl font-display font-bold text-ink mb-2">
            {t('adminRequired')}
          </h2>

          <p className="text-ink-secondary mb-6">
            {t('adminMessage')}
          </p>

          <Link href="/">
            <Button variant="outline">{tNav('home')}</Button>
          </Link>
        </Card>
      </div>
    );
  }

  return <>{children}</>;
}
