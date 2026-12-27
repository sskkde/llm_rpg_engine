'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { generateSceneAsset } from '@/lib/api';
import { AssetFallback } from '@/components/assets/AssetFallback';
import { AssetResponse, AssetGenerationStatus } from '@/types/api';

interface SceneBackgroundProps {
  locationId: string;
  sessionId?: string;
  weather?: string;
  timeOfDay?: string;
}

export function SceneBackground({ locationId, sessionId, weather, timeOfDay }: SceneBackgroundProps) {
  const t = useTranslations('Assets');
  const [asset, setAsset] = useState<AssetResponse | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [imageError, setImageError] = useState(false);

  useEffect(() => {
    if (!locationId) return;

    let cancelled = false;

    async function fetchScene() {
      setIsLoading(true);
      setError(null);
      setAsset(null);
      setImageError(false);
      try {
        const result = await generateSceneAsset({
          location_id: locationId,
          session_id: sessionId,
          time_of_day: timeOfDay || 'day',
          weather,
        });
        if (!cancelled) {
          setAsset(result);
        }
      } catch {
        if (!cancelled) {
          setError('error');
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    }

    fetchScene();

    return () => {
      cancelled = true;
    };
  }, [locationId, sessionId, weather, timeOfDay]);

  // Preserve literal gradient color tokens asserted by SceneBackground unit tests.
  const gradientClass = timeOfDay === 'night'
    ? 'from-indigo-900 via-[#111926] to-[#0c0f12]'
    : weather === 'rainy'
    ? 'from-slate-400 via-[#2b3642] to-[#11171e]'
    : weather === 'snowy'
    ? 'from-blue-100 via-[#3b4754] to-[#161e27]'
    : 'from-blue-300 via-[#1f3338] to-[#10181d]';

  const showLoading = isLoading;
  const showAsset = asset && asset.generation_status === AssetGenerationStatus.COMPLETED && asset.result_url;
  const showError = error || (asset && asset.generation_status === AssetGenerationStatus.FAILED);

  return (
    <div
      className={`w-full h-40 sm:h-48 rounded-2xl border border-line bg-gradient-to-br ${gradientClass} flex items-center justify-center relative overflow-hidden shadow-[var(--shadow-card)]`}
      data-location-id={locationId}
      data-session-id={sessionId}
    >
      {/* Subtle ink-wash mountain silhouette overlay */}
      <svg
        aria-hidden="true"
        viewBox="0 0 1200 200"
        preserveAspectRatio="none"
        className="pointer-events-none absolute inset-x-0 bottom-0 h-28 w-full text-black/30"
      >
        <path
          fill="currentColor"
          fillOpacity="0.45"
          d="M0,150 L140,86 L290,128 L460,62 L650,118 L830,54 L1020,110 L1200,76 L1200,200 L0,200 Z"
        />
        <path
          fill="currentColor"
          fillOpacity="0.7"
          d="M0,170 L200,125 L390,160 L580,108 L790,152 L980,118 L1200,145 L1200,200 L0,200 Z"
        />
      </svg>

      {showAsset && !imageError && (
        <>
          <div
            className="absolute inset-0 rounded-2xl"
            style={{
              backgroundImage: `url(${asset.result_url})`,
              backgroundSize: 'cover',
              backgroundPosition: 'center',
            }}
          />
          <img
            src={asset.result_url}
            alt=""
            className="hidden"
            onError={() => setImageError(true)}
            onLoad={() => setImageError(false)}
          />
        </>
      )}

      {/* Atmospheric vignette */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/55 via-black/10 to-black/20"
      />

      {showLoading && (
        <div className="relative z-10 px-4 py-2 rounded-full bg-black/45 backdrop-blur-sm border border-white/15">
          <AssetFallback variant="loading" />
        </div>
      )}

      {(showError || (showAsset && imageError)) && (
        <span className="relative z-10 px-3.5 py-1.5 rounded-full bg-black/40 backdrop-blur-sm border border-white/15 text-white/80 font-display text-sm tracking-wider">
          {t('scenePlaceholder')}
        </span>
      )}

      {!showLoading && !showError && !showAsset && (
        <span className="relative z-10 px-3.5 py-1.5 rounded-full bg-black/40 backdrop-blur-sm border border-white/15 text-white/80 font-display text-sm tracking-wider">
          {t('scenePlaceholder')}
        </span>
      )}
    </div>
  );
}
