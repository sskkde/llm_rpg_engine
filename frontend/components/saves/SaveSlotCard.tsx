'use client';

import React from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { Card } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import type { SaveSlot } from '@/types/api';

interface SaveSlotCardProps {
  save: SaveSlot;
  onSelect: (save: SaveSlot) => void;
  onDelete: (save: SaveSlot) => void;
}

export function SaveSlotCard({ save, onSelect, onDelete }: SaveSlotCardProps) {
  const t = useTranslations('Saves');
  const format = useFormatter();
  const formattedDate = format.dateTime(new Date(save.created_at), {
    dateStyle: 'medium',
    timeStyle: 'short',
  });

  return (
    <Card
      data-testid="save-slot-card"
      className="group p-5 hover:border-gold/45 hover:-translate-y-0.5 transition-all duration-200 cursor-pointer flex flex-col justify-between"
      onClick={() => onSelect(save)}
    >
      <div>
        <div className="flex items-start justify-between gap-3 mb-3">
          <Badge variant="default" size="sm">
            {t('slotNumber', { slotNumber: save.slot_number })}
          </Badge>
          <Button
            variant="ghost"
            size="sm"
            onClick={(e) => {
              e.stopPropagation();
              onDelete(save);
            }}
            className="text-cinnabar hover:text-cinnabar hover:bg-cinnabar/10 -mr-2 -mt-1"
          >
            {t('delete')}
          </Button>
        </div>

        <h3 className="font-display text-xl font-semibold text-ink group-hover:text-gold transition-colors truncate mb-3">
          {save.name || t('saveSlot', { slotNumber: save.slot_number })}
        </h3>
      </div>

      <div className="pt-3 border-t border-line text-xs text-ink-secondary space-y-1.5">
        <p className="flex items-center gap-2">
          <svg className="w-3.5 h-3.5 text-ink-muted flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
          <span className="truncate">{t('created', { date: formattedDate })}</span>
        </p>
        <p className="flex items-center gap-2">
          <svg className="w-3.5 h-3.5 text-ink-muted flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253" />
          </svg>
          <span>{t('sessionCount', { count: save.session_count })}</span>
        </p>
      </div>
    </Card>
  );
}
