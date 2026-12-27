'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { useRouter } from '@/i18n/navigation';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Modal } from '@/components/ui/Modal';
import { SaveSlotList } from '@/components/saves/SaveSlotList';
import { CreateSaveForm } from '@/components/saves/CreateSaveForm';
import { listSaveSlots, createSaveSlot, deleteSaveSlot } from '@/lib/api';
import type { SaveSlot } from '@/types/api';

export default function SavesPage() {
  return (
    <ProtectedRoute>
      <SavesContent />
    </ProtectedRoute>
  );
}

function SavesContent() {
  const router = useRouter();
  const t = useTranslations('Saves');
  const [saves, setSaves] = useState<SaveSlot[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<SaveSlot | null>(null);

  const fetchSaves = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await listSaveSlots();
      setSaves(data);
    } catch {
      setError(t('failedToLoad'));
    } finally {
      setIsLoading(false);
    }
  }, [t]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchSaves();
  }, [fetchSaves]);

  const handleCreateSave = async (name: string, slotNumber: number) => {
    const save = await createSaveSlot({ slot_number: slotNumber, name });
    setSaves((prev) => [...prev, { ...save, session_count: 0 }]);
    setShowCreateForm(false);
  };

  const handleDeleteSave = async () => {
    if (!deleteTarget) return;
    try {
      await deleteSaveSlot(deleteTarget.id);
      setSaves((prev) => prev.filter((s) => s.id !== deleteTarget.id));
      setDeleteTarget(null);
    } catch {
      setError(t('failedToDelete'));
    }
  };

  const handleSelectSave = (save: SaveSlot) => {
    router.push(`/saves/${save.id}`);
  };

  const usedSlotNumbers = saves.map((s) => s.slot_number);

  return (
    <div className="min-h-[calc(100vh-4rem)] bg-canvas ink-atmosphere">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-10">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between pb-6 mb-8 border-b border-line">
          <div>
            <h1 className="font-display text-3xl sm:text-4xl font-bold text-ink tracking-wide">
              {t('yourSaves')}
            </h1>
            <p className="mt-2 text-sm sm:text-base text-ink-secondary">
              {t('manageSaves')}
            </p>
          </div>
          <Button onClick={() => setShowCreateForm(true)}>
            {t('newSave')}
          </Button>
        </div>

        {showCreateForm && (
          <Card variant="elevated" padding="lg" className="mb-8">
            <h2 className="font-display text-xl font-semibold text-ink mb-4">
              {t('createNewSave')}
            </h2>
            <CreateSaveForm
              onSubmit={handleCreateSave}
              onCancel={() => setShowCreateForm(false)}
              usedSlotNumbers={usedSlotNumbers}
            />
          </Card>
        )}

        <SaveSlotList
          saves={saves}
          isLoading={isLoading}
          error={error}
          onSelect={handleSelectSave}
          onDelete={setDeleteTarget}
          onRetry={fetchSaves}
        />

        <Modal
          isOpen={!!deleteTarget}
          onClose={() => setDeleteTarget(null)}
          title={t('deleteSave')}
        >
          <p className="text-ink-secondary mb-6 leading-relaxed">
            {t('deleteConfirmation', {
              name: deleteTarget?.name || t('saveSlot', { slotNumber: deleteTarget?.slot_number || 0 }),
            })}
          </p>
          <div className="flex flex-col-reverse sm:flex-row gap-3 sm:justify-end">
            <Button variant="ghost" onClick={() => setDeleteTarget(null)} className="w-full sm:w-auto">
              {t('cancel')}
            </Button>
            <Button variant="danger" onClick={handleDeleteSave} className="w-full sm:w-auto">
              {t('delete')}
            </Button>
          </div>
        </Modal>
      </div>
    </div>
  );
}
