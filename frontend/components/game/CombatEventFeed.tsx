'use client';

import React from 'react';
import { useTranslations } from 'next-intl';
import type { CombatEvent } from '@/types/api';

interface CombatEventFeedProps {
  events: CombatEvent[];
}

export function CombatEventFeed({ events }: CombatEventFeedProps) {
  const t = useTranslations('Combat');

  if (events.length === 0) {
    return (
      <div className="text-center py-4 text-sm text-ink-muted">
        {t('noEventsYet')}
      </div>
    );
  }

  return (
    <div className="space-y-2 max-h-[200px] overflow-y-auto pr-1">
      {events.map((event) => (
        <div
          key={event.event_id}
          className="text-sm px-3 py-2 bg-subtle/50 border border-line rounded-lg"
        >
          <span className="text-gold font-mono text-xs">
            {t('round', { roundNumber: event.round })}:
          </span>{' '}
          <span className="text-ink-secondary">
            {event.event_type}
          </span>
        </div>
      ))}
    </div>
  );
}
