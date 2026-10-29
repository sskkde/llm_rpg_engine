export type TurnSessionLockResult<T> =
  | { acquired: true; value: T }
  | { acquired: false; reason: 'unsupported' | 'busy' | 'unavailable'; error?: unknown };

interface TurnSessionLockManager {
  request<T>(
    name: string,
    options: { mode: 'exclusive'; ifAvailable: true },
    callback: (lock: object | null) => Promise<T>,
  ): Promise<T>;
}

function getTurnLockManager(): TurnSessionLockManager | null {
  if (typeof navigator === 'undefined') return null;
  const locks = (navigator as unknown as { locks?: TurnSessionLockManager }).locks;
  return locks && typeof locks.request === 'function' ? locks : null;
}

/**
 * Runs work only while holding the browser's origin-wide lock for this session.
 * This deliberately has no localStorage or in-memory fallback: a missing lock
 * implementation must fail closed rather than allow a duplicate turn POST.
 */
export async function withTurnSessionLock<T>(
  sessionId: string,
  work: () => Promise<T>,
): Promise<TurnSessionLockResult<T>> {
  const lockManager = getTurnLockManager();
  if (!lockManager) return { acquired: false, reason: 'unsupported' };

  let workStarted = false;
  try {
    return await lockManager.request(
      `llm-rpg-engine:turn:${encodeURIComponent(sessionId)}`,
      { mode: 'exclusive', ifAvailable: true },
      async (lock) => {
        if (!lock) return { acquired: false, reason: 'busy' };
        workStarted = true;
        return { acquired: true, value: await work() };
      },
    );
  } catch (error) {
    if (workStarted) throw error;
    return { acquired: false, reason: 'unavailable', error };
  }
}
