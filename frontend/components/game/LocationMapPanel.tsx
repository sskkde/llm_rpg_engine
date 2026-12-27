'use client';

import { useEffect, useState, useCallback, useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { getPlayerLocations } from '@/lib/api';
import type { PlayerLocation } from '@/types/api';

interface LocationMapPanelProps {
  sessionId: string;
  currentLocationId?: string;
}

function DangerBadge({ level, t }: { level: PlayerLocation['danger_level']; t: ReturnType<typeof useTranslations<'Game'>> }) {
  const config = {
    safe: {
      bg: 'bg-jade/15 border border-jade/25',
      text: 'text-jade',
      dot: 'bg-jade',
      label: t('dangerSafe'),
    },
    dangerous: {
      bg: 'bg-gold/15 border border-gold/30',
      text: 'text-gold',
      dot: 'bg-gold',
      label: t('dangerDangerous'),
    },
    lethal: {
      bg: 'bg-cinnabar/15 border border-cinnabar/30',
      text: 'text-cinnabar',
      dot: 'bg-cinnabar',
      label: t('dangerLethal'),
    },
  };
  const { bg, text, dot, label } = config[level];
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium flex-shrink-0 ${bg} ${text}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${dot}`} />
      {label}
    </span>
  );
}

function ConnectionGraph({ locations, currentLocationId }: {
  locations: PlayerLocation[];
  currentLocationId?: string;
}) {
  const t = useTranslations('Game');
  const locationMap = useMemo(
    () => new Map(locations.map(loc => [loc.location_id, loc])),
    [locations],
  );

  if (locations.length === 0) return null;

  const isCurrent = (loc: PlayerLocation) =>
    loc.is_current || loc.location_id === currentLocationId;

  return (
    <div className="mt-3 pt-3 border-t border-line">
      <h4 className="text-xs font-medium text-ink-muted mb-2">
        {t('connectionsTitle')}
      </h4>
      <div className="space-y-1.5 font-mono text-xs leading-relaxed">
        {locations.map(loc => {
          const connected = loc.connections
            .map(id => locationMap.get(id))
            .filter(Boolean) as PlayerLocation[];

          if (connected.length === 0) {
            return (
              <div key={loc.location_id} className="flex items-center gap-1.5">
                <span className={isCurrent(loc) ? 'text-gold font-bold' : 'text-ink-secondary'}>
                  {isCurrent(loc) ? '◆' : '◇'} {loc.name}
                </span>
              </div>
            );
          }

          return (
            <div key={loc.location_id}>
              <div className="flex items-center gap-1.5">
                <span className={isCurrent(loc) ? 'text-gold font-bold' : 'text-ink-secondary'}>
                  {isCurrent(loc) ? '◆' : '◇'} {loc.name}
                </span>
              </div>
              {connected.map((target, i) => (
                <div key={target.location_id} className="flex items-center gap-1.5 ml-3">
                  <span className="text-ink-muted">
                    {i === connected.length - 1 ? '└' : '├'}
                  </span>
                  <span className="text-ink-muted">──</span>
                  <span className={isCurrent(target) ? 'text-gold font-bold' : 'text-ink-secondary'}>
                    {isCurrent(target) ? '◆' : '○'} {target.name}
                  </span>
                  {!target.accessible && (
                    <span className="text-ink-muted" title={t('statusBlocked')}>🔒</span>
                  )}
                </div>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function LocationItem({
  location,
  isCurrent,
  isExpanded,
  onToggle,
  t,
}: {
  location: PlayerLocation;
  isCurrent: boolean;
  isExpanded: boolean;
  onToggle: () => void;
  t: ReturnType<typeof useTranslations<'Game'>>;
}) {
  return (
    <div
      className={`rounded-xl border transition-colors duration-200 ${
        isCurrent
          ? 'bg-gold/10 border-gold/40'
          : location.accessible
            ? 'bg-subtle/35 border-line hover:border-line-strong'
            : 'bg-subtle/20 border-line opacity-60'
      }`}
    >
      <button
        type="button"
        onClick={onToggle}
        className="w-full text-left px-3 py-2.5 flex items-center justify-between gap-2 focus:outline-none focus:ring-2 focus:ring-inset focus:ring-gold/50 rounded-xl cursor-pointer"
        aria-expanded={isExpanded}
      >
        <div className="flex items-center gap-2 min-w-0">
          {isCurrent ? (
            <span className="flex-shrink-0 w-2 h-2 rounded-full bg-gold animate-pulse" />
          ) : (
            <span className={`flex-shrink-0 w-2 h-2 rounded-full ${location.accessible ? 'bg-ink-muted/60' : 'bg-ink-muted/30'}`} />
          )}
          <span className={`text-sm truncate ${
            isCurrent
              ? 'font-display font-semibold text-gold'
              : location.accessible
                ? 'text-ink'
                : 'text-ink-muted'
          }`}>
            {location.name}
          </span>
          {!location.accessible && (
            <span className="text-xs text-ink-muted" title={t('statusBlocked')}>🔒</span>
          )}
        </div>
        <DangerBadge level={location.danger_level} t={t} />
      </button>

      {isExpanded && (
        <div className="px-3 pb-3 space-y-1.5">
          <p className="text-xs text-ink-secondary leading-relaxed">
            {location.description}
          </p>
          {location.connections.length > 0 && (
            <div className="flex items-center gap-1 text-xs text-ink-muted font-mono">
              <span>{t('connectionsLabel')}:</span>
              <span className="text-ink-secondary">
                {location.connections.length}
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function LocationMapPanel({ sessionId, currentLocationId }: LocationMapPanelProps) {
  const t = useTranslations('Game');
  const [locations, setLocations] = useState<PlayerLocation[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [showGraph, setShowGraph] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const loadLocations = async () => {
      setIsLoading(true);
      setError(null);
      try {
        const data = await getPlayerLocations(sessionId);
        if (!cancelled) {
          setLocations(data);
          const current = data.find(
            loc => loc.is_current || loc.location_id === currentLocationId
          );
          if (current) setExpandedId(current.location_id);
        }
      } catch {
        if (!cancelled) setError(t('locationsLoadError'));
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    };
    loadLocations();
    return () => { cancelled = true; };
  }, [sessionId, currentLocationId, t]);

  const handleToggle = useCallback((locationId: string) => {
    setExpandedId(prev => prev === locationId ? null : locationId);
  }, []);

  const { currentLocation, otherLocations } = useMemo(() => {
    const current = locations.find(
      loc => loc.is_current || loc.location_id === currentLocationId
    );
    const others = locations.filter(
      loc => !loc.is_current && loc.location_id !== currentLocationId
    );
    return { currentLocation: current, otherLocations: others };
  }, [locations, currentLocationId]);

  if (isLoading) {
    return (
      <div className="bg-surface rounded-2xl border border-line p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
          {t('locationMap')}
        </h3>
        <div className="flex items-center gap-2 text-sm text-ink-muted">
          <span className="flex gap-1">
            <span className="w-1.5 h-1.5 rounded-full bg-gold/70 animate-bounce" style={{ animationDelay: '0ms' }} />
            <span className="w-1.5 h-1.5 rounded-full bg-gold/70 animate-bounce" style={{ animationDelay: '150ms' }} />
            <span className="w-1.5 h-1.5 rounded-full bg-gold/70 animate-bounce" style={{ animationDelay: '300ms' }} />
          </span>
          <span>{t('loading')}</span>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="bg-surface rounded-2xl border border-cinnabar/30 p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-2">
          {t('locationMap')}
        </h3>
        <p className="text-cinnabar text-sm">{error}</p>
      </div>
    );
  }

  if (locations.length === 0) {
    return (
      <div className="bg-surface rounded-2xl border border-line p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
          {t('locationMap')}
        </h3>
        <div className="flex flex-col items-center py-5 text-ink-muted">
          <svg className="w-8 h-8 mb-2 opacity-60" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M9 20l-5.447-2.724A1 1 0 013 16.382V5.618a1 1 0 011.447-.894L9 7m0 13l6-3m-6 3V7m6 10l5.447 2.724A1 1 0 0021 18.382V7.618a1 1 0 00-.553-.894L15 4m0 13V4m0 0L9 7" />
          </svg>
          <p className="text-sm">{t('noLocationsDiscovered')}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="bg-surface rounded-2xl border border-line overflow-hidden">
      <div className="px-4 py-3 border-b border-line flex items-center justify-between gap-2">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted">
          {t('locationMap')}
        </h3>
        <div className="flex items-center gap-2">
          <span className="text-xs text-ink-muted font-mono">
            {t('locationsCount', { count: locations.length })}
          </span>
          <button
            type="button"
            onClick={() => setShowGraph(prev => !prev)}
            className={`px-2.5 py-1 text-xs rounded-full border transition-colors cursor-pointer ${
              showGraph
                ? 'bg-gold/15 border-gold/35 text-gold'
                : 'bg-subtle/60 border-line text-ink-secondary hover:text-ink hover:bg-hover'
            }`}
            title={showGraph ? t('hideGraph') : t('showGraph')}
          >
            {showGraph ? t('hideGraph') : t('showGraph')}
          </button>
        </div>
      </div>

      <div className="p-3 space-y-2 max-h-[380px] overflow-y-auto">
        {currentLocation && (
          <div className="mb-1">
            <div className="flex items-center gap-1.5 mb-1.5 px-1">
              <span className="text-[11px] font-medium text-gold uppercase tracking-wider">
                {t('currentLocation')}
              </span>
            </div>
            <LocationItem
              location={currentLocation}
              isCurrent={true}
              isExpanded={expandedId === currentLocation.location_id}
              onToggle={() => handleToggle(currentLocation.location_id)}
              t={t}
            />
          </div>
        )}

        {otherLocations.length > 0 && (
          <div>
            {currentLocation && (
              <div className="flex items-center gap-2 my-2.5 px-1">
                <div className="flex-1 h-px bg-line" />
                <span className="text-[11px] text-ink-muted">{t('otherLocations')}</span>
                <div className="flex-1 h-px bg-line" />
              </div>
            )}
            <div className="space-y-1.5">
              {otherLocations.map(loc => (
                <LocationItem
                  key={loc.location_id}
                  location={loc}
                  isCurrent={false}
                  isExpanded={expandedId === loc.location_id}
                  onToggle={() => handleToggle(loc.location_id)}
                  t={t}
                />
              ))}
            </div>
          </div>
        )}

        {showGraph && (
          <ConnectionGraph
            locations={locations}
            currentLocationId={currentLocationId}
          />
        )}
      </div>
    </div>
  );
}
