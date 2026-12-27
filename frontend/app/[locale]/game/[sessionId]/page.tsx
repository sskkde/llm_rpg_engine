'use client';

import { useState, useEffect, useCallback, use } from 'react';
import { useTranslations } from 'next-intl';
import { useRouter } from '@/i18n/navigation';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { Loading } from '@/components/ui/Loading';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { ErrorMessage } from '@/components/ui/ErrorMessage';
import { Tabs, TabList, Tab, TabPanel } from '@/components/ui/Tabs';
import { NarrationPanel } from '@/components/game/NarrationPanel';
import { ActionInput } from '@/components/game/ActionInput';
import { MvpActionsPanel } from '@/components/game/MvpActionsPanel';
import { RecommendedActions } from '@/components/game/RecommendedActions';
import { StatePanel } from '@/components/game/StatePanel';
import { LogPanel } from '@/components/game/LogPanel';
import { LocationMapPanel } from '@/components/game/LocationMapPanel';
import { InventoryPanel } from '@/components/game/InventoryPanel';
import { ConnectionStatus } from '@/components/game/ConnectionStatus';
import { TurnErrorPanel } from '@/components/game/TurnErrorPanel';
import { QuestJournalPanel } from '@/components/game/QuestJournalPanel';
import { RelationshipPanel } from '@/components/game/RelationshipPanel';
import { SceneBackground } from '@/components/assets/SceneBackground';
import { BGMControl } from '@/components/assets/BGMControl';
import { SettingsPanel } from '@/components/game/SettingsPanel';
import { NPCPortrait } from '@/components/assets/NPCPortrait';
import { useTurnStream } from '@/hooks/useTurnStream';
import { getSessionSnapshot, getAdventureLog, getPlayerCurrentLocation } from '@/lib/api';
import type { SessionSnapshot, AdventureLogEntry, SessionNPC, StructuredPlayerAction } from '@/types/api';

/**
 * Extracts time of day from a time string.
 * Used to determine scene background gradient and lighting.
 */
function extractTimeOfDay(currentTime?: string): string | undefined {
  if (!currentTime) return undefined;
  const lower = currentTime.toLowerCase();
  if (lower.includes('night') || lower.includes('evening')) return 'night';
  if (lower.includes('morning') || lower.includes('dawn')) return 'morning';
  if (lower.includes('afternoon')) return 'afternoon';
  return undefined;
}

function readableError(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === 'object' && error !== null && 'detail' in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === 'string' && detail) return detail;
  }
  return fallback;
}

export default function GameSessionPage({ params }: { params: Promise<{ sessionId: string }> }) {
  const { sessionId } = use(params);
  return (
    <ProtectedRoute>
      <GameSessionContent key={sessionId} sessionId={sessionId} />
    </ProtectedRoute>
  );
}

export function GameSessionContent({ sessionId }: { sessionId: string }) {
  const [snapshot, setSnapshot] = useState<SessionSnapshot | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [npcs, setNpcs] = useState<SessionNPC[]>([]);
  const [logEntries, setLogEntries] = useState<AdventureLogEntry[]>([]);
  const [selectedLogEntryId, setSelectedLogEntryId] = useState<string | null>(null);
  const [recommendedActions, setRecommendedActions] = useState<string[]>([]);
  const [affordancesRefreshToken, setAffordancesRefreshToken] = useState(0);

  const {
    isStreaming,
    isPending,
    isComplete,
    narration,
    error,
    usedFallback,
    streamingDuration,
    currentStage,
    streamFallbackNotice,
    recoveryState,
    lastResult,
    submitTurn,
    clearError,
    recoverPendingTurn,
  } = useTurnStream(sessionId);
  const stageLabel = currentStage?.label ?? null;
  const t = useTranslations('Game');
  const router = useRouter();

  const defaultRecommendedActions = useCallback(() => [
    t('defaultActions.lookAround'),
    t('defaultActions.checkStatus'),
    t('continueForward'),
  ], [t]);

  const syncRecommendedActions = useCallback((entries: AdventureLogEntry[]) => {
    const latestActions = entries.length > 0 ? entries[entries.length - 1].recommended_actions ?? [] : [];
    setRecommendedActions(latestActions.length > 0 ? latestActions : defaultRecommendedActions());
  }, [defaultRecommendedActions]);

  const refreshSnapshot = useCallback(async () => {
    const data = await getSessionSnapshot(sessionId);
    setSnapshot(data);
    return data;
  }, [sessionId]);

  const loadPage = useCallback(async () => {
    const [snapshotResult, locationResult, logResult, recoveryResult] = await Promise.allSettled([
      getSessionSnapshot(sessionId),
      getPlayerCurrentLocation(sessionId),
      getAdventureLog(sessionId),
      recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 }),
    ]);
    const failures: string[] = [];

    if (snapshotResult.status === 'fulfilled') {
      setSnapshot(snapshotResult.value);
    } else {
      failures.push(readableError(snapshotResult.reason, t('error')));
    }

    if (locationResult.status === 'fulfilled') {
      // Use the authenticated player's current-location projection. The debug
      // session-NPC endpoint is not part of the player flow.
      const present = locationResult.value.npcs_present ?? [];
      const currentId = locationResult.value.location_id;
      setNpcs(present.map((npc) => ({ npc_id: npc.npc_id, name: npc.name, location_id: currentId })));
    } else {
      failures.push(readableError(locationResult.reason, t('error')));
    }

    if (logResult.status === 'fulfilled') {
      setLogEntries(logResult.value);
      syncRecommendedActions(logResult.value);
    } else {
      failures.push(readableError(logResult.reason, t('error')));
      setRecommendedActions(defaultRecommendedActions());
    }

    if (recoveryResult.status === 'rejected') {
      failures.push(readableError(recoveryResult.reason, t('recoveryError')));
    }
    setLoadError(failures.length > 0 ? failures.join(' · ') : null);
    setIsLoading(false);
  }, [defaultRecommendedActions, recoverPendingTurn, sessionId, syncRecommendedActions, t]);

  const retryLoadPage = useCallback(() => {
    setIsLoading(true);
    setLoadError(null);
    void loadPage();
  }, [loadPage]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => active ? loadPage() : undefined);
    return () => {
      active = false;
    };
  }, [loadPage]);

  const handleAction = useCallback(async (action: string, structuredAction?: StructuredPlayerAction) => {
    setSelectedLogEntryId(null);
    const result = await submitTurn(action, structuredAction);
    if (!result) return;

    const resultActions = result.recommended_actions ?? [];
    setRecommendedActions(
      resultActions.length > 0 ? resultActions : defaultRecommendedActions()
    );
    const [logResult, snapshotResult, locationResult] = await Promise.allSettled([
      getAdventureLog(sessionId),
      refreshSnapshot(),
      getPlayerCurrentLocation(sessionId),
    ]);
    const failures: string[] = [];
    if (logResult.status === 'fulfilled') {
      setLogEntries(logResult.value);
      if (resultActions.length === 0) syncRecommendedActions(logResult.value);
    } else {
      failures.push(readableError(logResult.reason, t('error')));
    }
    if (snapshotResult.status === 'rejected') {
      failures.push(readableError(snapshotResult.reason, t('error')));
    }
    if (locationResult.status === 'fulfilled') {
      const present = locationResult.value.npcs_present ?? [];
      const currentId = locationResult.value.location_id;
      setNpcs(present.map((npc) => ({ npc_id: npc.npc_id, name: npc.name, location_id: currentId })));
    } else {
      failures.push(readableError(locationResult.reason, t('error')));
    }
    setAffordancesRefreshToken((value) => value + 1);
    setLoadError(failures.length > 0 ? failures.join(' · ') : null);
  }, [defaultRecommendedActions, refreshSnapshot, sessionId, submitTurn, syncRecommendedActions, t]);

  const handleCheckReceipt = useCallback(async () => {
    const recovered = await recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
    if (recovered) {
      setIsLoading(true);
      setLoadError(null);
      setAffordancesRefreshToken((value) => value + 1);
      await loadPage();
    }
  }, [loadPage, recoverPendingTurn]);

  const selectedLogEntry = selectedLogEntryId
    ? logEntries.find((entry) => entry.id === selectedLogEntryId)
    : undefined;

  const currentNarration = isStreaming
    ? narration
    : selectedLogEntry
      ? selectedLogEntry.narration
      : logEntries.length > 0
      ? logEntries[logEntries.length - 1].narration
      : lastResult?.narration ?? '';

  if (isLoading) {
    return (
      <div className="min-h-[calc(100vh-4rem)] flex items-center justify-center py-12 bg-canvas">
        <Loading size="lg" text={t('loadingGameSession')} />
      </div>
    );
  }

  const currentLocationId = snapshot?.session_state?.current_location_id;
  const timeOfDay = extractTimeOfDay(snapshot?.session_state?.current_time);
  const outcomeStatus = lastResult?.content_outcome?.status;
  const terminalOutcome = outcomeStatus === 'succeeded' || outcomeStatus === 'failed';
  const outcomeReason = typeof lastResult?.content_outcome?.reason === 'string'
    ? lastResult.content_outcome.reason
    : '';
  const recoveryMessage = recoveryState === 'pending'
    ? t('recoveryPending')
    : recoveryState === 'unconfirmed'
      ? t('recoveryUnconfirmed')
      : recoveryState === 'incomplete'
        ? t('recoveryIncomplete')
        : recoveryState === 'aborted'
          ? t('recoveryAborted')
          : recoveryState === 'error'
            ? t('recoveryError')
            : t('recoveryPending');
  const npcsAtLocation = currentLocationId
    ? npcs.filter((npc) => npc.location_id === currentLocationId)
    : [];

  return (
    <div className="min-h-[calc(100vh-4rem)] bg-canvas ink-atmosphere">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6">
        {/* Top Command Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 pb-4 mb-5 border-b border-line">
          <div className="flex items-center gap-3">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => router.push('/saves')}
              className="px-2.5 text-ink-secondary"
            >
              <svg className="w-4 h-4 mr-1" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M15 19l-7-7 7-7" />
              </svg>
              <span className="hidden sm:inline">{t('backToSavesShort')}</span>
            </Button>
            <h1 className="font-display text-xl sm:text-2xl font-bold text-ink tracking-wide">
              {t('adventure')}
            </h1>
          </div>
          <div className="flex items-center gap-2 sm:gap-3">
            <BGMControl locationId={currentLocationId} sessionId={sessionId} />
            <ConnectionStatus isStreaming={isStreaming} usedFallback={usedFallback} />
            <SettingsPanel sessionId={sessionId} />
          </div>
        </div>

        {loadError ? (
          <ErrorMessage
            message={loadError}
            onRetry={retryLoadPage}
            variant="card"
            className="mb-4"
            data-testid="game-load-error"
          />
        ) : null}

        {isPending && !isStreaming ? (
          <div
            role="status"
            data-testid="turn-recovery-status"
            className="my-4 rounded-2xl border border-gold/40 bg-gold/10 p-4 text-ink"
          >
            <p className="text-sm">{recoveryMessage}</p>
            {error ? <p className="mt-2 text-xs text-ink-secondary">{error}</p> : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="mt-3"
              disabled={isStreaming}
              onClick={() => void handleCheckReceipt()}
              data-testid="check-turn-receipt"
            >
              {t('checkReceipt')}
            </Button>
          </div>
        ) : null}

        {terminalOutcome ? (
          <Card
            role="status"
            variant="elevated"
            padding="lg"
            data-testid="terminal-outcome"
            className="my-4 text-center sm:text-left flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4"
          >
            <div>
              <h2 className="font-display text-xl font-bold text-gold">
                {t(outcomeStatus === 'succeeded' ? 'storySucceeded' : 'storyFailed')}
              </h2>
              {outcomeReason ? <p className="mt-1.5 text-sm text-ink-secondary">{outcomeReason}</p> : null}
            </div>
            <Button
              type="button"
              onClick={() => router.push('/saves')}
              data-testid="start-another-game"
            >
              {t('startAnotherGame')}
            </Button>
          </Card>
        ) : null}

        <TurnErrorPanel error={error} usedFallback={usedFallback} onDismiss={clearError} />
        {recoveryState === 'aborted' ? (
          <p role="status" data-testid="turn-explicitly-aborted" className="my-3 text-sm text-gold">
            {t('recoveryAborted')}
          </p>
        ) : null}

        {/* Single-tree responsive layout: Main Stage + Sticky Codex Sidebar */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start mt-4">
          {/* Primary Narrative & Action Stage */}
          <div className="lg:col-span-8 space-y-5 min-w-0">
            {currentLocationId && (
              <div className="space-y-3">
                <SceneBackground
                  locationId={currentLocationId}
                  sessionId={sessionId}
                  timeOfDay={timeOfDay}
                />

                {npcsAtLocation.length > 0 && (
                  <div
                    data-testid="npc-portraits"
                    className="flex items-center gap-3 overflow-x-auto pb-1"
                  >
                    <span className="text-xs font-medium text-ink-muted whitespace-nowrap flex-shrink-0">
                      {t('presentCharacters')}
                    </span>
                    <div className="flex items-center gap-3">
                      {npcsAtLocation.map((npc) => (
                        <NPCPortrait
                          key={npc.npc_id}
                          npcId={npc.npc_id}
                          sessionId={sessionId}
                          name={npc.name}
                        />
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            <NarrationPanel
              narration={currentNarration}
              isStreaming={isStreaming}
              isComplete={isComplete}
              streamingDuration={streamingDuration}
              stageLabel={stageLabel}
              fallbackNotice={streamFallbackNotice}
              isViewingHistory={Boolean(selectedLogEntry)}
              onReturnToLatest={() => setSelectedLogEntryId(null)}
            />

            {!terminalOutcome ? (
              <div className="space-y-4">
                <RecommendedActions
                  actions={recommendedActions}
                  onSelect={handleAction}
                  isDisabled={isPending}
                />
                <ActionInput onSubmit={handleAction} isDisabled={isPending} />
                <MvpActionsPanel
                  sessionId={sessionId}
                  isDisabled={isPending || isStreaming}
                  refreshToken={affordancesRefreshToken}
                  onSubmit={handleAction}
                />
              </div>
            ) : null}
          </div>

          {/* Single-mounted Codex Sidebar (stacks cleanly below on mobile, sticky on desktop) */}
          <aside className="lg:col-span-4 space-y-4 lg:sticky lg:top-20 min-w-0">
            <StatePanel snapshot={snapshot} />

            <div className="bg-surface rounded-2xl border border-line p-3 sm:p-4 shadow-[var(--shadow-card)]">
              <div className="flex items-center gap-2 mb-2 px-1">
                <span className="w-1.5 h-1.5 rotate-45 bg-gold inline-block" aria-hidden="true" />
                <h2 className="font-display text-sm font-semibold tracking-wider text-gold">
                  {t('codexTitle')}
                </h2>
              </div>

              <Tabs defaultTab="log">
                <TabList>
                  <Tab value="log">{t('tabLog')}</Tab>
                  <Tab value="map">{t('tabMap')}</Tab>
                  <Tab value="quests">{t('tabQuests')}</Tab>
                  <Tab value="inventory">{t('tabInventory')}</Tab>
                  <Tab value="relationships">{t('tabRelationships')}</Tab>
                </TabList>

                <TabPanel value="log" className="pt-3 pb-0">
                  <LogPanel
                    entries={logEntries}
                    selectedEntryId={selectedLogEntryId}
                    onSelectEntry={(entry) => setSelectedLogEntryId(entry.id)}
                  />
                </TabPanel>

                <TabPanel value="map" className="pt-3 pb-0">
                  <LocationMapPanel sessionId={sessionId} currentLocationId={currentLocationId} />
                </TabPanel>

                <TabPanel value="quests" className="pt-3 pb-0">
                  <QuestJournalPanel sessionId={sessionId} />
                </TabPanel>

                <TabPanel value="inventory" className="pt-3 pb-0">
                  <InventoryPanel sessionId={sessionId} />
                </TabPanel>

                <TabPanel value="relationships" className="pt-3 pb-0">
                  <RelationshipPanel sessionId={sessionId} />
                </TabPanel>
              </Tabs>
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
}
