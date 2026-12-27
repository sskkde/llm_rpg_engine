'use client';

import React from 'react';
import { useTranslations } from 'next-intl';

interface ConnectionStatusProps {
  isStreaming: boolean;
  usedFallback: boolean;
}

export function ConnectionStatus({ isStreaming, usedFallback }: ConnectionStatusProps) {
  const t = useTranslations('Game');

  return (
    <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-full border border-line bg-surface/90 text-xs">
      <div
        className={`w-2 h-2 rounded-full ${
          isStreaming
            ? 'bg-jade animate-pulse'
            : usedFallback
              ? 'bg-gold'
              : 'bg-ink-muted'
        }`}
      />
      <span className="text-ink-secondary whitespace-nowrap">
        {isStreaming
          ? t('streaming')
          : usedFallback
            ? t('fallbackMode')
            : t('ready')}
      </span>
    </div>
  );
}
