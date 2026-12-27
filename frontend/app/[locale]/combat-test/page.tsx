'use client';

import { useState } from 'react';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { CombatPanel } from '@/components/game/CombatPanel';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Input } from '@/components/ui/Input';

export default function CombatTestPage() {
  return (
    <ProtectedRoute>
      <CombatTestContent />
    </ProtectedRoute>
  );
}

function CombatTestContent() {
  const [combatId, setCombatId] = useState<string>('test-combat-001');
  const [showCombat, setShowCombat] = useState(false);

  const handleCombatEnd = () => {
    setShowCombat(false);
  };

  return (
    <div className="min-h-[calc(100vh-4rem)] bg-canvas ink-atmosphere">
      <div className="max-w-4xl mx-auto px-4 py-10">
        <h1 className="font-display text-3xl font-bold text-ink tracking-wide mb-6">
          Combat UI Test
        </h1>

        {!showCombat ? (
          <Card variant="elevated" padding="lg">
            <p className="text-ink-secondary mb-5 text-sm leading-relaxed">
              This page demonstrates the CombatPanel component. Enter a combat ID or use the default.
            </p>
            <div className="flex flex-col sm:flex-row gap-3">
              <Input
                type="text"
                value={combatId}
                onChange={(e) => setCombatId(e.target.value)}
                placeholder="Combat ID"
                className="flex-1"
              />
              <Button onClick={() => setShowCombat(true)}>
                Load Combat
              </Button>
            </div>
          </Card>
        ) : (
          <div className="space-y-4">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setShowCombat(false)}
            >
              Back to Test Menu
            </Button>
            <CombatPanel
              combatId={combatId}
              onCombatEnd={handleCombatEnd}
            />
          </div>
        )}
      </div>
    </div>
  );
}
