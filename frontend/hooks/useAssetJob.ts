'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import { getAssetJob, retryAssetJob, cancelAssetJob } from '@/lib/api';
import type { AssetJobResponse } from '@/types/api';

const POLL_INTERVAL_MS = 2000;
const DEFAULT_MAX_POLLS = 15;

interface UseAssetJobOptions {
  jobId: string | null;
  pollInterval?: number;
  maxPolls?: number;
  onCompleted?: (job: AssetJobResponse) => void;
  onFailed?: (job: AssetJobResponse) => void;
}

interface UseAssetJobReturn {
  job: AssetJobResponse | null;
  isLoading: boolean;
  error: string | null;
  isPolling: boolean;
  pollingStopped: boolean;
  retry: () => Promise<void>;
  cancel: () => Promise<void>;
  refetch: () => Promise<void>;
}

export function useAssetJob({ jobId, pollInterval = POLL_INTERVAL_MS, maxPolls = DEFAULT_MAX_POLLS, onCompleted, onFailed }: UseAssetJobOptions): UseAssetJobReturn {
  const [job, setJob] = useState<AssetJobResponse | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isPolling, setIsPolling] = useState(false);
  const [stoppedJobId, setStoppedJobId] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollCountRef = useRef(0);
  const onCompletedRef = useRef(onCompleted);
  const onFailedRef = useRef(onFailed);
  const effectiveMaxPolls = Math.max(1, maxPolls);
  // Derive stopped state from the job id so changing jobs clears it without
  // synchronously setting state inside an effect.
  const pollingStopped = jobId !== null && stoppedJobId === jobId;
  
  // Update refs when callbacks change — must be inside useEffect per React 19 strict mode
  useEffect(() => {
    onCompletedRef.current = onCompleted;
    onFailedRef.current = onFailed;
  });

  const fetchJob = useCallback(async () => {
    if (!jobId) return;
    if (pollCountRef.current >= effectiveMaxPolls) {
      setIsPolling(false);
      setStoppedJobId(jobId);
      return;
    }
    pollCountRef.current += 1;
    try {
      const result = await getAssetJob(jobId);
      setJob(result);
      setError(null);

      if (result.status === 'completed' || result.status === 'failed' || result.status === 'cancelled') {
        setIsPolling(false);
        setStoppedJobId(null);
        if (result.status === 'completed' && onCompletedRef.current) {
          onCompletedRef.current(result);
        }
        if (result.status === 'failed' && onFailedRef.current) {
          onFailedRef.current(result);
        }
      } else if (pollCountRef.current >= effectiveMaxPolls) {
        setIsPolling(false);
        setStoppedJobId(jobId);
      }
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to fetch job status';
      setError(message);
      if (pollCountRef.current >= effectiveMaxPolls) {
        setIsPolling(false);
        setStoppedJobId(jobId);
      }
    }
  }, [jobId, effectiveMaxPolls]);

  useEffect(() => {
    if (!jobId || !isPolling) {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
      return;
    }

    const initialTimer = setTimeout(() => {
      fetchJob();
    }, 0);
    pollRef.current = setInterval(fetchJob, pollInterval);

    return () => {
      clearTimeout(initialTimer);
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [jobId, isPolling, pollInterval, fetchJob]);

  useEffect(() => {
    if (jobId) {
      pollCountRef.current = 0;
      const timer = setTimeout(() => {
        setIsPolling(true);
        setStoppedJobId(null);
      }, 0);
      return () => {
        clearTimeout(timer);
        setIsPolling(false);
      };
    }
    pollCountRef.current = 0;
    return () => setIsPolling(false);
  }, [jobId]);

  const retry = useCallback(async () => {
    if (!jobId) return;
    setIsLoading(true);
    setError(null);
    try {
      const result = await retryAssetJob(jobId);
      setJob(result);
      pollCountRef.current = 0;
      setStoppedJobId(null);
      setIsPolling(true);
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to retry job';
      setError(message);
    } finally {
      setIsLoading(false);
    }
  }, [jobId]);

  const cancel = useCallback(async () => {
    if (!jobId) return;
    setIsLoading(true);
    setError(null);
    try {
      const result = await cancelAssetJob(jobId);
      setJob(result);
      setStoppedJobId(null);
      setIsPolling(false);
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to cancel job';
      setError(message);
    } finally {
      setIsLoading(false);
    }
  }, [jobId]);

  const refetch = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      if (jobId) {
        const result = await getAssetJob(jobId);
        setJob(result);
      }
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to fetch job status';
      setError(message);
    } finally {
      setIsLoading(false);
    }
  }, [jobId]);

  return { job, isLoading, error, isPolling, pollingStopped, retry, cancel, refetch };
}
