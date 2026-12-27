'use client';

import React from 'react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/Badge';
import type { CombatParticipant } from '@/types/api';

interface CombatParticipantCardProps {
  participant: CombatParticipant;
  isSelected: boolean;
  onSelect: (id: string) => void;
  isPlayer: boolean;
}

export function CombatParticipantCard({ participant, isSelected, onSelect, isPlayer }: CombatParticipantCardProps) {
  const t = useTranslations('Combat');
  const hpPercent = participant.max_hp > 0 ? (participant.hp / participant.max_hp) * 100 : 0;
  const hpColor = hpPercent > 50 ? 'bg-jade' : hpPercent > 25 ? 'bg-gold' : 'bg-cinnabar';

  return (
    <div
      className={`p-3.5 rounded-xl border cursor-pointer transition-all ${
        isSelected
          ? 'border-gold bg-gold/10 ring-1 ring-cinnabar/50'
          : participant.is_defeated
            ? 'border-line bg-subtle/25 opacity-50 cursor-not-allowed'
            : 'border-line bg-subtle/40 hover:border-line-strong'
      } ${isPlayer ? 'border-l-4 border-l-mineral' : ''}`}
      onClick={() => !participant.is_defeated && onSelect(participant.entity_id)}
    >
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 mb-2">
        <span className="font-display font-medium text-ink">
          {participant.name}
        </span>
        <div className="flex gap-1.5 flex-wrap">
          {isPlayer && <Badge variant="info" size="sm">{t('player')}</Badge>}
          {participant.is_defeated && <Badge variant="error" size="sm">{t('defeated')}</Badge>}
        </div>
      </div>
      <div className="w-full bg-surface border border-line rounded-full h-2 overflow-hidden">
        <div
          className={`h-full rounded-full transition-all duration-300 ${hpColor}`}
          style={{ width: `${hpPercent}%` }}
        />
      </div>
      <p className="text-xs font-mono text-ink-secondary mt-1.5 tabular-nums">
        {participant.hp}/{participant.max_hp} {t('hp')}
      </p>
    </div>
  );
}
