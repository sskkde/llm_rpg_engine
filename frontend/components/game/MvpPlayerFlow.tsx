'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { getPublicContentCatalog, instantiateContentV1Version } from '@/lib/api';
import type {
  InstantiateContentVersionResponse,
  PublicContentCatalog,
  PublicContentVersion,
} from '@/types/api';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { ErrorMessage } from '@/components/ui/ErrorMessage';

interface MvpPlayerFlowProps {
  onStarted: (instance: InstantiateContentVersionResponse) => void;
}

function readableError(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === 'object' && error !== null && 'detail' in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === 'string' && detail) return detail;
  }
  return fallback;
}

export function MvpPlayerFlow({ onStarted }: MvpPlayerFlowProps) {
  const t = useTranslations('Saves');
  const [catalog, setCatalog] = useState<PublicContentCatalog | null>(null);
  const [selectedVersionId, setSelectedVersionId] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [isStarting, setIsStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const versions = useMemo(
    () => catalog?.packages.flatMap((pack) => pack.versions.map((version) => ({
      packageId: pack.story_package_id,
      version,
    }))) ?? [],
    [catalog],
  );
  const selected = versions.find((entry) => entry.version.version_id === selectedVersionId) ?? null;

  const loadCatalog = useCallback(async () => {
    try {
      const response = await getPublicContentCatalog();
      setCatalog(response);
      setSelectedVersionId(response.packages[0]?.versions[0]?.version_id ?? '');
    } catch (loadError) {
      setCatalog(null);
      setSelectedVersionId('');
      setError(readableError(loadError, t('failedToLoadContentCatalog')));
    } finally {
      setIsLoading(false);
    }
  }, [t]);

  const retryLoadCatalog = useCallback(() => {
    setIsLoading(true);
    setError(null);
    void loadCatalog();
  }, [loadCatalog]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => active ? loadCatalog() : undefined);
    return () => {
      active = false;
    };
  }, [loadCatalog]);

  const handleStart = async () => {
    if (!selected || isStarting) return;
    setIsStarting(true);
    setError(null);
    try {
      const instance = await instantiateContentV1Version({
        story_package_id: selected.packageId,
        version_id: selected.version.version_id,
        runtime_mode: 'content_v1',
      });
      onStarted(instance);
    } catch (startError) {
      setError(readableError(startError, t('failedToStartSelectedVersion')));
    } finally {
      setIsStarting(false);
    }
  };

  return (
    <Card variant="elevated" padding="lg" className="mb-6" data-testid="mvp-player-flow">
      <div className="flex items-center gap-2 mb-4">
        <span className="w-1.5 h-1.5 rotate-45 bg-gold inline-block" aria-hidden="true" />
        <h2 className="font-display text-xl font-semibold text-ink">
          {t('publishedContentVersions')}
        </h2>
      </div>
      {isLoading ? (
        <p role="status" className="text-sm text-ink-secondary" data-testid="content-catalog-loading">
          {t('loadingContentCatalog')}
        </p>
      ) : null}
      {error ? (
        <ErrorMessage message={error} onRetry={retryLoadCatalog} data-testid="content-catalog-error" />
      ) : null}
      {!isLoading && !error && versions.length === 0 ? (
        <p role="status" className="text-sm text-ink-muted" data-testid="content-catalog-empty">
          {t('noPublishedContent')}
        </p>
      ) : null}
      {!isLoading && versions.length > 0 ? (
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="flex-1">
            <label
              htmlFor="mvp-published-version"
              className="mb-1.5 block text-sm font-medium text-ink-secondary"
            >
              {t('selectContentVersion')}
            </label>
            <select
              id="mvp-published-version"
              aria-label={t('selectContentVersion')}
              data-testid="published-version-select"
              value={selectedVersionId}
              onChange={(event) => setSelectedVersionId(event.target.value)}
              disabled={isStarting}
              className="min-h-[44px] w-full rounded-lg border border-line bg-subtle/60 px-3.5 py-2 text-ink focus:outline-none focus:ring-2 focus:ring-gold/50 focus:border-gold/60 transition-colors"
            >
              <option value="" disabled>{t('selectVersionPlaceholder')}</option>
              {catalog?.packages.map((pack) => (
                <optgroup key={pack.story_package_id} label={pack.story_package_id}>
                  {pack.versions.map((version: PublicContentVersion) => (
                    <option key={version.version_id} value={version.version_id}>
                      {version.version} · {pack.story_package_id}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </div>
          <Button
            type="button"
            onClick={() => void handleStart()}
            disabled={isStarting || !selected}
            data-testid="start-selected-version"
            className="min-h-[44px]"
          >
            {isStarting ? t('startingSelectedVersion') : t('startSelectedVersion')}
          </Button>
        </div>
      ) : null}
    </Card>
  );
}
