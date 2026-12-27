'use client';

import React, { useState, useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { Loading } from '@/components/ui/Loading';
import {
  getPlayerRelationships,
  getPlayerRelationshipsSummary,
} from '@/lib/api';
import type { PlayerRelationship, RelationshipSummary } from '@/types/api';

interface RelationshipPanelProps {
  sessionId: string;
}

type SortMode = 'trust' | 'respect' | 'fear';

function getScoreColor(score: number): string {
  if (score >= 70) return 'bg-jade';
  if (score >= 40) return 'bg-gold';
  return 'bg-cinnabar';
}

function getScoreTextColor(score: number): string {
  if (score >= 70) return 'text-jade';
  if (score >= 40) return 'text-gold';
  return 'text-cinnabar';
}

function getScoreBgLight(score: number): string {
  if (score >= 70) return 'bg-jade/8 border-jade/20';
  if (score >= 40) return 'bg-gold/8 border-gold/20';
  return 'bg-cinnabar/8 border-cinnabar/20';
}

export function RelationshipPanel({ sessionId }: RelationshipPanelProps) {
  const t = useTranslations('Game');

  const [relationships, setRelationships] = useState<PlayerRelationship[]>([]);
  const [summary, setSummary] = useState<RelationshipSummary | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sortMode, setSortMode] = useState<SortMode>('trust');
  const [expandedNpcId, setExpandedNpcId] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;

    const fetchData = async () => {
      setIsLoading(true);
      setError(null);
      try {
        const [relsData, summaryData] = await Promise.all([
          getPlayerRelationships(sessionId, sortMode),
          getPlayerRelationshipsSummary(sessionId),
        ]);
        if (mounted) {
          setRelationships(relsData);
          setSummary(summaryData);
        }
      } catch (err) {
        if (mounted) {
          setError(err instanceof Error ? err.message : 'Failed to load relationships');
        }
      } finally {
        if (mounted) {
          setIsLoading(false);
        }
      }
    };

    fetchData();

    return () => {
      mounted = false;
    };
  }, [sessionId, sortMode]);

  const fetchData = async () => {
    setIsLoading(true);
    setError(null);
    try {
      const [relsData, summaryData] = await Promise.all([
        getPlayerRelationships(sessionId, sortMode),
        getPlayerRelationshipsSummary(sessionId),
      ]);
      setRelationships(relsData);
      setSummary(summaryData);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load relationships');
    } finally {
      setIsLoading(false);
    }
  };

  const toggleExpand = (npcId: string) => {
    setExpandedNpcId(expandedNpcId === npcId ? null : npcId);
  };

  if (isLoading) {
    return (
      <div className="bg-surface rounded-2xl border border-line p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
          {t('relationships')}
        </h3>
        <Loading size="sm" text={t('loading')} />
      </div>
    );
  }

  if (error) {
    return (
      <div className="bg-surface rounded-2xl border border-cinnabar/30 p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-2">
          {t('relationships')}
        </h3>
        <p className="text-sm text-cinnabar">{error}</p>
        <button
          onClick={fetchData}
          className="mt-2 text-xs text-gold hover:underline cursor-pointer"
        >
          {t('retry')}
        </button>
      </div>
    );
  }

  return (
    <div className="bg-surface rounded-2xl border border-line p-4">
      <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
        {t('relationships')}
      </h3>

      {relationships.length === 0 ? (
        <p className="text-ink-muted text-sm italic">
          {t('noRelationships')}
        </p>
      ) : (
        <>
          {summary && (
            <div className="mb-3.5 p-3 bg-subtle/50 border border-line rounded-xl space-y-1.5">
              <div className="flex justify-between text-xs">
                <span className="text-ink-secondary">{t('totalNpcs')}</span>
                <span className="font-mono font-medium text-ink">{summary.total_npcs}</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-ink-secondary">{t('avgTrust')}</span>
                <span className={`font-mono font-medium ${getScoreTextColor(summary.average_trust)}`}>
                  {summary.average_trust.toFixed(1)}
                </span>
              </div>
              {summary.highest_trust && (
                <div className="flex justify-between text-xs gap-2">
                  <span className="text-ink-secondary">{t('highestTrust')}</span>
                  <span className="font-medium text-jade truncate">
                    {summary.highest_trust.npc_name} ({summary.highest_trust.trust_score})
                  </span>
                </div>
              )}
              {summary.lowest_trust && (
                <div className="flex justify-between text-xs gap-2">
                  <span className="text-ink-secondary">{t('lowestTrust')}</span>
                  <span className="font-medium text-cinnabar truncate">
                    {summary.lowest_trust.npc_name} ({summary.lowest_trust.trust_score})
                  </span>
                </div>
              )}
            </div>
          )}

          <div className="flex flex-wrap gap-1.5 mb-3">
            {(['trust', 'respect', 'fear'] as SortMode[]).map((mode) => (
              <button
                key={mode}
                onClick={() => setSortMode(mode)}
                className={`px-2.5 py-1 text-xs rounded-full border transition-colors cursor-pointer ${
                  sortMode === mode
                    ? 'bg-gold/15 border-gold/35 text-gold font-medium'
                    : 'bg-subtle/60 border-line text-ink-secondary hover:text-ink hover:bg-hover'
                }`}
              >
                {t(`sortBy${mode.charAt(0).toUpperCase() + mode.slice(1)}`)}
              </button>
            ))}
          </div>

          <div className="space-y-2 max-h-[300px] overflow-y-auto pr-1">
            {relationships.map((rel) => (
              <div key={rel.npc_id}>
                <button
                  onClick={() => toggleExpand(rel.npc_id)}
                  className={`w-full text-left p-2.5 rounded-xl border transition-colors hover:border-gold/35 cursor-pointer ${getScoreBgLight(rel.trust_score)}`}
                >
                  <div className="flex justify-between items-center mb-1.5">
                    <span className="text-sm font-medium text-ink">
                      {rel.npc_name}
                    </span>
                    <span className={`text-xs font-mono font-medium ${getScoreTextColor(rel.trust_score)}`}>
                      {rel.trust_score}
                    </span>
                  </div>
                  <div className="w-full bg-subtle rounded-full h-1.5 overflow-hidden">
                    <div
                      className={`h-1.5 rounded-full transition-all ${getScoreColor(rel.trust_score)}`}
                      style={{ width: `${Math.min(100, Math.max(0, rel.trust_score))}%` }}
                    />
                  </div>
                </button>

                {expandedNpcId === rel.npc_id && (
                  <div className="mt-1.5 p-3 bg-subtle/50 border border-line rounded-xl text-xs space-y-2">
                    <div className="flex justify-between items-center">
                      <span className="text-ink-secondary">{t('trustScore')}</span>
                      <div className="flex items-center gap-2">
                        <div className="w-16 bg-surface rounded-full h-1.5 overflow-hidden border border-line">
                          <div
                            className={`h-1.5 rounded-full ${getScoreColor(rel.trust_score)}`}
                            style={{ width: `${Math.min(100, Math.max(0, rel.trust_score))}%` }}
                          />
                        </div>
                        <span className={`font-mono font-medium w-7 text-right ${getScoreTextColor(rel.trust_score)}`}>
                          {rel.trust_score}
                        </span>
                      </div>
                    </div>
                    <div className="flex justify-between items-center">
                      <span className="text-ink-secondary">{t('respectScore')}</span>
                      <div className="flex items-center gap-2">
                        <div className="w-16 bg-surface rounded-full h-1.5 overflow-hidden border border-line">
                          <div
                            className={`h-1.5 rounded-full ${getScoreColor(rel.respect_score)}`}
                            style={{ width: `${Math.min(100, Math.max(0, rel.respect_score))}%` }}
                          />
                        </div>
                        <span className={`font-mono font-medium w-7 text-right ${getScoreTextColor(rel.respect_score)}`}>
                          {rel.respect_score}
                        </span>
                      </div>
                    </div>
                    <div className="flex justify-between items-center">
                      <span className="text-ink-secondary">{t('fearScore')}</span>
                      <div className="flex items-center gap-2">
                        <div className="w-16 bg-surface rounded-full h-1.5 overflow-hidden border border-line">
                          <div
                            className={`h-1.5 rounded-full ${getScoreColor(rel.fear_score)}`}
                            style={{ width: `${Math.min(100, Math.max(0, rel.fear_score))}%` }}
                          />
                        </div>
                        <span className={`font-mono font-medium w-7 text-right ${getScoreTextColor(rel.fear_score)}`}>
                          {rel.fear_score}
                        </span>
                      </div>
                    </div>
                    {rel.last_interaction_turn !== undefined && (
                      <div className="flex justify-between pt-1.5 border-t border-line">
                        <span className="text-ink-muted">{t('lastInteraction')}</span>
                        <span className="text-ink-secondary">
                          {t('turn', { turnIndex: rel.last_interaction_turn })}
                        </span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
