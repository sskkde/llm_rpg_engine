'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Link } from '@/i18n/navigation';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Loading } from '@/components/ui/Loading';
import { ErrorMessage } from '@/components/ui/ErrorMessage';
import { Tabs, TabList, Tab, TabPanel } from '@/components/ui/Tabs';
import {
  listWorlds, listChapters, listLocations,
  listNPCTemplates, listItemTemplates, listQuestTemplates,
  listEventTemplates, listPromptTemplates,
  updateWorld, updateChapter, updateLocation,
  updateNPCTemplate, updateItemTemplate, updateQuestTemplate,
  updateEventTemplate, updatePromptTemplate,
} from '@/lib/api';
import type {
  AdminWorld, AdminChapter, AdminLocation,
  AdminNPCTemplate, AdminItemTemplate, AdminQuestTemplate,
  AdminEventTemplate, AdminPromptTemplate,
} from '@/types/api';
import { SystemSettingsPanel } from '@/components/admin/SystemSettingsPanel';
import { FactionEditor } from '@/components/admin/FactionEditor';
import { PlotBeatEditor } from '@/components/admin/PlotBeatEditor';
import { ContentPackValidationPanel } from '@/components/admin/ContentPackValidationPanel';

export default function AdminPage() {
  return (
    <ProtectedRoute>
      <AdminContent />
    </ProtectedRoute>
  );
}

type AdminItem = AdminWorld | AdminChapter | AdminLocation | AdminNPCTemplate | AdminItemTemplate | AdminQuestTemplate | AdminEventTemplate | AdminPromptTemplate;

interface AdminSectionProps<T extends AdminItem> {
  title: string;
  fetchItems: () => Promise<T[]>;
  updateItem: (id: string, data: Partial<T>) => Promise<T>;
  columns: Array<{ key: keyof T; label: string }>;
}

function AdminSection<T extends AdminItem>({ title, fetchItems, updateItem, columns }: AdminSectionProps<T>) {
  const t = useTranslations('Admin');
  const [items, setItems] = useState<T[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editValues, setEditValues] = useState<Partial<T>>({});

  const load = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await fetchItems();
      setItems(data);
    } catch (err: unknown) {
      const status = (err as { status?: number })?.status;
      if (status === 401 || status === 403) {
        setError(t('adminRequired'));
      } else {
        setError(t('failedToLoad'));
      }
    } finally {
      setIsLoading(false);
    }
  }, [fetchItems, t]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
  }, [load]);

  const handleEdit = (item: T) => {
    setEditingId(item.id);
    setEditValues(Object.fromEntries(columns.map(c => [c.key, item[c.key]])) as Partial<T>);
  };

  const handleSave = async () => {
    if (!editingId) return;
    try {
      await updateItem(editingId, editValues);
      setEditingId(null);
      await load();
    } catch {
      setError(t('failedToUpdate'));
    }
  };

  if (isLoading) return <div className="py-8 flex justify-center"><Loading size="md" text={t('loading', { name: title })} /></div>;
  if (error) return <ErrorMessage message={error} variant="card" onRetry={load} />;

  return (
    <div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line bg-subtle/40">
              {columns.map(col => (
                <th key={String(col.key)} className="text-left px-3 py-2.5 text-xs font-medium uppercase tracking-wider text-ink-muted">
                  {col.label}
                </th>
              ))}
              <th className="text-left px-3 py-2.5 text-xs font-medium uppercase tracking-wider text-ink-muted">
                {t('actions')}
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map(item => (
              <tr key={item.id} className="border-b border-line/60 hover:bg-subtle/40 transition-colors">
                {columns.map(col => (
                  <td key={String(col.key)} className="px-3 py-2.5 min-w-[120px] text-ink">
                    {editingId === item.id ? (
                      <input
                        aria-label={col.label}
                        value={String(editValues[col.key] || '')}
                        onChange={e => setEditValues(prev => ({ ...prev, [col.key]: e.target.value }))}
                        className="px-2.5 py-1.5 bg-subtle/70 border border-line rounded-lg text-sm text-ink w-full focus:outline-none focus:ring-2 focus:ring-gold/50"
                      />
                    ) : (
                      String(item[col.key] || '-')
                    )}
                  </td>
                ))}
                <td className="px-3 py-2.5 min-w-[110px]">
                  {editingId === item.id ? (
                    <div className="flex flex-wrap gap-1.5">
                      <Button size="sm" onClick={handleSave}>{t('save')}</Button>
                      <Button size="sm" variant="ghost" onClick={() => setEditingId(null)}>{t('cancel')}</Button>
                    </div>
                  ) : (
                    <Button size="sm" variant="ghost" onClick={() => handleEdit(item)}>{t('edit')}</Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {items.length === 0 && (
        <p className="text-center py-8 text-sm text-ink-muted">{t('noItemsFound')}</p>
      )}
    </div>
  );
}

function AdminContent() {
  const t = useTranslations('Admin');

  return (
    <div className="min-h-[calc(100vh-4rem)] bg-canvas ink-atmosphere">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-10 space-y-6">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between pb-6 border-b border-line">
          <div>
            <h1 className="font-display text-3xl sm:text-4xl font-bold text-ink tracking-wide">
              {t('dashboard')}
            </h1>
            <p className="mt-1.5 text-sm text-ink-secondary">
              {t('contentDraftStudioDesc')}
            </p>
          </div>
          <Link href="/admin/content-packs">
            <Button variant="outline">
              {t('contentDraftStudio')}
            </Button>
          </Link>
        </div>

        <Card padding="md">
          <Tabs defaultTab="worlds">
            <TabList>
              <Tab value="worlds">{t('worlds')}</Tab>
              <Tab value="chapters">{t('chapters')}</Tab>
              <Tab value="locations">{t('locations')}</Tab>
              <Tab value="npcs">{t('npcs')}</Tab>
              <Tab value="items">{t('items')}</Tab>
              <Tab value="quests">{t('quests')}</Tab>
              <Tab value="events">{t('events')}</Tab>
              <Tab value="prompts">{t('prompts')}</Tab>
              <Tab value="factions">{t('factions')}</Tab>
              <Tab value="plotBeats">{t('plotBeats')}</Tab>
              <Tab value="contentPacks">{t('contentPacks')}</Tab>
              <Tab value="settings">{t('settings')}</Tab>
            </TabList>

            <TabPanel value="worlds">
              <AdminSection
                title={t('worlds')}
                fetchItems={listWorlds}
                updateItem={updateWorld}
                columns={[{ key: 'name', label: t('name') }]}
              />
            </TabPanel>
            <TabPanel value="chapters">
              <AdminSection
                title={t('chapters')}
                fetchItems={listChapters}
                updateItem={updateChapter}
                columns={[{ key: 'name', label: t('name') }, { key: 'sequence', label: t('sequence') }]}
              />
            </TabPanel>
            <TabPanel value="locations">
              <AdminSection
                title={t('locations')}
                fetchItems={listLocations}
                updateItem={updateLocation}
                columns={[{ key: 'name', label: t('name') }]}
              />
            </TabPanel>
            <TabPanel value="npcs">
              <AdminSection
                title={t('npcs')}
                fetchItems={listNPCTemplates}
                updateItem={updateNPCTemplate}
                columns={[{ key: 'name', label: t('name') }, { key: 'personality', label: t('personality') }]}
              />
            </TabPanel>
            <TabPanel value="items">
              <AdminSection
                title={t('items')}
                fetchItems={listItemTemplates}
                updateItem={updateItemTemplate}
                columns={[{ key: 'name', label: t('name') }, { key: 'rarity', label: t('rarity') }]}
              />
            </TabPanel>
            <TabPanel value="quests">
              <AdminSection
                title={t('quests')}
                fetchItems={listQuestTemplates}
                updateItem={updateQuestTemplate}
                columns={[{ key: 'name', label: t('name') }, { key: 'quest_type', label: t('type') }]}
              />
            </TabPanel>
            <TabPanel value="events">
              <AdminSection
                title={t('events')}
                fetchItems={listEventTemplates}
                updateItem={updateEventTemplate}
                columns={[{ key: 'name', label: t('name') }, { key: 'trigger_type', label: t('trigger') }]}
              />
            </TabPanel>
            <TabPanel value="prompts">
              <AdminSection
                title={t('prompts')}
                fetchItems={listPromptTemplates}
                updateItem={updatePromptTemplate}
                columns={[{ key: 'name', label: t('name') }, { key: 'purpose', label: t('purpose') }]}
              />
            </TabPanel>
            <TabPanel value="factions">
              <FactionEditor />
            </TabPanel>
            <TabPanel value="plotBeats">
              <PlotBeatEditor />
            </TabPanel>
            <TabPanel value="contentPacks">
              <ContentPackValidationPanel />
            </TabPanel>
            <TabPanel value="settings">
              <SystemSettingsPanel />
            </TabPanel>
          </Tabs>
        </Card>
      </div>
    </div>
  );
}
