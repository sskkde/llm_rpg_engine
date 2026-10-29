'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  createTurnStream,
  getCurrentUser,
  getLatestTurnStatus,
  getTurnStatus,
} from '@/lib/api';
import type { LatestTurnStatusResponse, TurnStatusResponse } from '@/lib/api';
import type { StructuredPlayerAction, TurnResponse, TurnStageState } from '@/types/api';
import { withTurnSessionLock, type TurnSessionLockResult } from '@/lib/turnSubmissionLock';

const PENDING_STORAGE_PREFIX = 'mvp_pending_turn_v1';
const ACK_STORAGE_PREFIX = 'mvp_last_ack_turn_v1';

type RecoveryState = 'idle' | 'pending' | 'unconfirmed' | 'incomplete' | 'aborted' | 'error';

interface StoredPendingTurn {
  version: 1;
  userId: string;
  sessionId: string;
  idempotencyKey: string;
  request: { action: string | null; structured_action?: StructuredPlayerAction };
  createdAt: string;
}

interface StoredAcknowledgedTurn {
  version: 1;
  userId: string;
  sessionId: string;
  idempotencyKey: string;
  transactionId: string;
  acknowledgedAt: string;
}

interface TurnState {
  isStreaming: boolean;
  isPending: boolean;
  isComplete: boolean;
  narration: string;
  error: string | null;
  usedFallback: boolean;
  streamingDuration: number;
  currentStage: TurnStageState | null;
  stageHistory: TurnStageState[];
  streamFallbackNotice: string | null;
  recoveryState: RecoveryState;
  lastResult: TurnResponse | null;
}

interface RecoveryOptions {
  maxPolls?: number;
  pollIntervalMs?: number;
}

function pendingStorageKey(userId: string, sessionId: string): string {
  return `${PENDING_STORAGE_PREFIX}:${encodeURIComponent(userId)}:${encodeURIComponent(sessionId)}`;
}

function acknowledgedStorageKey(userId: string, sessionId: string): string {
  return `${ACK_STORAGE_PREFIX}:${encodeURIComponent(userId)}:${encodeURIComponent(sessionId)}`;
}

function requireBrowserStorage(): Storage {
  if (typeof window === 'undefined' || !window.localStorage) {
    throw new Error('Persistent browser storage is unavailable. The turn was not submitted.');
  }
  return window.localStorage;
}

function parseStoredPending(raw: string, userId: string, sessionId: string): StoredPendingTurn {
  const parsed = JSON.parse(raw) as Partial<StoredPendingTurn>;
  if (
    parsed.version !== 1 || parsed.userId !== userId || parsed.sessionId !== sessionId ||
    typeof parsed.idempotencyKey !== 'string' || !parsed.idempotencyKey ||
    !parsed.request || typeof parsed.request !== 'object' ||
    !(parsed.request.action === null || typeof parsed.request.action === 'string') ||
    (parsed.request.structured_action !== undefined && !isStructuredPlayerAction(parsed.request.structured_action))
  ) {
    throw new Error('The saved turn request is invalid; no new action can be submitted safely.');
  }
  return parsed as StoredPendingTurn;
}

function parseStoredAcknowledgement(
  raw: string,
  userId: string,
  sessionId: string,
): StoredAcknowledgedTurn {
  const parsed = JSON.parse(raw) as Partial<StoredAcknowledgedTurn>;
  if (
    parsed.version !== 1 || parsed.userId !== userId || parsed.sessionId !== sessionId ||
    typeof parsed.idempotencyKey !== 'string' || !parsed.idempotencyKey ||
    typeof parsed.transactionId !== 'string' || !parsed.transactionId
  ) {
    throw new Error('The saved receipt acknowledgement is invalid; no new action can be submitted safely.');
  }
  return parsed as StoredAcknowledgedTurn;
}

function readPendingTurn(userId: string, sessionId: string): StoredPendingTurn | null {
  const raw = requireBrowserStorage().getItem(pendingStorageKey(userId, sessionId));
  return raw ? parseStoredPending(raw, userId, sessionId) : null;
}

function writePendingTurn(record: StoredPendingTurn): void {
  requireBrowserStorage().setItem(pendingStorageKey(record.userId, record.sessionId), JSON.stringify(record));
}

type StorageRemovalResult = 'removed' | 'missing' | 'mismatch';

function removePendingTurn(
  userId: string,
  sessionId: string,
  expectedIdempotencyKey: string,
): StorageRemovalResult {
  const storage = requireBrowserStorage();
  const key = pendingStorageKey(userId, sessionId);
  const raw = storage.getItem(key);
  if (!raw) return 'missing';
  const current = parseStoredPending(raw, userId, sessionId);
  if (current.idempotencyKey !== expectedIdempotencyKey) return 'mismatch';
  storage.removeItem(key);
  return 'removed';
}

function readAcknowledgedTurn(userId: string, sessionId: string): StoredAcknowledgedTurn | null {
  const raw = requireBrowserStorage().getItem(acknowledgedStorageKey(userId, sessionId));
  return raw ? parseStoredAcknowledgement(raw, userId, sessionId) : null;
}

function writeAcknowledgedTurn(record: StoredAcknowledgedTurn): void {
  requireBrowserStorage().setItem(acknowledgedStorageKey(record.userId, record.sessionId), JSON.stringify(record));
}

function removeAcknowledgedTurn(
  userId: string,
  sessionId: string,
  expectedIdempotencyKey: string,
): StorageRemovalResult {
  const storage = requireBrowserStorage();
  const key = acknowledgedStorageKey(userId, sessionId);
  const raw = storage.getItem(key);
  if (!raw) return 'missing';
  const current = parseStoredAcknowledgement(raw, userId, sessionId);
  if (current.idempotencyKey !== expectedIdempotencyKey) return 'mismatch';
  storage.removeItem(key);
  return 'removed';
}

function initialTurnState(): TurnState {
  return {
    isStreaming: false,
    isPending: false,
    isComplete: false,
    narration: '',
    error: null,
    usedFallback: false,
    streamingDuration: 0,
    currentStage: null,
    stageHistory: [],
    streamFallbackNotice: null,
    recoveryState: 'idle',
    lastResult: null,
  };
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isStructuredPlayerAction(value: unknown): value is StructuredPlayerAction {
  if (!isObject(value)) return false;
  if (!['move', 'talk', 'inspect', 'idle', 'wait', 'take', 'use'].includes(String(value.action_type))) {
    return false;
  }
  if (value.params === undefined) return true;
  if (!isObject(value.params)) return false;
  return Object.values(value.params).every((item) => typeof item === 'string' || typeof item === 'number');
}

function toCompleteTurnResponse(
  result: Partial<TurnResponse> | null | undefined,
  idempotencyKey: string,
  status?: Pick<TurnStatusResponse, 'transaction_id' | 'turn_no'>,
): TurnResponse | null {
  if (!result) return null;
  const turnIndex = typeof result.turn_index === 'number' ? result.turn_index : status?.turn_no;
  const transactionId = typeof result.transaction_id === 'string' && result.transaction_id
    ? result.transaction_id
    : status?.transaction_id;
  if (
    typeof turnIndex !== 'number' ||
    typeof result.narration !== 'string' ||
    !Array.isArray(result.recommended_actions) ||
    !isObject(result.world_time) ||
    !isObject(result.player_state) ||
    typeof result.events_committed !== 'number' ||
    typeof result.actions_committed !== 'number' ||
    typeof result.validation_passed !== 'boolean' ||
    typeof transactionId !== 'string' || !transactionId
  ) {
    return null;
  }

  return {
    turn_index: turnIndex,
    narration: result.narration,
    recommended_actions: result.recommended_actions.filter((item): item is string => typeof item === 'string'),
    world_time: result.world_time as TurnResponse['world_time'],
    player_state: result.player_state as TurnResponse['player_state'],
    events_committed: result.events_committed,
    actions_committed: result.actions_committed,
    validation_passed: result.validation_passed,
    transaction_id: transactionId,
    idempotency_key: idempotencyKey,
    time_advance_result: isObject(result.time_advance_result) ? result.time_advance_result : null,
    action_resolution: isObject(result.action_resolution) ? result.action_resolution : null,
    content_outcome: isObject(result.content_outcome) ? result.content_outcome : null,
  };
}

function getErrorDetails(error: unknown): { message: string; code: string | null; idempotencyKey: string | null } {
  const source = isObject(error) ? error : {};
  let detail: unknown = source.detail;
  if (typeof detail === 'string' && detail.trim().startsWith('{')) {
    try {
      detail = JSON.parse(detail);
    } catch {
      // Keep the original server detail as user-visible text.
    }
  }
  if (isObject(detail)) {
    return {
      message: typeof detail.message === 'string' ? detail.message : 'The turn could not be confirmed.',
      code: typeof detail.code === 'string' ? detail.code : null,
      idempotencyKey: typeof detail.idempotency_key === 'string' ? detail.idempotency_key : null,
    };
  }
  if (typeof detail === 'string' && detail) {
    return { message: detail, code: null, idempotencyKey: null };
  }
  if (error instanceof Error && error.message) {
    return { message: error.message, code: null, idempotencyKey: null };
  }
  return { message: 'The turn could not be confirmed.', code: null, idempotencyKey: null };
}

function isPendingConflict(code: string | null): boolean {
  return code === 'turn_pending' || code === 'turn_in_progress';
}

function isTerminalReceipt(result: TurnResponse | null): result is TurnResponse {
  const status = result?.content_outcome?.status;
  return status === 'succeeded' || status === 'failed';
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function generateIdempotencyKey(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
}

export function useTurnStream(sessionId: string | null) {
  const [state, setState] = useState<TurnState>(initialTurnState);
  const stateRef = useRef(state);
  const streamRef = useRef<{ abort(): void } | null>(null);
  const pendingKeyRef = useRef<string | null>(null);
  const recoveryPromiseRef = useRef<Promise<TurnResponse | null> | null>(null);
  const streamStartRef = useRef<number | null>(null);
  const durationTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const updateState = useCallback((update: TurnState | ((previous: TurnState) => TurnState)) => {
    const next = typeof update === 'function' ? update(stateRef.current) : update;
    stateRef.current = next;
    setState(next);
  }, []);

  const clearDurationTimer = useCallback(() => {
    if (durationTimerRef.current) {
      clearInterval(durationTimerRef.current);
      durationTimerRef.current = null;
    }
  }, []);

  const startDurationTimer = useCallback(() => {
    clearDurationTimer();
    streamStartRef.current = Date.now();
    durationTimerRef.current = setInterval(() => {
      if (streamStartRef.current) {
        const elapsed = Math.round((Date.now() - streamStartRef.current) / 1000);
        updateState((previous) => ({ ...previous, streamingDuration: elapsed }));
      }
    }, 1000);
  }, [clearDurationTimer, updateState]);

  const cleanup = useCallback(() => {
    if (streamRef.current) {
      streamRef.current.abort();
      streamRef.current = null;
    }
    clearDurationTimer();
    streamStartRef.current = null;
  }, [clearDurationTimer]);

  useEffect(() => () => {
    if (streamRef.current) streamRef.current.abort();
    clearDurationTimer();
  }, [clearDurationTimer]);

  const setLockedState = useCallback((
    record: StoredPendingTurn | null,
    recoveryState: RecoveryState,
    error: string | null = null,
  ) => {
    if (record) pendingKeyRef.current = record.idempotencyKey;
    updateState((previous) => ({
      ...previous,
      isStreaming: false,
      isPending: true,
      isComplete: false,
      recoveryState,
      error,
      streamingDuration: 0,
      currentStage: null,
    }));
  }, [updateState]);

  const finalizeReceipt = useCallback((
    userId: string,
    record: StoredPendingTurn,
    result: TurnResponse,
  ): TurnResponse | null => {
    try {
      const currentPending = readPendingTurn(userId, record.sessionId);
      if (currentPending && currentPending.idempotencyKey !== record.idempotencyKey) {
        pendingKeyRef.current = currentPending.idempotencyKey;
        cleanup();
        setLockedState(currentPending, 'unconfirmed', 'A newer turn request is awaiting confirmation.');
        return null;
      }

      writeAcknowledgedTurn({
        version: 1,
        userId,
        sessionId: record.sessionId,
        idempotencyKey: record.idempotencyKey,
        transactionId: result.transaction_id,
        acknowledgedAt: new Date().toISOString(),
      });
      const removal = removePendingTurn(userId, record.sessionId, record.idempotencyKey);
      if (removal === 'mismatch') {
        const newerPending = readPendingTurn(userId, record.sessionId);
        if (newerPending) {
          removeAcknowledgedTurn(userId, record.sessionId, record.idempotencyKey);
          pendingKeyRef.current = newerPending.idempotencyKey;
          cleanup();
          setLockedState(newerPending, 'unconfirmed', 'A newer turn request is awaiting confirmation.');
          return null;
        }
      }
      pendingKeyRef.current = null;
      cleanup();
      updateState({
        ...initialTurnState(),
        isComplete: true,
        narration: result.narration,
        lastResult: result,
      });
      return result;
    } catch (error) {
      const details = getErrorDetails(error);
      pendingKeyRef.current = record.idempotencyKey;
      updateState((previous) => ({
        ...previous,
        isStreaming: false,
        isPending: true,
        isComplete: false,
        recoveryState: 'error',
        error: details.message,
        lastResult: result,
      }));
      return null;
    }
  }, [cleanup, setLockedState, updateState]);

  const pollKey = useCallback(async (
    userId: string,
    record: StoredPendingTurn,
    options: RecoveryOptions = {},
  ): Promise<TurnResponse | null> => {
    const maxPolls = Math.max(1, options.maxPolls ?? 1);
    const pollIntervalMs = Math.max(0, options.pollIntervalMs ?? 1500);

    for (let attempt = 0; attempt < maxPolls; attempt += 1) {
      let status: TurnStatusResponse;
      try {
        status = await getTurnStatus(record.sessionId, record.idempotencyKey);
      } catch (error) {
        const details = getErrorDetails(error);
        setLockedState(record, 'error', details.message);
        if (attempt + 1 < maxPolls && pollIntervalMs > 0) await sleep(pollIntervalMs);
        continue;
      }

      if (status.idempotency_key !== record.idempotencyKey) {
        setLockedState(record, 'unconfirmed');
        return null;
      }

      if (status.status === 'committed') {
        const result = toCompleteTurnResponse(status.result, record.idempotencyKey, status);
        if (result) return finalizeReceipt(userId, record, result);
        setLockedState(record, 'incomplete');
        if (attempt + 1 < maxPolls && pollIntervalMs > 0) await sleep(pollIntervalMs);
        continue;
      }

      if (status.status === 'aborted') {
        let removal: StorageRemovalResult;
        try {
          removal = removePendingTurn(userId, record.sessionId, record.idempotencyKey);
        } catch (error) {
          const details = getErrorDetails(error);
          setLockedState(record, 'error', details.message);
          return null;
        }
        if (removal === 'mismatch') {
          let newerPending: StoredPendingTurn | null = null;
          try {
            newerPending = readPendingTurn(userId, record.sessionId);
          } catch (error) {
            const details = getErrorDetails(error);
            setLockedState(record, 'error', details.message);
            return null;
          }
          setLockedState(newerPending ?? record, 'unconfirmed', 'A newer turn request is awaiting confirmation.');
          return null;
        }
        pendingKeyRef.current = null;
        cleanup();
        updateState((previous) => ({
          ...previous,
          isStreaming: false,
          isPending: false,
          isComplete: false,
          recoveryState: 'aborted',
          error: null,
          streamingDuration: 0,
          currentStage: null,
        }));
        return null;
      }

      if (status.status === 'pending') {
        setLockedState(record, 'pending');
      } else {
        // Unknown/expired are not proof that no turn facts exist. Keep the
        // canonical request and key; only an explicit aborted status releases it.
        setLockedState(record, 'unconfirmed');
      }
      if (attempt + 1 < maxPolls && pollIntervalMs > 0) await sleep(pollIntervalMs);
    }

    return null;
  }, [cleanup, finalizeReceipt, setLockedState, updateState]);

  const recoverPendingTurnUnlocked = useCallback(async (
    options: RecoveryOptions = {},
  ): Promise<TurnResponse | null> => {
    if (!sessionId) return null;
    if (recoveryPromiseRef.current) return recoveryPromiseRef.current;

    const task = (async (): Promise<TurnResponse | null> => {
      let userId: string;
      try {
        const user = await getCurrentUser();
        userId = user.id;
        if (!userId) throw new Error('The authenticated user id is unavailable.');
      } catch (error) {
        const details = getErrorDetails(error);
        setLockedState(null, 'error', details.message);
        return null;
      }

      let pending: StoredPendingTurn | null;
      let acknowledgement: StoredAcknowledgedTurn | null;
      try {
        pending = readPendingTurn(userId, sessionId);
        acknowledgement = readAcknowledgedTurn(userId, sessionId);
      } catch (error) {
        const details = getErrorDetails(error);
        setLockedState(null, 'error', details.message);
        return null;
      }

      if (pending) {
        return pollKey(userId, pending, options);
      }

      let latest: LatestTurnStatusResponse;
      try {
        latest = await getLatestTurnStatus(sessionId, acknowledgement?.idempotencyKey);
      } catch (error) {
        const details = getErrorDetails(error);
        setLockedState(null, 'error', details.message);
        return null;
      }

      let acknowledgedResult: TurnResponse | null = null;
      if (acknowledgement) {
        pendingKeyRef.current = acknowledgement.idempotencyKey;
        let acknowledgedStatus: TurnStatusResponse;
        try {
          acknowledgedStatus = await getTurnStatus(sessionId, acknowledgement.idempotencyKey);
        } catch (error) {
          const details = getErrorDetails(error);
          setLockedState(null, 'error', details.message);
          return null;
        }

        if (
          acknowledgedStatus.idempotency_key !== acknowledgement.idempotencyKey ||
          (acknowledgedStatus.transaction_id && acknowledgedStatus.transaction_id !== acknowledgement.transactionId)
        ) {
          setLockedState(null, 'unconfirmed');
          return null;
        }

        if (acknowledgedStatus.status === 'committed') {
          acknowledgedResult = toCompleteTurnResponse(
            acknowledgedStatus.result,
            acknowledgement.idempotencyKey,
            acknowledgedStatus,
          );
          if (!acknowledgedResult || acknowledgedResult.transaction_id !== acknowledgement.transactionId) {
            setLockedState(null, 'incomplete');
            return null;
          }
          pendingKeyRef.current = null;
          updateState({
            ...initialTurnState(),
            isComplete: true,
            narration: acknowledgedResult.narration,
            lastResult: acknowledgedResult,
          });
        } else if (acknowledgedStatus.status === 'aborted') {
          let removal: StorageRemovalResult;
          try {
            removal = removeAcknowledgedTurn(userId, sessionId, acknowledgement.idempotencyKey);
          } catch (error) {
            const details = getErrorDetails(error);
            setLockedState(null, 'error', details.message);
            return null;
          }
          if (removal === 'mismatch') {
            try {
              const newerAcknowledgement = readAcknowledgedTurn(userId, sessionId);
              pendingKeyRef.current = newerAcknowledgement?.idempotencyKey ?? null;
              setLockedState(null, 'unconfirmed', 'A newer turn receipt is awaiting confirmation.');
            } catch (error) {
              const details = getErrorDetails(error);
              setLockedState(null, 'error', details.message);
            }
            return null;
          }
          pendingKeyRef.current = null;
          updateState((previous) => ({
            ...previous,
            isPending: false,
            isComplete: false,
            recoveryState: 'aborted',
          }));
        } else if (acknowledgedStatus.status === 'pending') {
          const record: StoredPendingTurn = {
            version: 1,
            userId,
            sessionId,
            idempotencyKey: acknowledgement.idempotencyKey,
            request: { action: null },
            createdAt: acknowledgement.acknowledgedAt,
          };
          try {
            writePendingTurn(record);
          } catch (error) {
            const details = getErrorDetails(error);
            setLockedState(record, 'error', details.message);
            return null;
          }
          return pollKey(userId, record, options);
        } else {
          setLockedState(null, 'unconfirmed');
          return null;
        }
      }

      if (latest.status === 'none') {
        pendingKeyRef.current = null;
        updateState({
          ...initialTurnState(),
          isComplete: Boolean(acknowledgedResult),
          narration: acknowledgedResult?.narration ?? '',
          lastResult: acknowledgedResult,
        });
        return acknowledgedResult;
      }

      if (!latest.idempotency_key) {
        setLockedState(null, 'unconfirmed');
        return null;
      }

      const record: StoredPendingTurn = {
        version: 1,
        userId,
        sessionId,
        idempotencyKey: latest.idempotency_key,
        request: { action: null },
        createdAt: new Date().toISOString(),
      };
      try {
        writePendingTurn(record);
      } catch (error) {
        const details = getErrorDetails(error);
        setLockedState(record, 'error', details.message);
        return null;
      }
      return pollKey(userId, record, options);
    })();

    recoveryPromiseRef.current = task;
    try {
      return await task;
    } finally {
      if (recoveryPromiseRef.current === task) recoveryPromiseRef.current = null;
    }
  }, [pollKey, sessionId, setLockedState, updateState]);

  const recoverPendingTurn = useCallback(async (
    options: RecoveryOptions = {},
  ): Promise<TurnResponse | null> => {
    if (!sessionId) return null;
    if (recoveryPromiseRef.current) return recoveryPromiseRef.current;

    let lockAttempt: TurnSessionLockResult<TurnResponse | null>;
    try {
      lockAttempt = await withTurnSessionLock(sessionId, async () => {
        try {
          requireBrowserStorage();
        } catch (error) {
          const details = getErrorDetails(error);
          setLockedState(null, 'error', details.message);
          return null;
        }
        return recoverPendingTurnUnlocked(options);
      });
    } catch (error) {
      const details = getErrorDetails(error);
      setLockedState(null, 'error', details.message);
      return null;
    }

    if (!lockAttempt.acquired) {
      const message = lockAttempt.reason === 'busy'
        ? 'Another tab is processing this session. The receipt remains unchanged; check again shortly.'
        : 'Cross-tab turn locking is unavailable; recovery did not change the saved request.';
      setLockedState(null, 'unconfirmed', message);
      return null;
    }
    return lockAttempt.value;
  }, [recoverPendingTurnUnlocked, sessionId, setLockedState]);

    const submitTurn = useCallback(async (
        action: string,
        structuredAction?: StructuredPlayerAction,
    ): Promise<TurnResponse | null> => {
        if (!sessionId || !action.trim()) return null;
        if (structuredAction && !isStructuredPlayerAction(structuredAction)) return null;
        const knownResult = stateRef.current.lastResult;
        if (isTerminalReceipt(knownResult)) return knownResult;

        let lockAttempt: TurnSessionLockResult<TurnResponse | null>;
        try {
            lockAttempt = await withTurnSessionLock(sessionId, async () => {
                const terminalStateResult = stateRef.current.lastResult;
                if (isTerminalReceipt(terminalStateResult)) return terminalStateResult;

                try {
                    requireBrowserStorage();
                } catch (error) {
                    const details = getErrorDetails(error);
                    setLockedState(null, 'error', details.message);
                    return null;
                }

                // Acquire the cross-tab lock before any user or receipt-status request.
                const recovered = await recoverPendingTurnUnlocked({ maxPolls: 1, pollIntervalMs: 0 });
                if (isTerminalReceipt(recovered)) return recovered;
                if (pendingKeyRef.current || stateRef.current.isPending) return recovered;

                let userId: string;
                try {
                    const user = await getCurrentUser();
                    userId = user.id;
                    if (!userId) throw new Error('The authenticated user id is unavailable.');
                    const existing = readPendingTurn(userId, sessionId);
                    if (existing) {
                        setLockedState(existing, 'pending');
                        await recoverPendingTurnUnlocked({ maxPolls: 1, pollIntervalMs: 0 });
                        return null;
                    }
                } catch (error) {
                    const details = getErrorDetails(error);
                    setLockedState(null, 'error', details.message);
                    return null;
                }

                const idempotencyKey = generateIdempotencyKey();
                const record: StoredPendingTurn = {
                    version: 1,
                    userId,
                    sessionId,
                    idempotencyKey,
                    request: structuredAction
                        ? { action, structured_action: structuredAction }
                        : { action },
                    createdAt: new Date().toISOString(),
                };
                try {
                    writePendingTurn(record);
                } catch (error) {
                    const details = getErrorDetails(error);
                    setLockedState(null, 'error', details.message);
                    return null;
                }

                pendingKeyRef.current = idempotencyKey;
                updateState({
                    ...initialTurnState(),
                    isStreaming: true,
                    isPending: true,
                    recoveryState: 'pending',
                });

                const errorResponse = async (error: unknown): Promise<TurnResponse | null> => {
                    const details = getErrorDetails(error);
                    const isReceiptPending = isPendingConflict(details.code);
                    const matchesCurrentKey = !details.idempotencyKey || details.idempotencyKey === record.idempotencyKey;
                    const status = isReceiptPending ? (matchesCurrentKey ? 'pending' : 'unconfirmed') : 'error';
                    setLockedState(record, status, details.message);
                    // Never fall back to another POST. A 409 turn_pending/turn_in_progress
                    // and any transport failure only trigger owner-only read reconciliation.
                    return pollKey(userId, record, { maxPolls: 2, pollIntervalMs: 1000 });
                };

                try {
                    const handle = createTurnStream(sessionId, action, false, idempotencyKey, structuredAction);
                    streamRef.current = handle;
                    startDurationTimer();
                    let accumulatedNarration = '';

                    for await (const event of handle.events) {
                        if (pendingKeyRef.current !== idempotencyKey) return null;
                        switch (event.event) {
                            case 'narration_delta':
                                accumulatedNarration += event.delta;
                                updateState((previous) => ({ ...previous, narration: accumulatedNarration }));
                                break;
                            case 'stage_started': {
                                const stageState: TurnStageState = {
                                    code: event.stage,
                                    phase: 'started',
                                    label: event.label,
                                    actorId: event.actor_id,
                                    actorName: event.actor_name,
                                    progress: event.progress,
                                };
                                updateState((previous) => ({
                                    ...previous,
                                    currentStage: stageState,
                                    stageHistory: [...previous.stageHistory, stageState],
                                }));
                                break;
                            }
                            case 'stage_completed':
                                updateState((previous) => ({
                                    ...previous,
                                    currentStage: previous.currentStage
                                        ? { ...previous.currentStage, phase: 'completed' }
                                        : null,
                                }));
                                break;
                            case 'turn_completed': {
                                cleanup();
                                const eventReceipt = event.idempotency_key === record.idempotencyKey
                                    ? toCompleteTurnResponse(event, record.idempotencyKey)
                                    : null;
                                const recovered = await pollKey(userId, record, { maxPolls: 2, pollIntervalMs: 1000 });
                                if (recovered) return recovered;
                                if (eventReceipt && stateRef.current.recoveryState !== 'aborted') {
                                    return finalizeReceipt(userId, record, eventReceipt);
                                }
                                if (pendingKeyRef.current === idempotencyKey) {
                                    updateState((previous) => ({
                                        ...previous,
                                        narration: event.narration || accumulatedNarration || previous.narration,
                                    }));
                                }
                                return null;
                            }
                            case 'heartbeat':
                                break;
                            case 'stream_fallback':
                                updateState((previous) => ({
                                    ...previous,
                                    usedFallback: true,
                                    streamFallbackNotice: event.message,
                                }));
                                break;
                            case 'turn_error': {
                                cleanup();
                                const isReceiptPending = event.code === 'turn_pending' || event.error_type === 'turn_pending';
                                const matchesCurrentKey = !event.idempotency_key || event.idempotency_key === record.idempotencyKey;
                                if (isReceiptPending) {
                                    setLockedState(record, matchesCurrentKey ? 'pending' : 'unconfirmed', event.message || null);
                                } else {
                                    updateState((previous) => ({
                                        ...previous,
                                        isStreaming: false,
                                        error: event.message || 'The turn was not confirmed.',
                                    }));
                                }
                                return pollKey(userId, record, { maxPolls: 2, pollIntervalMs: 1000 });
                            }
                            default:
                                break;
                        }
                    }
                    cleanup();
                    return pollKey(userId, record, { maxPolls: 2, pollIntervalMs: 1000 });
                } catch (error) {
                    cleanup();
                    return errorResponse(error);
                }
            });
        } catch (error) {
            const details = getErrorDetails(error);
            setLockedState(null, 'error', details.message);
            return null;
        }

        if (!lockAttempt.acquired) {
            const message = lockAttempt.reason === 'busy'
                ? 'Another tab is already processing this session. The new action was not submitted.'
                : 'Cross-tab turn locking is unavailable. The new action was not submitted.';
            setLockedState(null, 'unconfirmed', message);
            return null;
        }
        return lockAttempt.value;
    }, [cleanup, finalizeReceipt, pollKey, recoverPendingTurnUnlocked, sessionId, setLockedState, startDurationTimer, updateState]);

    const clearError = useCallback(() => {
        updateState((previous) => ({ ...previous, error: null }));
    }, [updateState]);

  return {
    ...state,
    submitTurn,
    clearError,
    recoverPendingTurn,
  };
}
