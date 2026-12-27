'use client';

import React, { useState, useEffect, useRef } from 'react';
import { useTranslations } from 'next-intl';
import { Loading } from '@/components/ui/Loading';
import { getPlayerQuests, getPlayerQuestDetail } from '@/lib/api';
import type { PlayerQuestSummary, PlayerQuestDetail } from '@/types/api';

interface QuestJournalPanelProps {
  sessionId: string;
}

type GameTranslator = ReturnType<typeof useTranslations<'Game'>>;

function StatusBadge({ status, t }: { status: string; t: GameTranslator }) {
  const statusConfig: Record<string, { bg: string; text: string; label: string }> = {
    active: {
      bg: 'bg-jade/15 border border-jade/25',
      text: 'text-jade',
      label: t('questActive'),
    },
    completed: {
      bg: 'bg-mineral/15 border border-mineral/25',
      text: 'text-mineral',
      label: t('questCompleted'),
    },
    failed: {
      bg: 'bg-cinnabar/15 border border-cinnabar/30',
      text: 'text-cinnabar',
      label: t('questFailed'),
    },
    abandoned: {
      bg: 'bg-subtle border border-line',
      text: 'text-ink-muted',
      label: t('questAbandoned'),
    },
  };

  const config = statusConfig[status] || statusConfig.active;

  return (
    <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium flex-shrink-0 ${config.bg} ${config.text}`}>
      {config.label}
    </span>
  );
}

function ObjectiveItem({ objective }: { objective: { step_no: number; objective: string; completed: boolean } }) {
  return (
    <div className="flex items-start gap-2 text-xs">
      <span className={`flex-shrink-0 w-4 h-4 mt-0.5 rounded border ${
        objective.completed
          ? 'bg-jade border-jade text-[#fbf8f1]'
          : 'border-line-strong bg-subtle/40'
      } flex items-center justify-center`}>
        {objective.completed && (
          <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" />
          </svg>
        )}
      </span>
      <span className={objective.completed ? 'text-ink-muted line-through' : 'text-ink'}>
        {objective.objective}
      </span>
    </div>
  );
}

function QuestListItem({
  quest,
  isSelected,
  onSelect,
  t,
}: {
  quest: PlayerQuestSummary;
  isSelected: boolean;
  onSelect: () => void;
  t: GameTranslator;
}) {
  const completedObjectives = quest.objectives.filter(o => o.completed).length;
  const totalObjectives = quest.objectives.length;

  return (
    <button
      onClick={onSelect}
      className={`w-full text-left px-3 py-2.5 rounded-xl border transition-colors focus:outline-none focus:ring-2 focus:ring-gold/50 cursor-pointer ${
        isSelected
          ? 'bg-gold/12 border-gold/35'
          : 'border-transparent hover:bg-subtle/60'
      }`}
      aria-pressed={isSelected}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <p className={`text-sm font-medium truncate ${isSelected ? 'text-gold' : 'text-ink'}`}>
            {quest.title}
          </p>
          <p className="text-xs text-ink-secondary mt-0.5 line-clamp-1">
            {quest.description}
          </p>
        </div>
        <StatusBadge status={quest.status} t={t} />
      </div>
      {totalObjectives > 0 && (
        <div className="mt-2 flex items-center gap-2 text-xs text-ink-muted font-mono">
          <span>{completedObjectives}/{totalObjectives}</span>
          <div className="flex-1 h-1.5 bg-subtle rounded-full overflow-hidden border border-line">
            <div
              className="h-full bg-jade transition-all duration-300"
              style={{ width: `${(completedObjectives / totalObjectives) * 100}%` }}
            />
          </div>
        </div>
      )}
    </button>
  );
}

function QuestDetailView({
  quest,
  t,
}: {
  quest: PlayerQuestDetail;
  t: GameTranslator;
}) {
  return (
    <div className="space-y-3.5">
      <p className="text-xs text-ink-secondary leading-relaxed">
        {quest.description}
      </p>

      <div className="flex items-center gap-2.5 text-xs text-ink-muted">
        <StatusBadge status={quest.status} t={t} />
        <span>{t('questStage', { stage: quest.stage })}</span>
      </div>

      {quest.started_at && (
        <p className="text-[11px] text-ink-muted">
          {t('questStarted', { date: new Date(quest.started_at).toLocaleDateString() })}
        </p>
      )}
      {quest.completed_at && (
        <p className="text-[11px] text-ink-muted">
          {t('questCompletedDate', { date: new Date(quest.completed_at).toLocaleDateString() })}
        </p>
      )}

      {quest.objectives.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-xs font-medium text-ink">
            {t('questObjectives')}
          </h4>
          <div className="space-y-1.5">
            {quest.objectives.map((objective) => (
              <ObjectiveItem key={objective.step_no} objective={objective} />
            ))}
          </div>
        </div>
      )}

      {quest.steps && quest.steps.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-xs font-medium text-ink">
            {t('questSteps')}
          </h4>
          <div className="space-y-1.5">
            {(quest.steps || []).map((step, index) => (
              <div
                key={index}
                className={`flex items-start gap-2 text-xs ${
                  step.completed ? 'text-ink-muted' : 'text-ink'
                }`}
              >
                <span className={`flex-shrink-0 w-5 h-5 rounded-full flex items-center justify-center text-[11px] font-mono font-medium ${
                  step.completed
                    ? 'bg-subtle text-ink-muted border border-line'
                    : 'bg-gold/15 text-gold border border-gold/30'
                }`}>
                  {step.stage}
                </span>
                <span className={`pt-0.5 ${step.completed ? 'line-through' : ''}`}>
                  {step.description}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export function QuestJournalPanel({ sessionId }: QuestJournalPanelProps) {
  const t = useTranslations('Game');
  const [quests, setQuests] = useState<PlayerQuestSummary[]>([]);
  const [selectedQuest, setSelectedQuest] = useState<PlayerQuestDetail | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showNewQuestToast, setShowNewQuestToast] = useState(false);
  const prevQuestCountRef = useRef(0);

  useEffect(() => {
    let mounted = true;

    const fetchQuests = async () => {
      setIsLoading(true);
      setError(null);
      try {
        const data = await getPlayerQuests(sessionId);
        if (mounted) {
          if (prevQuestCountRef.current === 0 && data.length > 0) {
            setShowNewQuestToast(true);
          }
          prevQuestCountRef.current = data.length;

          setQuests(data);
          if (data.length > 0) {
            const detail = await getPlayerQuestDetail(sessionId, data[0].quest_id);
            if (mounted) {
              setSelectedQuest(detail);
            }
          }
        }
      } catch {
        if (mounted) {
          setError(t('questsLoadError'));
        }
      } finally {
        if (mounted) {
          setIsLoading(false);
        }
      }
    };

    fetchQuests();

    return () => {
      mounted = false;
    };
  }, [sessionId, t]);

  useEffect(() => {
    if (!showNewQuestToast) return;

    const timer = setTimeout(() => {
      setShowNewQuestToast(false);
    }, 4000);

    return () => clearTimeout(timer);
  }, [showNewQuestToast]);

  const handleSelectQuest = async (questId: string) => {
    setIsLoadingDetail(true);
    try {
      const detail = await getPlayerQuestDetail(sessionId, questId);
      setSelectedQuest(detail);
    } catch {
    } finally {
      setIsLoadingDetail(false);
    }
  };

  if (isLoading) {
    return (
      <div className="bg-surface rounded-2xl border border-line p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
          {t('questJournal')}
        </h3>
        <div className="flex justify-center py-4">
          <Loading size="md" text={t('loadingQuests')} />
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="bg-surface rounded-2xl border border-cinnabar/30 p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
          {t('questJournal')}
        </h3>
        <p className="text-cinnabar text-sm">{error}</p>
      </div>
    );
  }

  if (quests.length === 0) {
    return (
      <div className="bg-surface rounded-2xl border border-line p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-2">
          {t('questJournal')}
        </h3>
        <p className="text-ink-muted text-sm">{t('noQuestsYet')}</p>
      </div>
    );
  }

  return (
    <div className="bg-surface rounded-2xl border border-line overflow-hidden">
      {showNewQuestToast && (
        <div
          className="bg-jade/12 px-4 py-2 border-b border-jade/25"
          role="alert"
        >
          <p className="text-xs font-medium text-jade">
            新的任务线索已记录
          </p>
        </div>
      )}
      <div className="px-4 py-3 border-b border-line flex items-center justify-between">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted">
          {t('questJournal')}
        </h3>
        <span className="text-xs font-mono text-ink-muted">
          {t('questCount', { count: quests.length })}
        </span>
      </div>

      <div className="divide-y divide-line">
        <div className="max-h-[200px] overflow-y-auto p-2 space-y-1">
          {quests.map((quest) => (
            <QuestListItem
              key={quest.quest_id}
              quest={quest}
              isSelected={selectedQuest?.quest_id === quest.quest_id}
              onSelect={() => handleSelectQuest(quest.quest_id)}
              t={t}
            />
          ))}
        </div>

        <div className="max-h-[260px] overflow-y-auto bg-subtle/25">
          {isLoadingDetail ? (
            <div className="flex justify-center py-8">
              <Loading size="sm" />
            </div>
          ) : selectedQuest ? (
            <div className="p-4">
              <QuestDetailView quest={selectedQuest} t={t} />
            </div>
          ) : (
            <div className="flex items-center justify-center py-10 text-ink-muted text-xs">
              {t('selectQuest')}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
