'use client';

import { useState, useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { generateBGM } from '@/lib/api';
import { AssetFallback } from '@/components/assets/AssetFallback';
import type { AssetResponse } from '@/types/api';

const BGM_MUTED_KEY = 'llm_rpg_bgm_muted';

interface BGMControlProps {
  locationId?: string;
  sessionId?: string;
  muted?: boolean;
}

export function BGMControl({ locationId, sessionId, muted: mutedProp = false }: BGMControlProps) {
  const t = useTranslations('Assets');
  const [isMuted, setIsMuted] = useState(() => {
    if (mutedProp) return true;
    if (typeof window === 'undefined') return false;
    return localStorage.getItem(BGM_MUTED_KEY) === 'true';
  });
  const [asset, setAsset] = useState<AssetResponse | null>(null);
  const [isLoading, setIsLoading] = useState(!isMuted && !mutedProp);
  const [isPlaying, setIsPlaying] = useState(false);

  useEffect(() => {
    localStorage.setItem(BGM_MUTED_KEY, String(isMuted));
  }, [isMuted]);

  useEffect(() => {
    if (isMuted || mutedProp) return;
    let cancelled = false;
    generateBGM({
      location_id: locationId,
      mood: 'calm',
      session_id: sessionId,
    })
      .then((result) => {
        if (!cancelled) setAsset(result);
      })
      .catch(() => {
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [locationId, sessionId, isMuted, mutedProp]);

  const toggleMute = () => setIsMuted(!isMuted);

  const pillClass =
    'inline-flex items-center gap-2 px-3 py-1.5 rounded-full border border-line bg-surface/90 text-xs text-ink-secondary shadow-sm';
  const iconBtnClass =
    'p-1 rounded-full hover:bg-subtle text-ink-secondary hover:text-gold transition-colors cursor-pointer';

  if (isMuted || mutedProp) {
    return (
      <div className={pillClass}>
        <svg className="w-3.5 h-3.5 text-ink-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M5.586 15H4a1 1 0 01-1-1v-4a1 1 0 011-1h1.586l4.707-4.707C10.923 3.663 12 4.109 12 5v14c0 .891-1.077 1.337-1.707.707L5.586 15z" />
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M17 14l2-2m0 0l2-2m-2 2l-2-2m2 2l2 2" />
        </svg>
        <span className="hidden sm:inline">{t('bgmMuted')}</span>
        <button
          onClick={toggleMute}
          className={iconBtnClass}
          aria-label={t('play')}
        >
          <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M15.536 8.464a5 5 0 010 7.072m2.828-9.9a9 9 0 010 12.728M5.586 15H4a1 1 0 01-1-1v-4a1 1 0 011-1h1.586l4.707-4.707C10.923 3.663 12 4.109 12 5v14c0 .891-1.077 1.337-1.707.707L5.586 15z" />
          </svg>
        </button>
      </div>
    );
  }

  if (isLoading) {
    return (
      <div className={pillClass}>
        <AssetFallback variant="loading" message={t('generating')} />
        <button
          onClick={toggleMute}
          className={iconBtnClass}
          aria-label={t('bgmMuted')}
        >
          <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M5.586 15H4a1 1 0 01-1-1v-4a1 1 0 011-1h1.586l4.707-4.707C10.923 3.663 12 4.109 12 5v14c0 .891-1.077 1.337-1.707.707L5.586 15z" />
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M17 14l2-2m0 0l2-2m-2 2l-2-2m2 2l2 2" />
          </svg>
        </button>
      </div>
    );
  }

  if (asset && asset.generation_status === 'completed') {
    return (
      <div className={pillClass}>
        <button
          onClick={() => setIsPlaying(!isPlaying)}
          className="p-1 rounded-full bg-gold/15 text-gold hover:bg-gold/25 transition-colors cursor-pointer"
          aria-label={isPlaying ? t('pause') : t('play')}
        >
          {isPlaying ? (
            <svg className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M6 5h4v14H6zM14 5h4v14h-4z" />
            </svg>
          ) : (
            <svg className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M8 5v14l11-7z" />
            </svg>
          )}
        </button>
        <span className="hidden sm:inline text-ink-secondary">{t('bgmAvailable')}</span>
        <button
          onClick={toggleMute}
          className={iconBtnClass}
          aria-label={t('bgmMuted')}
        >
          <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M5.586 15H4a1 1 0 01-1-1v-4a1 1 0 011-1h1.586l4.707-4.707C10.923 3.663 12 4.109 12 5v14c0 .891-1.077 1.337-1.707.707L5.586 15z" />
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M17 14l2-2m0 0l2-2m-2 2l-2-2m2 2l2 2" />
          </svg>
        </button>
      </div>
    );
  }

  return (
    <div className={pillClass}>
      <svg className="w-3.5 h-3.5 text-ink-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M9 19V6l12-3v13M9 19c0 1.105-1.343 2-3 2s-3-.895-3-2 1.343-2 3-2 3 .895 3 2zm12-3c0 1.105-1.343 2-3 2s-3-.895-3-2 1.343-2 3-2 3 .895 3 2zM9 10l12-3" />
      </svg>
      <span className="hidden sm:inline">{t('bgmUnavailable')}</span>
      <button
        onClick={toggleMute}
        className={iconBtnClass}
        aria-label={t('bgmMuted')}
      >
        <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M5.586 15H4a1 1 0 01-1-1v-4a1 1 0 011-1h1.586l4.707-4.707C10.923 3.663 12 4.109 12 5v14c0 .891-1.077 1.337-1.707.707L5.586 15z" />
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M17 14l2-2m0 0l2-2m-2 2l-2-2m2 2l2 2" />
        </svg>
      </button>
    </div>
  );
}
