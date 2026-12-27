'use client';

import React from 'react';
import { useTranslations } from 'next-intl';

interface RecommendedActionsProps {
  actions: string[];
  onSelect: (action: string) => void;
  isDisabled: boolean;
}

export function RecommendedActions({ actions, onSelect, isDisabled }: RecommendedActionsProps) {
  const t = useTranslations('Game');

  if (actions.length === 0) return null;

  return (
    <div data-testid="recommended-actions" className="space-y-2">
      <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted">
        {t('recommendedActions')}
      </h3>
      <div className="flex flex-wrap gap-2">
        {actions.map((action, index) => (
          <button
            key={index}
            type="button"
            onClick={() => onSelect(action)}
            disabled={isDisabled}
            data-testid="recommended-action-button"
            className="inline-flex items-center gap-2 min-h-[44px] sm:min-h-0 px-3.5 py-2 rounded-full border border-line-strong bg-surface/90 text-sm text-ink hover:border-gold/60 hover:bg-gold/10 hover:text-gold transition-all duration-200 focus:outline-none focus:ring-2 focus:ring-gold/50 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
          >
            <span className="text-gold text-[10px]" aria-hidden="true">◆</span>
            <span>{action}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
