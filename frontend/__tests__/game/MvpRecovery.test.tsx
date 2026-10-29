import { act, renderHook, waitFor } from '@testing-library/react';
import * as api from '@/lib/api';
import { useTurnStream } from '@/hooks/useTurnStream';
import type { TurnCompletedEvent, TurnErrorEvent, TurnResponse } from '@/types/api';

jest.mock('@/lib/api', () => ({
  createTurnStream: jest.fn(),
  getCurrentUser: jest.fn(),
  getLatestTurnStatus: jest.fn(),
  getTurnStatus: jest.fn(),
}));

const mockCreateTurnStream = api.createTurnStream as jest.MockedFunction<typeof api.createTurnStream>;
const mockGetCurrentUser = api.getCurrentUser as jest.MockedFunction<typeof api.getCurrentUser>;
const mockGetLatestTurnStatus = api.getLatestTurnStatus as jest.MockedFunction<typeof api.getLatestTurnStatus>;
const mockGetTurnStatus = api.getTurnStatus as jest.MockedFunction<typeof api.getTurnStatus>;

const user = {
  id: 'ordinary-player-1',
  username: 'ordinary-player',
  is_admin: false,
  created_at: '2026-01-01T00:00:00Z',
};
const sessionId = 'session-recovery-1';
const pendingKey = `mvp_pending_turn_v1:${user.id}:${sessionId}`;
const ackKey = `mvp_last_ack_turn_v1:${user.id}:${sessionId}`;

type FakeLockCallback = (lock: { name: string } | null) => Promise<unknown>;

function createLockManager() {
  const heldLocks = new Set<string>();
  return {
    request: jest.fn(async (
      name: string,
      options: { mode: 'exclusive'; ifAvailable: true },
      callback: FakeLockCallback,
    ) => {
      if (options.ifAvailable && heldLocks.has(name)) return callback(null);
      heldLocks.add(name);
      try {
        return await callback({ name });
      } finally {
        heldLocks.delete(name);
      }
    }),
  };
}

let lockManager = createLockManager();
const originalLocksDescriptor = Object.getOwnPropertyDescriptor(navigator, 'locks');
const originalStorageDescriptor = Object.getOwnPropertyDescriptor(window, 'localStorage');

function completeResult(key: string): TurnResponse {
  return {
    turn_index: 4,
    narration: '回执中的叙述',
    recommended_actions: ['继续前进'],
    world_time: { day: 2, period: 'dawn' },
    player_state: { location_id: 'mountain-gate' },
    events_committed: 2,
    actions_committed: 1,
    validation_passed: true,
    transaction_id: 'transaction-4',
    idempotency_key: key,
    time_advance_result: { elapsed_minutes: 5 },
    action_resolution: { status: 'accepted', action_type: 'move' },
    content_outcome: { status: 'succeeded', reason: 'goal_complete', tick: 12 },
  };
}

function pendingRecord(key: string, action: string | null = 'prior action') {
  return {
    version: 1,
    userId: user.id,
    sessionId,
    idempotencyKey: key,
    request: { action },
    createdAt: '2026-01-01T00:00:00Z',
  };
}

function acknowledgedRecord(key: string, transactionId: string) {
  return {
    version: 1,
    userId: user.id,
    sessionId,
    idempotencyKey: key,
    transactionId,
    acknowledgedAt: '2026-01-01T00:00:00Z',
  };
}

function completedEvent(key: string): TurnCompletedEvent {
  const result = completeResult(key);
  return {
    event: 'turn_completed',
    session_id: sessionId,
    turn_index: result.turn_index,
    transaction_id: result.transaction_id,
    idempotency_key: key,
    events_committed: result.events_committed,
    actions_committed: result.actions_committed,
    validation_passed: result.validation_passed,
    narration: result.narration,
    recommended_actions: result.recommended_actions,
    player_state: result.player_state,
    world_time: result.world_time,
    timestamp: '2026-01-01T00:00:00Z',
    time_advance_result: result.time_advance_result,
    action_resolution: result.action_resolution,
    content_outcome: result.content_outcome,
  };
}

function committedStatus(key: string, result: Partial<TurnResponse> | null) {
  return {
    session_id: sessionId,
    idempotency_key: key,
    transaction_id: 'transaction-4',
    turn_no: 4,
    status: 'committed' as const,
    result,
  };
}

function throwingStream(error: unknown) {
  const events: AsyncIterable<never> = {
    async *[Symbol.asyncIterator]() {
      throw error;
    },
  };
  return { abort: jest.fn(), events } as ReturnType<typeof api.createTurnStream>;
}

function streamWithCompletedEvent(event: TurnCompletedEvent) {
  const events: AsyncIterable<TurnCompletedEvent> = {
    async *[Symbol.asyncIterator]() {
      yield event;
    },
  };
  return { abort: jest.fn(), events } as ReturnType<typeof api.createTurnStream>;
}

function streamWithPendingError(event: TurnErrorEvent) {
  const events: AsyncIterable<TurnErrorEvent> = {
    async *[Symbol.asyncIterator]() {
      yield event;
    },
  };
  return { abort: jest.fn(), events } as ReturnType<typeof api.createTurnStream>;
}

describe('MVP turn receipt recovery', () => {
  beforeEach(() => {
    localStorage.clear();
    jest.clearAllMocks();
    lockManager = createLockManager();
    Object.defineProperty(navigator, 'locks', { configurable: true, value: lockManager });
    mockGetCurrentUser.mockResolvedValue(user);
    mockGetLatestTurnStatus.mockResolvedValue({ session_id: sessionId, status: 'none' });
    mockGetTurnStatus.mockImplementation(async (requestedSession, key) => ({
      session_id: requestedSession,
      idempotency_key: key,
      status: 'unknown',
      result: null,
    }));
  });

  afterEach(() => {
    if (originalLocksDescriptor) {
      Object.defineProperty(navigator, 'locks', originalLocksDescriptor);
    } else {
      Reflect.deleteProperty(navigator, 'locks');
    }
    if (originalStorageDescriptor) {
      Object.defineProperty(window, 'localStorage', originalStorageDescriptor);
    }
  });

  it('keeps the canonical request and same key through turn_pending and unknown refreshes', async () => {
    let capturedKey = '';
    let statusReads = 0;
    mockCreateTurnStream.mockImplementation((_session, _action, _mock, key) => {
      capturedKey = key ?? '';
      const pendingError = Object.assign(new Error('Request is still processing'), {
        status: 409,
        detail: {
          code: 'turn_pending',
          idempotency_key: key,
          message: 'Request is still processing',
        },
      });
      return throwingStream(pendingError);
    });
    mockGetTurnStatus.mockImplementation(async (requestedSession, key) => {
      statusReads += 1;
      return {
        session_id: requestedSession,
        idempotency_key: key,
        status: statusReads === 1 ? 'pending' : 'unknown',
        result: null,
      };
    });

    const first = renderHook(() => useTurnStream(sessionId));
    const structuredAction = {
      action_type: 'inspect' as const,
      params: { interaction_id: 'gate-stele' },
    };
    await act(async () => {
      await first.result.current.submitTurn('观察山门石碑', structuredAction);
    });

    expect(first.result.current.isPending).toBe(true);
    expect(mockCreateTurnStream).toHaveBeenCalledTimes(1);
    expect(mockCreateTurnStream.mock.calls[0][3]).toBe(capturedKey);
    const saved = localStorage.getItem(pendingKey);
    expect(saved).not.toBeNull();
    expect(JSON.parse(saved!)).toMatchObject({
      userId: user.id,
      sessionId,
      idempotencyKey: capturedKey,
      request: {
        action: '观察山门石碑',
        structured_action: structuredAction,
      },
    });
    expect(saved).not.toContain('access_token');
    expect(saved).not.toContain('password');

    first.unmount();
    const refreshed = renderHook(() => useTurnStream(sessionId));
    await act(async () => {
      await refreshed.result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
    });

    expect(refreshed.result.current.isPending).toBe(true);
    expect(refreshed.result.current.recoveryState).toBe('unconfirmed');
    expect(localStorage.getItem(pendingKey)).toContain(capturedKey);

    await act(async () => {
      await refreshed.result.current.submitTurn('另一个行动');
    });
    expect(refreshed.result.current.isPending).toBe(true);
    expect(mockCreateTurnStream).toHaveBeenCalledTimes(1);
    expect(mockGetTurnStatus.mock.calls.every((call) => call[1] === capturedKey)).toBe(true);
  });

  it('keeps the canonical request locked on an SSE turn_pending receipt error', async () => {
    let key = '';
    let statusReads = 0;
    mockGetTurnStatus.mockImplementation(async (requestedSession, requestedKey) => {
      statusReads += 1;
      return {
        session_id: requestedSession,
        idempotency_key: requestedKey,
        status: statusReads === 1 ? 'pending' : 'unknown',
        result: null,
      };
    });
    mockCreateTurnStream.mockImplementation((_session, _action, _mock, requestedKey) => {
      key = requestedKey ?? '';
      return streamWithPendingError({
        event: 'turn_error',
        session_id: sessionId,
        turn_index: 1,
        code: 'turn_pending',
        error_type: 'turn_pending',
        idempotency_key: key,
        message: 'Receipt pending; check original request.',
        timestamp: '2026-01-01T00:00:00Z',
      });
    });

    const { result } = renderHook(() => useTurnStream(sessionId));
    await act(async () => {
      await result.current.submitTurn('Wait for the original result');
    });
    expect(result.current.isPending).toBe(true);
    expect(result.current.recoveryState).toBe('unconfirmed');
    expect(mockGetTurnStatus.mock.calls.every((call) => call[1] === key)).toBe(true);
    expect(JSON.parse(localStorage.getItem(pendingKey)!).idempotencyKey).toBe(key);

    await act(async () => {
      await result.current.submitTurn('Do not replay this');
    });
    expect(mockCreateTurnStream).toHaveBeenCalledTimes(1);
  });

  it('uses the matching turn_completed receipt fields if the immediate status read is still unknown', async () => {
    let key = '';
    mockGetTurnStatus.mockImplementation(async (requestedSession, requestedKey) => ({
      session_id: requestedSession,
      idempotency_key: requestedKey,
      status: 'unknown',
      result: null,
    }));
    mockCreateTurnStream.mockImplementation((_session, _action, _mock, requestedKey) => {
      key = requestedKey ?? '';
      const result = completeResult(key);
      return streamWithCompletedEvent({
        event: 'turn_completed',
        session_id: sessionId,
        turn_index: result.turn_index,
        transaction_id: result.transaction_id,
        idempotency_key: key,
        events_committed: result.events_committed,
        actions_committed: result.actions_committed,
        validation_passed: result.validation_passed,
        narration: result.narration,
        recommended_actions: result.recommended_actions,
        player_state: result.player_state,
        world_time: result.world_time,
        timestamp: '2026-01-01T00:00:00Z',
        time_advance_result: result.time_advance_result,
        action_resolution: result.action_resolution,
        content_outcome: result.content_outcome,
      });
    });

    const { result: hook } = renderHook(() => useTurnStream(sessionId));
    const submitted: { result: TurnResponse | null } = { result: null };
    await act(async () => {
      submitted.result = await hook.current.submitTurn('Move to the plaza');
    });

    expect(submitted.result).toMatchObject({
      transaction_id: 'transaction-4',
      idempotency_key: key,
      events_committed: 2,
      actions_committed: 1,
      validation_passed: true,
      action_resolution: { status: 'accepted', action_type: 'move' },
      content_outcome: { status: 'succeeded', reason: 'goal_complete', tick: 12 },
    });
    expect(mockGetTurnStatus).toHaveBeenCalledWith(sessionId, key);
    expect(localStorage.getItem(pendingKey)).toBeNull();
    expect(localStorage.getItem(ackKey)).toContain('transaction-4');
    expect(hook.current.isComplete).toBe(true);
  });

  it('recovers and acknowledges only a complete frozen receipt, including terminal fields', async () => {
    const key = 'committed-key-4';
    const result = completeResult(key);
    mockGetLatestTurnStatus.mockImplementation(async (_session, acknowledgedKey) => (
      acknowledgedKey
        ? { session_id: sessionId, status: 'none' }
        : { session_id: sessionId, status: 'committed', idempotency_key: key, result }
    ));
    mockGetTurnStatus.mockResolvedValue(committedStatus(key, result));

    const first = renderHook(() => useTurnStream(sessionId));
    const recovered: { value: TurnResponse | null } = { value: null };
    await act(async () => {
      recovered.value = await first.result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
    });

    await waitFor(() => expect(first.result.current.lastResult?.content_outcome).toEqual(result.content_outcome));
    expect(recovered.value?.action_resolution).toEqual(result.action_resolution);
    expect(recovered.value?.time_advance_result).toEqual(result.time_advance_result);
    expect(recovered.value?.content_outcome).toEqual(result.content_outcome);
    expect(first.result.current.isPending).toBe(false);
    expect(localStorage.getItem(pendingKey)).toBeNull();
    const acknowledgement = JSON.parse(localStorage.getItem(ackKey)!);
    expect(acknowledgement).toMatchObject({
      userId: user.id,
      sessionId,
      idempotencyKey: key,
      transactionId: result.transaction_id,
    });
    expect(acknowledgement).not.toHaveProperty('result');

    first.unmount();
    const refreshed = renderHook(() => useTurnStream(sessionId));
    await act(async () => {
      await refreshed.result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
    });
    expect(refreshed.result.current.lastResult?.content_outcome).toEqual(result.content_outcome);
    expect(mockGetLatestTurnStatus).toHaveBeenLastCalledWith(sessionId, key);
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
  });

  it('keeps a committed claim locked when its public snapshot is partial', async () => {
    const key = 'partial-key';
    localStorage.setItem(pendingKey, JSON.stringify({
      version: 1,
      userId: user.id,
      sessionId,
      idempotencyKey: key,
      request: { action: '观察' },
      createdAt: '2026-01-01T00:00:00Z',
    }));
    mockGetTurnStatus.mockResolvedValue(committedStatus(key, {
      turn_index: 4,
      narration: '不完整回执',
      world_time: {},
    }));

    const { result } = renderHook(() => useTurnStream(sessionId));
    await act(async () => {
      await result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
    });

    expect(result.current.isPending).toBe(true);
    expect(result.current.recoveryState).toBe('incomplete');
    expect(localStorage.getItem(pendingKey)).toContain(key);
    expect(localStorage.getItem(ackKey)).toBeNull();
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
  });

  it('allows only one of two same-session hooks to start a turn while the lock is held', async () => {
    let resolveFirstUser: (value: typeof user) => void = () => undefined;
    const firstUserRequest = new Promise<typeof user>((resolve) => {
      resolveFirstUser = resolve;
    });
    mockGetCurrentUser.mockImplementationOnce(() => firstUserRequest).mockResolvedValue(user);

    let releaseStream: () => void = () => undefined;
    const streamGate = new Promise<void>((resolve) => {
      releaseStream = resolve;
    });
    let submittedKey = '';
    mockCreateTurnStream.mockImplementation((_requestedSession, _action, _mock, key) => {
      submittedKey = key ?? '';
      const events: AsyncIterable<TurnCompletedEvent> = {
        async *[Symbol.asyncIterator]() {
          await streamGate;
          yield completedEvent(submittedKey);
        },
      };
      return { abort: jest.fn(), events } as ReturnType<typeof api.createTurnStream>;
    });
    mockGetTurnStatus.mockImplementation(async (requestedSession, key) => committedStatus(
      key ?? '',
      completeResult(key ?? ''),
    ));

    const firstTab = renderHook(() => useTurnStream(sessionId));
    const secondTab = renderHook(() => useTurnStream(sessionId));
    let firstSubmission!: Promise<TurnResponse | null>;
    await act(async () => {
      firstSubmission = firstTab.result.current.submitTurn('first tab action');
      await waitFor(() => expect(mockGetCurrentUser).toHaveBeenCalledTimes(1));
    });

    let secondReceipt: TurnResponse | null = null;
    await act(async () => {
      secondReceipt = await secondTab.result.current.submitTurn('second tab action');
    });
    expect(secondReceipt).toBeNull();
    expect(mockGetCurrentUser).toHaveBeenCalledTimes(1);
    expect(mockGetLatestTurnStatus).not.toHaveBeenCalled();
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
    expect(secondTab.result.current.recoveryState).toBe('unconfirmed');

    resolveFirstUser(user);
    await waitFor(() => expect(mockCreateTurnStream).toHaveBeenCalledTimes(1));
    await act(async () => {
      releaseStream();
      await firstSubmission;
    });

    expect(mockCreateTurnStream).toHaveBeenCalledTimes(1);
    expect(lockManager.request).toHaveBeenCalledTimes(2);
    expect(lockManager.request).toHaveBeenNthCalledWith(
      1,
      `llm-rpg-engine:turn:${encodeURIComponent(sessionId)}`,
      { mode: 'exclusive', ifAvailable: true },
      expect.any(Function),
    );
    expect(lockManager.request).toHaveBeenNthCalledWith(
      2,
      `llm-rpg-engine:turn:${encodeURIComponent(sessionId)}`,
      { mode: 'exclusive', ifAvailable: true },
      expect.any(Function),
    );
  });

  it('does not let a late aborted receipt remove a newer pending key', async () => {
    const oldKey = 'late-old-key';
    const newerKey = 'newer-pending-key';
    localStorage.setItem(pendingKey, JSON.stringify(pendingRecord(oldKey)));
    let resolveStatus: (value: Awaited<ReturnType<typeof api.getTurnStatus>>) => void = () => undefined;
    mockGetTurnStatus.mockImplementationOnce(() => new Promise((resolve) => {
      resolveStatus = resolve;
    }));

    const { result } = renderHook(() => useTurnStream(sessionId));
    let recovery!: Promise<TurnResponse | null>;
    await act(async () => {
      recovery = result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
      await waitFor(() => expect(mockGetTurnStatus).toHaveBeenCalledWith(sessionId, oldKey));
    });

    localStorage.setItem(pendingKey, JSON.stringify(pendingRecord(newerKey)));
    resolveStatus({
      session_id: sessionId,
      idempotency_key: oldKey,
      status: 'aborted',
      result: null,
    });
    await act(async () => {
      await recovery;
    });

    expect(JSON.parse(localStorage.getItem(pendingKey)!).idempotencyKey).toBe(newerKey);
    expect(result.current.isPending).toBe(true);
    expect(result.current.recoveryState).toBe('unconfirmed');
    expect(localStorage.getItem(ackKey)).toBeNull();
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
  });

  it('does not let a late aborted acknowledgement remove a newer acknowledged key', async () => {
    const oldKey = 'late-old-ack-key';
    const newerKey = 'newer-ack-key';
    localStorage.setItem(ackKey, JSON.stringify(acknowledgedRecord(oldKey, 'old-transaction')));
    let resolveStatus: (value: Awaited<ReturnType<typeof api.getTurnStatus>>) => void = () => undefined;
    mockGetTurnStatus.mockImplementationOnce(() => new Promise((resolve) => {
      resolveStatus = resolve;
    }));

    const { result } = renderHook(() => useTurnStream(sessionId));
    let recovery!: Promise<TurnResponse | null>;
    await act(async () => {
      recovery = result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
      await waitFor(() => expect(mockGetTurnStatus).toHaveBeenCalledWith(sessionId, oldKey));
    });

    localStorage.setItem(ackKey, JSON.stringify(acknowledgedRecord(newerKey, 'new-transaction')));
    resolveStatus({
      session_id: sessionId,
      idempotency_key: oldKey,
      status: 'aborted',
      result: null,
    });
    await act(async () => {
      await recovery;
    });

    expect(JSON.parse(localStorage.getItem(ackKey)!).idempotencyKey).toBe(newerKey);
    expect(result.current.isPending).toBe(true);
    expect(result.current.recoveryState).toBe('unconfirmed');
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
  });

  it('fails closed before user/status preflight when Web Locks are unavailable', async () => {
    Object.defineProperty(navigator, 'locks', { configurable: true, value: undefined });
    const { result } = renderHook(() => useTurnStream(sessionId));

    await act(async () => {
      await result.current.submitTurn('do not post without a cross-tab lock');
    });

    expect(result.current.isPending).toBe(true);
    expect(result.current.recoveryState).toBe('unconfirmed');
    expect(mockGetCurrentUser).not.toHaveBeenCalled();
    expect(mockGetLatestTurnStatus).not.toHaveBeenCalled();
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
    expect(localStorage.getItem(pendingKey)).toBeNull();
  });

  it('fails closed before user/status preflight when persistent storage is unavailable', async () => {
    Object.defineProperty(window, 'localStorage', {
      configurable: true,
      get: () => { throw new Error('persistent storage disabled'); },
    });
    const { result } = renderHook(() => useTurnStream(sessionId));

    await act(async () => {
      await result.current.submitTurn('do not post without persistent storage');
    });

    expect(result.current.isPending).toBe(true);
    expect(result.current.recoveryState).toBe('error');
    expect(mockGetCurrentUser).not.toHaveBeenCalled();
    expect(mockGetLatestTurnStatus).not.toHaveBeenCalled();
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
  });

  it('returns a terminal receipt recovered from shared storage without creating another POST', async () => {
    const terminalKey = 'terminal-recovered-in-another-tab';
    localStorage.setItem(pendingKey, JSON.stringify(pendingRecord(terminalKey)));
    mockGetTurnStatus.mockResolvedValue(committedStatus(terminalKey, completeResult(terminalKey)));

    const { result } = renderHook(() => useTurnStream(sessionId));
    let submitted: TurnResponse | null = null;
    await act(async () => {
      submitted = await result.current.submitTurn('an action after the terminal receipt');
    });

    expect(submitted).toMatchObject({
      idempotency_key: terminalKey,
      content_outcome: { status: 'succeeded', reason: 'goal_complete', tick: 12 },
    });
    expect(result.current.isComplete).toBe(true);
    expect(mockGetCurrentUser).toHaveBeenCalledTimes(1);
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
    expect(localStorage.getItem(pendingKey)).toBeNull();
    expect(JSON.parse(localStorage.getItem(ackKey)!).idempotencyKey).toBe(terminalKey);
  });

  it('restores the first terminal ACK after refresh and never posts from that recovered state', async () => {
    let terminalKey = '';
    let terminalReceipt!: TurnResponse;
    mockGetLatestTurnStatus.mockResolvedValue({ session_id: sessionId, status: 'none' });
    mockGetTurnStatus.mockImplementation(async (_requestedSession, key) => (
      committedStatus(key, completeResult(key))
    ));
    mockCreateTurnStream.mockImplementation((_requestedSession, _action, _mock, key) => {
      terminalKey = key ?? '';
      terminalReceipt = completeResult(terminalKey);
      return streamWithCompletedEvent(completedEvent(terminalKey));
    });

    const firstHook = renderHook(() => useTurnStream(sessionId));
    let initialResult: TurnResponse | null = null;
    await act(async () => {
      initialResult = await firstHook.result.current.submitTurn('finish the terminal turn');
    });
    expect(initialResult).toMatchObject({
      idempotency_key: terminalKey,
      content_outcome: terminalReceipt.content_outcome,
    });
    expect(localStorage.getItem(pendingKey)).toBeNull();
    expect(JSON.parse(localStorage.getItem(ackKey)!).idempotencyKey).toBe(terminalKey);

    firstHook.unmount();
    mockGetCurrentUser.mockClear();
    mockGetLatestTurnStatus.mockClear();
    mockGetTurnStatus.mockClear();
    mockCreateTurnStream.mockClear();
    lockManager.request.mockClear();

    const refreshedHook = renderHook(() => useTurnStream(sessionId));
    let recovered: TurnResponse | null = null;
    await act(async () => {
      recovered = await refreshedHook.result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
    });

    expect(mockGetLatestTurnStatus).toHaveBeenCalledWith(sessionId, terminalKey);
    expect(mockGetTurnStatus).toHaveBeenCalledWith(sessionId, terminalKey);
    expect(recovered).toMatchObject({
      idempotency_key: terminalKey,
      content_outcome: terminalReceipt.content_outcome,
    });
    expect(refreshedHook.result.current.lastResult).toMatchObject({
      idempotency_key: terminalKey,
      content_outcome: terminalReceipt.content_outcome,
    });
    expect(refreshedHook.result.current.isComplete).toBe(true);

    // Simulate an acknowledgement skip after the fresh hook restored verified state.
    localStorage.removeItem(ackKey);
    let submitted: TurnResponse | null = null;
    await act(async () => {
      submitted = await refreshedHook.result.current.submitTurn('must not create a post-terminal turn');
    });

    expect(submitted).toMatchObject({ idempotency_key: terminalKey });
    expect(mockGetCurrentUser).toHaveBeenCalledTimes(1);
    expect(mockGetLatestTurnStatus).toHaveBeenCalledTimes(1);
    expect(mockGetTurnStatus).toHaveBeenCalledTimes(1);
    expect(lockManager.request).toHaveBeenCalledTimes(1);
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
  });

  it('does not synthesize a receipt from an ACK when the per-key lookup is unknown', async () => {
    const key = 'unverified-terminal-ack';
    localStorage.setItem(ackKey, JSON.stringify(acknowledgedRecord(key, 'transaction-4')));
    mockGetLatestTurnStatus.mockResolvedValue({ session_id: sessionId, status: 'none' });
    mockGetTurnStatus.mockResolvedValue({
      session_id: sessionId,
      idempotency_key: key,
      status: 'unknown',
      result: null,
    });

    const { result } = renderHook(() => useTurnStream(sessionId));
    await act(async () => {
      await result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
    });

    expect(result.current.lastResult).toBeNull();
    expect(result.current.isPending).toBe(true);
    expect(result.current.recoveryState).toBe('unconfirmed');
    expect(localStorage.getItem(ackKey)).not.toBeNull();
    await act(async () => {
      await result.current.submitTurn('do not post while the ACK is unverified');
    });
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
  });

  it('keeps an incomplete committed ACK locked when the latest status is none', async () => {
    const key = 'incomplete-terminal-ack';
    localStorage.setItem(ackKey, JSON.stringify(acknowledgedRecord(key, 'transaction-4')));
    mockGetLatestTurnStatus.mockResolvedValue({ session_id: sessionId, status: 'none' });
    mockGetTurnStatus.mockResolvedValue(committedStatus(key, {
      turn_index: 4,
      narration: 'partial frozen receipt',
      world_time: {},
    }));

    const { result } = renderHook(() => useTurnStream(sessionId));
    await act(async () => {
      await result.current.recoverPendingTurn({ maxPolls: 1, pollIntervalMs: 0 });
    });

    expect(result.current.lastResult).toBeNull();
    expect(result.current.isPending).toBe(true);
    expect(result.current.recoveryState).toBe('incomplete');
    expect(localStorage.getItem(ackKey)).not.toBeNull();
    await act(async () => {
      await result.current.submitTurn('do not post with an incomplete ACK');
    });
    expect(mockCreateTurnStream).not.toHaveBeenCalled();
  });
});
