'use client';

import React from 'react';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { FactionEditor } from '@/components/admin/FactionEditor';
import { Card } from '@/components/ui/Card';

export default function FactionsPage() {
  return (
    <ProtectedRoute>
      <div className="min-h-[calc(100vh-4rem)] bg-canvas ink-atmosphere">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-10">
          <Card padding="lg">
            <FactionEditor />
          </Card>
        </div>
      </div>
    </ProtectedRoute>
  );
}
