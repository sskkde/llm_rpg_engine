'use client';

import React, { use, useCallback, useEffect, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { useRouter } from '@/i18n/navigation';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Badge } from '@/components/ui/Badge';
import { Loading } from '@/components/ui/Loading';
import { ErrorMessage } from '@/components/ui/ErrorMessage';
import { SessionList } from '@/components/saves/SessionList';
import { MvpPlayerFlow } from '@/components/game/MvpPlayerFlow';
import { getSaveSlot, getWorldState, loadSession, manualSave } from '@/lib/api';
import type { SaveSlotDetail } from '@/types/api';

export default function SaveDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return (
    <ProtectedRoute>
      <SaveDetailContent saveId={id} />
    </ProtectedRoute>
  );
}

function SaveDetailContent({ saveId }: { saveId: string }) {
  const router = useRouter();
  const t = useTranslations('Saves');
  const format = useFormatter();
  const [save, setSave] = useState<SaveSlotDetail | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isStartingGame, setIsStartingGame] = useState(false);

  const fetchSave = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await getSaveSlot(saveId);
      setSave(data);
    } catch (err: unknown) {
      const status = (err as { status?: number })?.status;
      if (status === 404) {
        setError(t('saveNotFound'));
      } else if (status === 403) {
        setError(t('noPermission'));
      } else {
        setError(t('failedToLoadDetails'));
      }
    } finally {
      setIsLoading(false);
    }
  }, [saveId, t]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchSave();
  }, [fetchSave]);

  const handleLoadSession = async (sessionId: string) => {
    try {
      await loadSession(sessionId);
      router.push(`/game/${sessionId}`);
    } catch {
      setError(t('failedToLoadSession'));
    }
  };

  const handleStartNewGame = (instance: { session_id: string }) => {
    router.push(`/game/${instance.session_id}`);
  };

  const handleStartLegacyGame = async () => {
    if (!save) return;

    setIsStartingGame(true);
    setError(null);

    try {
      const worldState = await getWorldState();
      const result = await manualSave({
        world_id: worldState.world.id,
        save_slot_id: save.id,
        current_chapter_id: worldState.chapters[0]?.id,
      });
      await loadSession(result.session_id);
      router.push(`/game/${result.session_id}`);
    } catch {
      setError(t('failedToStartGame'));
    } finally {
      setIsStartingGame(false);
    }
  };

  if (isLoading) {
    return (
      <div className="min-h-[calc(100vh-4rem)] flex justify-center items-center py-12 bg-canvas">
        <Loading size="lg" text={t('loadingDetails')} />
      </div>
    );
  }

  if (error) {
    return (
      <div className="max-w-4xl mx-auto px-4 py-10">
        <ErrorMessage message={error} variant="card" onRetry={fetchSave} />
        <div className="mt-4">
          <Button variant="ghost" onClick={() => router.push('/saves')}>
            {t('backToSaves')}
          </Button>
        </div>
      </div>
    );
  }

  if (!save) return null;

  return (
    <div className="min-h-[calc(100vh-4rem)] bg-canvas ink-atmosphere">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 py-10">
        <div className="mb-6">
          <Button variant="ghost" size="sm" onClick={() => router.push('/saves')}>
            <svg className="w-4 h-4 mr-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M15 19l-7-7 7-7" />
            </svg>
            {t('backToSaves')}
          </Button>
        </div>

        <Card variant="elevated" padding="lg" className="mb-8">
          <div className="flex flex-wrap items-center gap-3 mb-2">
            <h1 className="font-display text-2xl sm:text-3xl font-bold text-ink">
              {save.name || t('saveSlot', { slotNumber: save.slot_number })}
            </h1>
            <Badge variant="default" size="md">
              {t('slotNumber', { slotNumber: save.slot_number })}
            </Badge>
          </div>
          <p className="text-sm text-ink-secondary">
            {t('created', {
              date: format.dateTime(new Date(save.created_at), { dateStyle: 'medium', timeStyle: 'short' }),
            })}
          </p>
        </Card>

        <MvpPlayerFlow onStarted={handleStartNewGame} />

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between mb-4 mt-8">
          <h2 className="font-display text-xl font-semibold text-ink">
            {t('sessions')}
          </h2>
          <Button
            variant="outline"
            size="sm"
            onClick={handleStartLegacyGame}
            isLoading={isStartingGame}
            disabled={isStartingGame}
            data-testid="start-legacy-game"
          >
            {isStartingGame ? t('startingGame') : t('startLegacyGame')}
          </Button>
        </div>

        <Card padding="md">
          <SessionList
            sessions={save.sessions || []}
            isLoading={false}
            onLoadSession={handleLoadSession}
          />
        </Card>
      </div>
    </div>
  );
}
