'use client';

import { useState, useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { getPlayerInventory, getPlayerInventoryStats } from '@/lib/api';
import type { PlayerInventoryItem, InventoryStats } from '@/types/api';

interface InventoryPanelProps {
  sessionId: string;
}

const CATEGORY_ALL = 'all';
const CATEGORIES = [CATEGORY_ALL, 'consumable', 'equipment', 'quest_item', 'key_item'] as const;
type CategoryFilter = typeof CATEGORIES[number];

const RARITY_COLORS: Record<string, string> = {
  common: 'bg-subtle text-ink-secondary border border-line',
  uncommon: 'bg-jade/15 text-jade border border-jade/25',
  rare: 'bg-mineral/15 text-mineral border border-mineral/25',
  epic: 'bg-gold/15 text-gold border border-gold/30',
  legendary: 'bg-cinnabar/15 text-cinnabar border border-cinnabar/30',
};

function getRarityColor(rarity: string): string {
  return RARITY_COLORS[rarity.toLowerCase()] || RARITY_COLORS.common;
}

export function InventoryPanel({ sessionId }: InventoryPanelProps) {
  const t = useTranslations('Game');
  const [items, setItems] = useState<PlayerInventoryItem[]>([]);
  const [stats, setStats] = useState<InventoryStats | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedCategory, setSelectedCategory] = useState<CategoryFilter>(CATEGORY_ALL);
  const [selectedItem, setSelectedItem] = useState<PlayerInventoryItem | null>(null);

  useEffect(() => {
    let cancelled = false;
    const fetch = async () => {
      setIsLoading(true);
      setError(null);
      try {
        const [inventoryData, statsData] = await Promise.all([
          getPlayerInventory(sessionId, selectedCategory === CATEGORY_ALL ? undefined : selectedCategory),
          getPlayerInventoryStats(sessionId),
        ]);
        if (!cancelled) {
          setItems(inventoryData);
          setStats(statsData);
        }
      } catch {
        if (!cancelled) {
          setError(t('inventoryLoadError'));
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    };
    fetch();
    return () => {
      cancelled = true;
    };
  }, [sessionId, selectedCategory, t]);

  const handleCategoryChange = (category: CategoryFilter) => {
    setSelectedCategory(category);
    setSelectedItem(null);
  };

  const handleItemClick = (item: PlayerInventoryItem) => {
    setSelectedItem(selectedItem?.id === item.id ? null : item);
  };

  if (isLoading) {
    return (
      <div className="bg-surface rounded-2xl border border-line p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
          {t('inventory')}
        </h3>
        <p className="text-ink-muted text-sm">{t('loading')}</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="bg-surface rounded-2xl border border-cinnabar/30 p-4">
        <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
          {t('inventory')}
        </h3>
        <p className="text-cinnabar text-sm">{error}</p>
      </div>
    );
  }

  return (
    <div className="bg-surface rounded-2xl border border-line p-4">
      <h3 className="text-xs font-medium uppercase tracking-wider text-ink-muted mb-3">
        {t('inventory')}
      </h3>

      {stats && (
        <div className="mb-3 pb-3 border-b border-line">
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-secondary font-mono">
            <span>{t('inventoryTotalItems')}: {stats.total_items}</span>
            <span>{t('inventoryUniqueItems')}: {stats.unique_items}</span>
          </div>
        </div>
      )}

      <div className="flex flex-wrap gap-1.5 mb-3">
        {CATEGORIES.map((category) => (
          <button
            key={category}
            type="button"
            onClick={() => handleCategoryChange(category)}
            className={`px-2.5 py-1 text-xs rounded-full border transition-colors cursor-pointer ${
              selectedCategory === category
                ? 'bg-gold/15 border-gold/35 text-gold font-medium'
                : 'bg-subtle/60 border-line text-ink-secondary hover:text-ink hover:bg-hover'
            }`}
          >
            {t(`inventoryCategory_${category}`)}
          </button>
        ))}
      </div>

      {items.length === 0 ? (
        <p className="text-ink-muted text-sm">{t('inventoryEmpty')}</p>
      ) : (
        <div className="space-y-2 max-h-[340px] overflow-y-auto pr-1">
          {items.map((item) => (
            <div key={item.id}>
              <button
                type="button"
                onClick={() => handleItemClick(item)}
                className="w-full text-left p-2.5 rounded-xl border border-line bg-subtle/35 hover:border-gold/35 hover:bg-subtle/70 transition-colors cursor-pointer"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className={`px-1.5 py-0.5 rounded text-[11px] font-medium ${getRarityColor(item.rarity)}`}>
                      {item.rarity}
                    </span>
                    <span className="text-sm text-ink truncate">
                      {item.name}
                    </span>
                  </div>
                  <span className="text-xs font-mono text-ink-secondary flex-shrink-0">
                    x{item.quantity}
                  </span>
                </div>
              </button>

              {selectedItem?.id === item.id && (
                <div className="mt-1.5 p-3 bg-subtle/60 rounded-xl border border-line">
                  <p className="text-xs text-ink-secondary leading-relaxed mb-2">
                    {item.description}
                  </p>
                  {item.effects && Object.keys(item.effects).length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {Object.entries(item.effects).map(([effect, value]) => (
                        <span
                          key={effect}
                          className="px-2 py-0.5 bg-gold/15 border border-gold/25 text-gold rounded-full text-xs font-mono"
                        >
                          {effect}: {value > 0 ? '+' : ''}{value}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
