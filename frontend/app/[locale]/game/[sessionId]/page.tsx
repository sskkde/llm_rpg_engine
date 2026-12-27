'use client';

import { useState, useEffect, useCallback, use } from 'react';
import {useTranslations} from 'next-intl';
import { useRouter } from '@/i18n/navigation';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { Loading } from '@/components/ui/Loading';
import { Button } from '@/components/ui/Button';
import { ErrorMessage } from '@/components/ui/ErrorMessage';
import { CollapsibleSection } from '@/components/ui/CollapsibleSection';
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

const DESKTOP_MEDIA_QUERY = '(min-width: 1024px)';

/**
 * Resolves the desktop breakpoint on the client so only one responsive panel
 * tree is mounted at a time. Returns null until the breakpoint is known so
 * neither tree can mount and fetch during the first render.
 */
function useIsDesktop(): boolean | null {
  const [isDesktop, setIsDesktop] = useState<boolean | null>(null);

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      setIsDesktop(false);
      return;
    }

    const mediaQuery = window.matchMedia(DESKTOP_MEDIA_QUERY);
    const update = () => setIsDesktop(mediaQuery.matches);
    update();

    if (typeof mediaQuery.addEventListener === 'function') {
      mediaQuery.addEventListener('change', update);
      return () => mediaQuery.removeEventListener('change', update);
    }

    mediaQuery.addListener(update);
    return () => mediaQuery.removeListener(update);
  }, []);

  return isDesktop;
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
  const isDesktop = useIsDesktop();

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
      <div className="flex justify-center py-12">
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
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6">
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100">
          {t('adventure')}
        </h1>
        <div className="flex items-center gap-4">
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
          data-testid="game-load-error"
        />
      ) : null}

      {isPending && !isStreaming ? (
        <div
          role="status"
          data-testid="turn-recovery-status"
          className="my-4 rounded-lg border border-amber-300 bg-amber-50 p-4 text-amber-900 dark:border-amber-700 dark:bg-amber-950/30 dark:text-amber-100"
        >
          <p>{recoveryMessage}</p>
          {error ? <p className="mt-2 text-sm">{error}</p> : null}
          <Button
            type="button"
            variant="outline"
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
        <div
          role="status"
          data-testid="terminal-outcome"
          className="my-4 rounded-xl border border-indigo-300 bg-indigo-50 p-5 text-slate-900 dark:border-indigo-700 dark:bg-indigo-950/30 dark:text-slate-100"
        >
          <h2 className="text-lg font-semibold">
            {t(outcomeStatus === 'succeeded' ? 'storySucceeded' : 'storyFailed')}
          </h2>
          {outcomeReason ? <p className="mt-2">{outcomeReason}</p> : null}
          <Button
            type="button"
            className="mt-4"
            onClick={() => router.push('/saves')}
            data-testid="start-another-game"
          >
            {t('startAnotherGame')}
          </Button>
        </div>
      ) : null}

      {currentLocationId && (
        <SceneBackground
          locationId={currentLocationId}
          sessionId={sessionId}
          timeOfDay={timeOfDay}
        />
      )}

      {npcsAtLocation.length > 0 && (
        <div data-testid="npc-portraits" className="flex gap-3 mt-3">
          {npcsAtLocation.map((npc) => (
            <NPCPortrait
              key={npc.npc_id}
              npcId={npc.npc_id}
              sessionId={sessionId}
            />
          ))}
        </div>
      )}

      <TurnErrorPanel error={error} usedFallback={usedFallback} onDismiss={clearError} />
      {recoveryState === 'aborted' ? (
        <p role="status" data-testid="turn-explicitly-aborted" className="my-3 text-sm text-amber-700 dark:text-amber-300">
          {t('recoveryAborted')}
        </p>
      ) : null}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 mt-4">
        <div className={isDesktop === true ? 'lg:col-span-2 space-y-4' : 'space-y-4'}>
          <NarrationPanel narration={currentNarration} isStreaming={isStreaming} isComplete={isComplete} streamingDuration={streamingDuration} stageLabel={stageLabel} fallbackNotice={streamFallbackNotice} />
          {/* TurnStageStatus removed - stage display is now integrated into NarrationPanel */}
          {!terminalOutcome ? (
            <>
              <MvpActionsPanel
                sessionId={sessionId}
                isDisabled={isPending || isStreaming}
                refreshToken={affordancesRefreshToken}
                onSubmit={handleAction}
              />
              <RecommendedActions
                actions={recommendedActions}
                onSelect={handleAction}
                isDisabled={isPending}
              />
              <ActionInput onSubmit={handleAction} isDisabled={isPending} />
            </>
          ) : null}

          {/* Mobile: Collapsible State and Log sections below main content */}
          {isDesktop === false ? (
            <div data-testid="mobile-panel-tree" className="space-y-4 pt-2">
            <CollapsibleSection
              id="mobile-state-section"
              title={t('characterState')}
              defaultOpen={true}
              summary={
                snapshot?.player_state && snapshot?.session_state
                  ? `${t('hp')}: ${snapshot.player_state.hp}/${snapshot.player_state.max_hp} · ${snapshot.session_state.active_mode}`
                  : undefined
              }
            >
              <div className="px-4 pb-4">
                <StatePanel snapshot={snapshot} />
              </div>
            </CollapsibleSection>

            <CollapsibleSection
              id="mobile-inventory-section"
              title={t('inventory')}
              defaultOpen={false}
            >
              <div className="px-4 pb-4">
                <InventoryPanel sessionId={sessionId} />
              </div>
            </CollapsibleSection>

            <CollapsibleSection
              id="mobile-location-section"
              title={t('locationMap')}
              defaultOpen={false}
            >
              <div className="px-4 pb-4">
                <LocationMapPanel sessionId={sessionId} currentLocationId={currentLocationId} />
              </div>
            </CollapsibleSection>

            <CollapsibleSection
              id="mobile-log-section"
              title={t('adventureLog')}
              defaultOpen={false}
              summary={logEntries.length > 0 ? t('logEntryCount', { count: logEntries.length }) : undefined}
            >
              <div className="px-4 pb-4">
                <LogPanel
                  entries={logEntries}
                  selectedEntryId={selectedLogEntryId}
                  onSelectEntry={(entry) => setSelectedLogEntryId(entry.id)}
                />
              </div>
            </CollapsibleSection>

            <CollapsibleSection
              id="mobile-quest-section"
              title={t('questJournal')}
              defaultOpen={false}
            >
              <div className="px-4 pb-4">
                <QuestJournalPanel sessionId={sessionId} />
              </div>
            </CollapsibleSection>

            <CollapsibleSection
              id="mobile-relationship-section"
              title={t('relationships')}
              defaultOpen={false}
            >
              <div className="px-4 pb-4">
                <RelationshipPanel sessionId={sessionId} />
              </div>
            </CollapsibleSection>
            </div>
          ) : null}
        </div>

        {/* Desktop: Side panel with State and Log */}
        {isDesktop === true ? (
          <div data-testid="desktop-panel-tree" className="space-y-4">
            <StatePanel snapshot={snapshot} />
            <InventoryPanel sessionId={sessionId} />
            <LocationMapPanel sessionId={sessionId} currentLocationId={currentLocationId} />
            <LogPanel
              entries={logEntries}
              selectedEntryId={selectedLogEntryId}
              onSelectEntry={(entry) => setSelectedLogEntryId(entry.id)}
            />
            <QuestJournalPanel sessionId={sessionId} />
            <RelationshipPanel sessionId={sessionId} />
          </div>
        ) : null}
      </div>
    </div>
  );
}
