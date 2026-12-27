'use client';

import React, { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/Button';

interface ActionInputProps {
  onSubmit: (action: string) => void;
  isDisabled: boolean;
}

export function ActionInput({ onSubmit, isDisabled }: ActionInputProps) {
  const t = useTranslations('Game');
  const [action, setAction] = useState('');

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (action.trim() && !isDisabled) {
      onSubmit(action.trim());
      setAction('');
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="flex flex-col gap-2 sm:flex-row sm:items-center p-2 rounded-2xl bg-surface border border-line-strong shadow-[var(--shadow-card)] focus-within:border-gold/60 focus-within:ring-2 focus-within:ring-gold/25 transition-all"
    >
      <input
        type="text"
        value={action}
        onChange={(e) => setAction(e.target.value)}
        placeholder={t('whatDoYouDo')}
        disabled={isDisabled}
        className="flex-1 min-h-[44px] px-3.5 py-2.5 bg-transparent text-ink placeholder:text-ink-muted focus:outline-none disabled:opacity-50 disabled:cursor-not-allowed"
        data-testid="action-input"
      />
      <Button
        type="submit"
        disabled={isDisabled || !action.trim()}
        isLoading={isDisabled}
        data-testid="action-submit"
        className="w-full sm:w-auto min-h-[44px] sm:px-6"
      >
        {t('send')}
      </Button>
    </form>
  );
}
