'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { getPlayerCurrentLocation, getSessionActionAffordances } from '@/lib/api';
import type { PlayerLocationNPC, SessionActionAffordances, StructuredPlayerAction } from '@/types/api';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';

interface MvpActionsPanelProps {
  sessionId: string;
  isDisabled: boolean;
  refreshToken: number;
  onSubmit: (action: string, structuredAction: StructuredPlayerAction) => void;
}

function readableError(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === 'object' && error !== null && 'detail' in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === 'string' && detail) return detail;
  }
  return fallback;
}

function retainAllowedSelection<T>(
  currentId: string,
  options: readonly T[],
  getId: (option: T) => string,
  preserveCurrent: boolean,
): string {
  if (preserveCurrent && options.some((option) => getId(option) === currentId)) return currentId;
  const first = options[0];
  return first ? getId(first) : '';
}

export function MvpActionsPanel({ sessionId, isDisabled, refreshToken, onSubmit }: MvpActionsPanelProps) {
  const t = useTranslations('Game');
  const [affordances, setAffordances] = useState<SessionActionAffordances | null>(null);
  const [npcs, setNpcs] = useState<PlayerLocationNPC[]>([]);
  const [loadedRequestKey, setLoadedRequestKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [interactionId, setInteractionId] = useState('');
  const [destinationId, setDestinationId] = useState('');
  const [takeItemId, setTakeItemId] = useState('');
  const [useItemId, setUseItemId] = useState('');
  const [npcId, setNpcId] = useState('');
  const [loreId, setLoreId] = useState('');
  const [waitMinutes, setWaitMinutes] = useState(1);
  const selectionSessionIdRef = useRef(sessionId);

  const requestKey = JSON.stringify([sessionId, refreshToken]);
  const isLoading = loadedRequestKey !== requestKey;

  useEffect(() => {
    let cancelled = false;
    const loadAffordances = async () => {
      try {
        const [affordanceResult, locationResult] = await Promise.allSettled([
          Promise.resolve().then(() => getSessionActionAffordances(sessionId)),
          Promise.resolve().then(() => getPlayerCurrentLocation(sessionId)),
        ]);
        if (cancelled) return;

        const failures: string[] = [];
        const preserveSelections = selectionSessionIdRef.current === sessionId;
        if (affordanceResult.status === 'fulfilled') {
          const nextAffordances = affordanceResult.value;
          const takeableItems = nextAffordances.visible_items.filter((item) => item.player_can_take);
          const usableItems = nextAffordances.visible_items.filter((item) => item.player_can_use);
          setAffordances(nextAffordances);
          setInteractionId((current) => retainAllowedSelection(
            current,
            nextAffordances.interactions,
            (interaction) => interaction.id,
            preserveSelections,
          ));
          setDestinationId((current) => retainAllowedSelection(
            current,
            nextAffordances.move_destinations,
            (destination) => destination.location_id,
            preserveSelections,
          ));
          setTakeItemId((current) => retainAllowedSelection(
            current,
            takeableItems,
            (item) => item.id,
            preserveSelections,
          ));
          setUseItemId((current) => retainAllowedSelection(
            current,
            usableItems,
            (item) => item.id,
            preserveSelections,
          ));
          setLoreId((current) => retainAllowedSelection(
            current,
            nextAffordances.known_lore,
            (lore) => lore.id,
            preserveSelections,
          ));
          if (!preserveSelections) setWaitMinutes(1);
          selectionSessionIdRef.current = sessionId;
        } else {
          setAffordances(null);
          failures.push(readableError(affordanceResult.reason, t('actionsLoadError')));
        }
        if (locationResult.status === 'fulfilled') {
          const presentNPCs = locationResult.value.npcs_present ?? [];
          setNpcs(presentNPCs);
          setNpcId((current) => retainAllowedSelection(
            current,
            presentNPCs,
            (npc) => npc.npc_id,
            preserveSelections,
          ));
        } else {
          setNpcs([]);
          setNpcId('');
          failures.push(readableError(locationResult.reason, t('actionsLoadError')));
        }
        setError(failures.length > 0 ? failures.join(' · ') : null);
      } catch (loadError) {
        if (cancelled) return;
        setAffordances(null);
        setNpcs([]);
        setError(readableError(loadError, t('actionsLoadError')));
      } finally {
        if (!cancelled) setLoadedRequestKey(requestKey);
      }
    };

    void loadAffordances();
    return () => {
      cancelled = true;
    };
  }, [requestKey, sessionId, t]);

  const takeItems = useMemo(
    () => affordances?.visible_items.filter((item) => item.player_can_take) ?? [],
    [affordances],
  );
  const usableItems = useMemo(
    () => affordances?.visible_items.filter((item) => item.player_can_use) ?? [],
    [affordances],
  );
  const selectedInteraction = affordances?.interactions.find((item) => item.id === interactionId)
    ?? affordances?.interactions[0];
  const selectedDestination = affordances?.move_destinations.find((item) => item.location_id === destinationId)
    ?? affordances?.move_destinations[0];
  const selectedTakeItem = takeItems.find((item) => item.id === takeItemId) ?? takeItems[0];
  const selectedUseItem = usableItems.find((item) => item.id === useItemId) ?? usableItems[0];
  const selectedNpc = npcs.find((npc) => npc.npc_id === npcId) ?? npcs[0];
  const selectedLore = affordances?.known_lore.find((lore) => lore.id === loreId)
    ?? affordances?.known_lore[0];
  const disabled = isDisabled || isLoading || !affordances?.enabled || Boolean(affordances?.outcome);

  return (
    <Card data-testid="mvp-actions-panel" className="space-y-3">
      <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">
        {t('structuredActionsTitle')}
      </h2>
      {isLoading ? <p role="status">{t('structuredActionsLoading')}</p> : null}
      {error ? <p role="alert" data-testid="structured-actions-error" className="text-sm text-red-600">{error}</p> : null}
      {!isLoading && affordances && !affordances.enabled ? (
        <p role="status" data-testid="structured-actions-unavailable">{t('structuredActionsUnavailable')}</p>
      ) : null}
      {!isLoading && affordances?.enabled ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {selectedInteraction ? (
            <div className="flex flex-col gap-2">
              <label htmlFor="mvp-action-interaction" className="text-sm font-medium">{t('inspectInteraction')}</label>
              <select
                id="mvp-action-interaction"
                data-testid="inspect-interaction-select"
                value={selectedInteraction.id}
                onChange={(event) => setInteractionId(event.target.value)}
                disabled={disabled}
                className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-600 dark:bg-slate-800"
              >
                {affordances.interactions.map((interaction) => (
                  <option key={interaction.id} value={interaction.id}>{interaction.name}</option>
                ))}
              </select>
              <Button
                type="button"
                variant="outline"
                disabled={disabled}
                data-testid="inspect-interaction-submit"
                onClick={() => onSubmit(t('structuredInspectAction', { name: selectedInteraction.name }), {
                  action_type: 'inspect',
                  params: { interaction_id: selectedInteraction.id },
                })}
              >
                {t('inspectSelected')}
              </Button>
            </div>
          ) : null}

          {selectedDestination ? (
            <div className="flex flex-col gap-2">
              <label htmlFor="mvp-action-destination" className="text-sm font-medium">{t('moveDestination')}</label>
              <select
                id="mvp-action-destination"
                data-testid="move-destination-select"
                value={selectedDestination.location_id}
                onChange={(event) => setDestinationId(event.target.value)}
                disabled={disabled}
                className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-600 dark:bg-slate-800"
              >
                {affordances.move_destinations.map((destination) => (
                  <option key={destination.location_id} value={destination.location_id}>
                    {destination.name} · {destination.duration_minutes} {t('minutes')}
                  </option>
                ))}
              </select>
              <Button
                type="button"
                variant="outline"
                disabled={disabled}
                data-testid="move-submit"
                onClick={() => onSubmit(t('structuredMoveAction', { name: selectedDestination.name }), {
                  action_type: 'move',
                  params: { target_location_id: selectedDestination.location_id },
                })}
              >
                {t('moveSelected')}
              </Button>
            </div>
          ) : null}

          {selectedNpc && selectedLore ? (
            <div className="flex flex-col gap-2">
              <label htmlFor="mvp-action-npc" className="text-sm font-medium">{t('talkWithEvidence')}</label>
              <select
                id="mvp-action-npc"
                data-testid="talk-npc-select"
                value={selectedNpc.npc_id}
                onChange={(event) => setNpcId(event.target.value)}
                disabled={disabled}
                className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-600 dark:bg-slate-800"
              >
                {npcs.map((npc) => <option key={npc.npc_id} value={npc.npc_id}>{npc.name}</option>)}
              </select>
              <select
                aria-label={t('selectKnownLore')}
                data-testid="talk-lore-select"
                value={selectedLore.id}
                onChange={(event) => setLoreId(event.target.value)}
                disabled={disabled}
                className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-600 dark:bg-slate-800"
              >
                {affordances.known_lore.map((lore) => <option key={lore.id} value={lore.id}>{lore.name}</option>)}
              </select>
              <Button
                type="button"
                variant="outline"
                disabled={disabled || !selectedNpc.session_npc_id}
                data-testid="talk-with-evidence-submit"
                onClick={() => selectedNpc.session_npc_id && onSubmit(t('structuredTalkAction', { npc: selectedNpc.name, lore: selectedLore.name }), {
                  action_type: 'talk',
                  params: { target_npc_id: selectedNpc.session_npc_id, evidence_lore_id: selectedLore.id },
                })}
              >
                {t('presentKnownLore')}
              </Button>
            </div>
          ) : null}

          {selectedTakeItem ? (
            <div className="flex flex-col gap-2">
              <label htmlFor="mvp-action-take-item" className="text-sm font-medium">{t('takeItemAction')}</label>
              <select
                id="mvp-action-take-item"
                data-testid="take-item-select"
                value={selectedTakeItem.id}
                onChange={(event) => setTakeItemId(event.target.value)}
                disabled={disabled}
                className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-600 dark:bg-slate-800"
              >
                {takeItems.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
              <Button
                type="button"
                variant="outline"
                disabled={disabled}
                data-testid="take-item-submit"
                onClick={() => onSubmit(t('structuredTakeAction', { name: selectedTakeItem.name }), {
                  action_type: 'take',
                  params: { target_item_id: selectedTakeItem.id },
                })}
              >
                {t('takeSelected')}
              </Button>
            </div>
          ) : null}

          {selectedUseItem ? (
            <div className="flex flex-col gap-2">
              <label htmlFor="mvp-action-use-item" className="text-sm font-medium">{t('useItemAction')}</label>
              <select
                id="mvp-action-use-item"
                data-testid="use-item-select"
                value={selectedUseItem.id}
                onChange={(event) => setUseItemId(event.target.value)}
                disabled={disabled}
                className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-600 dark:bg-slate-800"
              >
                {usableItems.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
              <Button
                type="button"
                variant="outline"
                disabled={disabled}
                data-testid="use-item-submit"
                onClick={() => onSubmit(t('structuredUseAction', { name: selectedUseItem.name }), {
                  action_type: 'use',
                  params: { target_item_id: selectedUseItem.id },
                })}
              >
                {t('useSelected')}
              </Button>
            </div>
          ) : null}

          <div className="flex flex-col gap-2">
            <label htmlFor="mvp-action-wait" className="text-sm font-medium">{t('waitAction')}</label>
            <input
              id="mvp-action-wait"
              data-testid="wait-duration-input"
              type="number"
              min={1}
              max={60}
              step={1}
              value={waitMinutes}
              onChange={(event) => setWaitMinutes(Number(event.target.value))}
              disabled={disabled}
              className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 py-2 dark:border-slate-600 dark:bg-slate-800"
            />
            <Button
              type="button"
              variant="outline"
              disabled={disabled || !Number.isInteger(waitMinutes) || waitMinutes < 1 || waitMinutes > 60}
              data-testid="wait-submit"
              onClick={() => onSubmit(t('structuredWaitAction', { minutes: waitMinutes }), {
                action_type: 'wait',
                params: { duration_minutes: waitMinutes },
              })}
            >
              {t('waitSelected')}
            </Button>
          </div>
        </div>
      ) : null}
    </Card>
  );
}
