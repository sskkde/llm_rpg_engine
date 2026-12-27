'use client';

import React from 'react';
import { useTranslations } from 'next-intl';
import { ErrorMessage } from '@/components/ui/ErrorMessage';

interface TurnErrorPanelProps {
  error: string | null;
  usedFallback: boolean;
  onDismiss: () => void;
}

export function TurnErrorPanel({ error, usedFallback, onDismiss }: TurnErrorPanelProps) {
  const t = useTranslations('Game');

  if (!error && !usedFallback) return null;

  return (
    <div className="space-y-2 my-3">
      {usedFallback && (
        <div className="bg-gold/10 border border-gold/30 rounded-xl p-3 text-sm text-gold">
          {t('streamingUnavailable')}
        </div>
      )}
      {error && (
        <ErrorMessage message={error} variant="card" onDismiss={onDismiss} />
      )}
    </div>
  );
}
