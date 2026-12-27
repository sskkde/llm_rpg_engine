'use client';

import React from 'react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/Badge';
import type { SessionSnapshot } from '@/types/api';

interface StatePanelProps {
  snapshot: SessionSnapshot | null;
}

export function StatePanel({ snapshot }: StatePanelProps) {
  const t = useTranslations('Game');

  if (!snapshot) {
    return (
      <div className="bg-surface rounded-2xl border border-line p-4 shadow-[var(--shadow-card)]">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-2">
          {t('state')}
        </h3>
        <p className="text-ink-muted text-sm">{t('noStateLoaded')}</p>
      </div>
    );
  }

  const player = snapshot.player_state;
  const session = snapshot.session_state;
  const hpPercent = player && player.max_hp > 0
    ? Math.max(0, Math.min(100, (player.hp / player.max_hp) * 100))
    : 0;
  const hpBarColor = hpPercent > 55 ? 'bg-jade' : hpPercent > 25 ? 'bg-gold' : 'bg-cinnabar';

  return (
    <div className="bg-surface rounded-2xl border border-line-strong scroll-frame p-4 sm:p-5">
      <div className="flex items-center justify-between gap-2 mb-3.5">
        <div className="flex items-center gap-2">
          <span className="w-1.5 h-1.5 rotate-45 bg-gold inline-block" aria-hidden="true" />
          <h3 className="font-display text-sm font-semibold tracking-wider text-gold">
            {t('characterState')}
          </h3>
        </div>
        {player?.realm_stage && (
          <Badge variant="default" size="sm">
            {player.realm_stage}
          </Badge>
        )}
      </div>

      {player && (
        <div className="space-y-3 text-sm">
          <div>
            <div className="flex justify-between items-baseline mb-1.5">
              <span className="text-xs text-ink-secondary">{t('hp')}</span>
              <span className="font-mono text-xs font-medium text-ink tabular-nums">
                {player.hp}/{player.max_hp}
              </span>
            </div>
            <div className="w-full h-2 rounded-full bg-subtle overflow-hidden border border-line">
              <div
                className={`h-full rounded-full transition-all duration-300 ${hpBarColor}`}
                style={{ width: `${hpPercent}%` }}
              />
            </div>
          </div>

          <div className="flex justify-between items-center text-xs">
            <span className="text-ink-secondary">{t('realm')}</span>
            <span className="font-display font-medium text-ink">{player.realm_stage}</span>
          </div>

          {player.conditions && player.conditions.length > 0 && (
            <div className="pt-1">
              <span className="text-xs text-ink-secondary block mb-1.5">{t('conditions')}</span>
              <div className="flex flex-wrap gap-1.5">
                {player.conditions.map((c, i) => (
                  <span
                    key={i}
                    className="px-2 py-0.5 bg-cinnabar/15 border border-cinnabar/30 text-cinnabar rounded-full text-xs"
                  >
                    {c}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {session && (
        <div className="mt-3.5 pt-3 border-t border-line grid grid-cols-2 gap-2 text-xs">
          {session.current_time && (
            <div className="rounded-lg bg-subtle/50 border border-line px-2.5 py-2">
              <span className="text-ink-muted block mb-0.5">{t('time')}</span>
              <span className="text-ink font-medium truncate block">{session.current_time}</span>
            </div>
          )}
          <div className={`rounded-lg bg-subtle/50 border border-line px-2.5 py-2 ${session.current_time ? '' : 'col-span-2'}`}>
            <span className="text-ink-muted block mb-0.5">{t('mode')}</span>
            <span className="text-ink font-medium truncate block">{session.active_mode}</span>
          </div>
        </div>
      )}
    </div>
  );
}
