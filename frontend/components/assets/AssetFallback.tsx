'use client';

import { useTranslations } from 'next-intl';

interface AssetFallbackProps {
  variant: 'loading' | 'error' | 'empty';
  message?: string;
  onRetry?: () => void;
}

export function AssetFallback({ variant, message, onRetry }: AssetFallbackProps) {
  const t = useTranslations('Assets');

  if (variant === 'loading') {
    return (
      <div className="flex items-center gap-2 text-xs text-ink-secondary">
        <span className="inline-block w-3.5 h-3.5 border-2 border-gold/70 border-t-transparent rounded-full animate-spin" />
        <span>{message || t('loading')}</span>
      </div>
    );
  }

  if (variant === 'error') {
    return (
      <div className="flex flex-col items-center gap-2 p-3 rounded-xl border border-cinnabar/25 bg-cinnabar/10 text-xs text-cinnabar">
        <span>{message || t('failed')}</span>
        {onRetry && (
          <button
            onClick={onRetry}
            className="px-3 py-1 text-xs rounded-full border border-cinnabar/40 bg-cinnabar/10 text-cinnabar hover:bg-cinnabar/20 transition-colors cursor-pointer"
          >
            {t('retry')}
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="flex items-center gap-2 text-xs text-ink-muted">
      <span>{message || t('empty')}</span>
    </div>
  );
}
