'use client';

import React from 'react';
import { useTranslations } from 'next-intl';
import { AdventureLogEntry } from '@/types/api';

interface LogPanelProps {
  entries: AdventureLogEntry[];
  selectedEntryId?: string | null;
  onSelectEntry?: (entry: AdventureLogEntry) => void;
}

export function LogPanel({ entries, selectedEntryId, onSelectEntry }: LogPanelProps) {
  const t = useTranslations('Game');

  if (entries.length === 0) {
    return (
      <div data-testid="adventure-log" className="bg-surface rounded-2xl border border-line p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-2">
          {t('adventureLog')}
        </h3>
        <p className="text-ink-muted text-sm">{t('noTurnsYet')}</p>
      </div>
    );
  }

  return (
    <div data-testid="adventure-log" className="bg-surface rounded-2xl border border-line p-4">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted">
          {t('adventureLog')}
        </h3>
        <span className="text-xs font-mono text-ink-muted tabular-nums">
          {entries.length}
        </span>
      </div>
      <div className="space-y-2 max-h-[380px] overflow-y-auto pr-1">
        {entries.map((entry) => {
          const isInitialScene = entry.event_type === 'initial_scene';
          const isSelected = selectedEntryId === entry.id;
          const title = isInitialScene
            ? t('initialScene')
            : t('turn', { turnIndex: entry.turn_no }) + (entry.action ? `: ${entry.action}` : '');

          return (
            <div
              key={entry.id}
              data-testid="adventure-log-entry"
              className={`relative text-sm border-l-2 pl-3 transition-colors ${
                isSelected ? 'border-gold' : 'border-line-strong'
              }`}
            >
              <span
                aria-hidden="true"
                className={`absolute -left-[5px] top-3 w-2 h-2 rotate-45 ${
                  isSelected ? 'bg-gold' : 'bg-subtle border border-line-strong'
                }`}
              />
              <button
                aria-pressed={isSelected}
                onClick={() => onSelectEntry?.(entry)}
                className={`w-full rounded-lg px-2.5 py-2 text-left transition-colors focus:outline-none focus:ring-2 focus:ring-gold/50 cursor-pointer ${
                  isSelected
                    ? 'bg-gold/12 border border-gold/25'
                    : 'border border-transparent hover:bg-subtle/60'
                }`}
                aria-label={`${t('showLogEntry')}: ${title}`}
              >
                <p className={`text-xs font-medium ${isSelected ? 'text-gold' : 'text-ink'}`}>
                  {title}
                </p>
                <p className="text-xs text-ink-secondary mt-1 line-clamp-2 font-narrative leading-relaxed">
                  {entry.narration}
                </p>
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
