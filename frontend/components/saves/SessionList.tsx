'use client';

import React from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { Button } from '@/components/ui/Button';
import { Badge } from '@/components/ui/Badge';
import { Loading } from '@/components/ui/Loading';
import type { SessionSummary } from '@/types/api';

interface SessionListProps {
  sessions: SessionSummary[];
  isLoading: boolean;
  onLoadSession: (sessionId: string) => void;
}

export function SessionList({ sessions, isLoading, onLoadSession }: SessionListProps) {
  const t = useTranslations('Session');
  const format = useFormatter();

  if (isLoading) {
    return (
      <div className="flex justify-center py-8">
        <Loading size="md" text={t('loading')} />
      </div>
    );
  }

  if (sessions.length === 0) {
    return (
      <div className="text-center py-8">
        <p className="text-sm text-ink-muted">
          {t('noSessions')}
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-2.5">
      {sessions.map((session) => {
        const lastPlayed = format.dateTime(new Date(session.last_played_at), {
          dateStyle: 'medium',
          timeStyle: 'short',
        });
        const statusLabel = session.status === 'active'
          ? t('active')
          : session.status === 'inactive'
            ? t('inactive')
            : session.status;

        return (
          <div
            key={session.id}
            className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3.5 bg-subtle/50 border border-line rounded-xl hover:border-line-strong transition-colors"
          >
            <div>
              <div className="flex items-center gap-2.5">
                <span
                  className={`w-2 h-2 rounded-full flex-shrink-0 ${
                    session.status === 'active' ? 'bg-jade animate-pulse' : 'bg-ink-muted/60'
                  }`}
                  aria-hidden="true"
                />
                <span className="text-sm font-mono font-medium text-ink">
                  {t('sessionId', { id: session.id.slice(0, 8) })}
                </span>
                <Badge
                  variant={session.status === 'active' ? 'success' : 'neutral'}
                  size="sm"
                >
                  {statusLabel}
                </Badge>
              </div>
              <p className="text-xs text-ink-muted mt-1 pl-4.5">
                {t('lastPlayed', { date: lastPlayed })}
              </p>
            </div>
            <Button
              size="sm"
              onClick={() => onLoadSession(session.id)}
            >
              {t('continue')}
            </Button>
          </div>
        );
      })}
    </div>
  );
}
