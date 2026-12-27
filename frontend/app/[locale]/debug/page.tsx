'use client';

import React, { useState, useCallback } from 'react';
import { useTranslations } from 'next-intl';
import { ProtectedRoute } from '@/components/ui/ProtectedRoute';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { ErrorMessage } from '@/components/ui/ErrorMessage';
import { Tabs, TabList, Tab, TabPanel } from '@/components/ui/Tabs';
import { DebugSessionSelector } from '@/components/debug/DebugSessionSelector';
import { DebugErrorBoundary } from '@/components/debug/DebugErrorBoundary';
import { DebugEmptyState } from '@/components/debug/DebugEmptyState';
import { DebugLoading } from '@/components/debug/DebugLoading';
import { PromptInspector } from '@/components/debug/PromptInspector';
import { TimelineViewer } from '@/components/debug/TimelineViewer';
import { NPCMindInspector } from '@/components/debug/NPCMindInspector';
import { TurnDebugViewer } from '@/components/debug/TurnDebugViewer';
import { ContextBuildAudit } from '@/components/debug/ContextBuildAudit';
import { ValidationAuditViewer } from '@/components/debug/ValidationAuditViewer';
import { AssetDebugViewer } from '@/components/debug/AssetDebugViewer';
import { AssetUsageViewer } from '@/components/debug/AssetUsageViewer';
import { AssetQueueViewer } from '@/components/debug/AssetQueueViewer';
import { ProviderHealthViewer } from '@/components/debug/ProviderHealthViewer';
import { RateLimitViewer } from '@/components/debug/RateLimitViewer';
import { getDebugSessionLogs, getDebugSessionState, getDebugModelCalls, getDebugErrors } from '@/lib/api';
import type { DebugSessionLogsResponse, DebugSessionStateResponse, DebugModelCallsResponse, DebugErrorsResponse } from '@/types/api';

export default function DebugPage() {
  return (
    <ProtectedRoute>
      <DebugContent />
    </ProtectedRoute>
  );
}

function DebugContent() {
  const t = useTranslations('Debug');
  const [sessionId, setSessionId] = useState('');
  const [turnNo, setTurnNo] = useState(1);
  const [validationId, setValidationId] = useState('');
  const [contextBuildId, setContextBuildId] = useState('');
  const [logs, setLogs] = useState<DebugSessionLogsResponse | null>(null);
  const [state, setState] = useState<DebugSessionStateResponse | null>(null);
  const [modelCalls, setModelCalls] = useState<DebugModelCallsResponse | null>(null);
  const [errors, setErrors] = useState<DebugErrorsResponse | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchSessionData = useCallback(async (id: string) => {
    if (!id.trim()) return;
    setIsLoading(true);
    setError(null);
    try {
      const [logsData, stateData] = await Promise.all([
        getDebugSessionLogs(id),
        getDebugSessionState(id),
      ]);
      setLogs(logsData);
      setState(stateData);
      setSessionId(id);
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
  }, [t]);

  const fetchGlobalData = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const [callsData, errorsData] = await Promise.all([
        getDebugModelCalls(),
        getDebugErrors(),
      ]);
      setModelCalls(callsData);
      setErrors(errorsData);
    } catch (err: unknown) {
      const status = (err as { status?: number })?.status;
      if (status === 401 || status === 403) {
        setError(t('adminRequired'));
      } else {
        setError(t('failedToLoadGlobal'));
      }
    } finally {
      setIsLoading(false);
    }
  }, [t]);

  const hasSession = sessionId.trim() !== '';

  return (
    <div className="min-h-[calc(100vh-4rem)] bg-canvas ink-atmosphere">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-10">
        <div className="pb-6 mb-6 border-b border-line">
          <h1 className="font-display text-3xl sm:text-4xl font-bold text-ink tracking-wide">
            {t('dashboard')}
          </h1>
        </div>

        {error && <ErrorMessage message={error} variant="card" className="mb-6" onDismiss={() => setError(null)} />}

        <DebugSessionSelector
          onLoad={fetchSessionData}
          isLoading={isLoading}
          currentSessionId={sessionId}
        />

        <Card className="p-4 mb-6 flex items-center justify-between gap-4">
          <Button variant="outline" size="sm" onClick={fetchGlobalData} disabled={isLoading}>
            {t('loadGlobalData')}
          </Button>
        </Card>

        {isLoading && <div className="py-6 flex justify-center"><DebugLoading /></div>}

        <Card padding="md">
          <Tabs defaultTab="logs">
            <TabList>
              <Tab value="logs">{t('logs')}</Tab>
              <Tab value="state">{t('state')}</Tab>
              <Tab value="timeline">{t('timeline')}</Tab>
              <Tab value="npcMind">{t('npcMind')}</Tab>
              <Tab value="turnDebug">{t('turnDebug')}</Tab>
              <Tab value="validationAudit">{t('validationAudit')}</Tab>
              <Tab value="promptInspector">{t('promptInspector')}</Tab>
              <Tab value="assets">{t('assets')}</Tab>
            </TabList>

            <TabPanel value="logs">
              <DebugErrorBoundary>
                {logs ? (
                  <Card className="p-5 bg-subtle/30">
                    <h3 className="font-display text-lg font-semibold text-ink mb-4">{t('sessionLogs')}</h3>
                    <div className="space-y-2 max-h-[420px] overflow-y-auto pr-1">
                      {logs.logs.map(log => (
                        <div key={log.id} className="text-sm p-3 bg-surface border border-line rounded-xl">
                          <span className="font-mono text-xs text-gold">{log.event_type}</span>
                          <span className="text-ink-muted mx-1.5">:</span>
                          <span className="text-ink-secondary">{log.narrative_text}</span>
                        </div>
                      ))}
                      {logs.logs.length === 0 && <p className="text-ink-muted text-sm">{t('noLogs')}</p>}
                    </div>
                  </Card>
                ) : (
                  <DebugEmptyState message={t('emptyState.noSession')} />
                )}
              </DebugErrorBoundary>
            </TabPanel>

            <TabPanel value="state">
              <DebugErrorBoundary>
                {state ? (
                  <Card className="p-5 bg-subtle/30">
                    <h3 className="font-display text-lg font-semibold text-ink mb-4">{t('sessionState')}</h3>
                    <pre className="text-xs font-mono text-ink bg-surface border border-line p-4 rounded-xl overflow-auto max-h-[420px]">
                      {JSON.stringify(state, null, 2)}
                    </pre>
                  </Card>
                ) : (
                  <DebugEmptyState message={t('emptyState.noSession')} />
                )}
              </DebugErrorBoundary>
            </TabPanel>

            <TabPanel value="timeline">
              <DebugErrorBoundary>
                {hasSession ? (
                  <TimelineViewer sessionId={sessionId} />
                ) : (
                  <DebugEmptyState message={t('emptyState.noSession')} />
                )}
              </DebugErrorBoundary>
            </TabPanel>

            <TabPanel value="npcMind">
              <DebugErrorBoundary>
                {hasSession ? (
                  <NPCMindInspector sessionId={sessionId} />
                ) : (
                  <DebugEmptyState message={t('emptyState.noSession')} />
                )}
              </DebugErrorBoundary>
            </TabPanel>

            <TabPanel value="turnDebug">
              <DebugErrorBoundary>
                {hasSession ? (
                  <div className="space-y-6">
                    <div className="space-y-4">
                      <div className="flex items-center gap-3">
                        <label className="text-sm text-ink-secondary">{t('turnNumber')}</label>
                        <input
                          type="number"
                          min={1}
                          value={turnNo}
                          onChange={(e) => setTurnNo(Math.max(1, parseInt(e.target.value) || 1))}
                          className="w-24 px-3 py-1.5 text-sm border border-line rounded-lg bg-subtle/60 text-ink focus:outline-none focus:ring-2 focus:ring-gold/50"
                        />
                      </div>
                      <TurnDebugViewer sessionId={sessionId} turnNo={turnNo} />
                    </div>
                    <div className="space-y-4">
                      <h3 className="font-display text-lg font-semibold text-ink">{t('contextBuildAudit')}</h3>
                      <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                        <label className="text-sm text-ink-secondary whitespace-nowrap">{t('contextBuildId')}</label>
                        <input
                          type="text"
                          value={contextBuildId}
                          onChange={(e) => setContextBuildId(e.target.value)}
                          placeholder={t('contextBuildIdPlaceholder')}
                          className="flex-1 px-3 py-1.5 text-sm border border-line rounded-lg bg-subtle/60 text-ink placeholder:text-ink-muted focus:outline-none focus:ring-2 focus:ring-gold/50"
                        />
                      </div>
                      {contextBuildId ? (
                        <ContextBuildAudit sessionId={sessionId} buildId={contextBuildId} />
                      ) : (
                        <DebugEmptyState message={t('emptyState.noContextBuildId')} />
                      )}
                    </div>
                  </div>
                ) : (
                  <DebugEmptyState message={t('emptyState.noSession')} />
                )}
              </DebugErrorBoundary>
            </TabPanel>

            <TabPanel value="validationAudit">
              <DebugErrorBoundary>
                {hasSession ? (
                  <div className="space-y-4">
                    <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                      <label className="text-sm text-ink-secondary whitespace-nowrap">{t('validationId')}</label>
                      <input
                        type="text"
                        value={validationId}
                        onChange={(e) => setValidationId(e.target.value)}
                        placeholder={t('validationIdPlaceholder')}
                        className="flex-1 px-3 py-1.5 text-sm border border-line rounded-lg bg-subtle/60 text-ink placeholder:text-ink-muted focus:outline-none focus:ring-2 focus:ring-gold/50"
                      />
                    </div>
                    {validationId ? (
                      <ValidationAuditViewer sessionId={sessionId} validationId={validationId} />
                    ) : (
                      <DebugEmptyState message={t('emptyState.noValidationId')} />
                    )}
                  </div>
                ) : (
                  <DebugEmptyState message={t('emptyState.noSession')} />
                )}
              </DebugErrorBoundary>
            </TabPanel>

            <TabPanel value="promptInspector">
              <DebugErrorBoundary>
                {hasSession ? (
                  <PromptInspector sessionId={sessionId} />
                ) : (
                  <DebugEmptyState message={t('emptyState.noSession')} />
                )}
              </DebugErrorBoundary>
            </TabPanel>

            <TabPanel value="assets">
              <DebugErrorBoundary>
                <div className="space-y-6">
                  <div>
                    <h3 className="font-display text-lg font-semibold mb-3 text-ink">{t('queueSection')}</h3>
                    <AssetQueueViewer />
                  </div>
                  <div>
                    <h3 className="font-display text-lg font-semibold mb-3 text-ink">{t('usageSection')}</h3>
                    <AssetUsageViewer sessionId={sessionId} />
                  </div>
                  <div>
                    <h3 className="font-display text-lg font-semibold mb-3 text-ink">{t('providerHealthSection')}</h3>
                    <ProviderHealthViewer />
                  </div>
                  <div>
                    <h3 className="font-display text-lg font-semibold mb-3 text-ink">{t('rateLimitSection')}</h3>
                    <RateLimitViewer />
                  </div>
                  {hasSession && (
                    <div>
                      <h3 className="font-display text-lg font-semibold mb-3 text-ink">{t('assetJobsSection')}</h3>
                      <AssetDebugViewer sessionId={sessionId} />
                    </div>
                  )}
                </div>
              </DebugErrorBoundary>
            </TabPanel>
          </Tabs>
        </Card>

        {modelCalls && (
          <Card className="p-6 mt-6">
            <h3 className="font-display text-lg font-semibold text-ink mb-2">{t('modelCalls')}</h3>
            <p className="text-xs font-mono text-gold mb-4">{t('totalCost', { cost: modelCalls.total_cost.toFixed(4) })}</p>
            <div className="space-y-2 max-h-[300px] overflow-y-auto pr-1">
              {modelCalls.calls.map(call => (
                <div key={call.id} className="text-sm p-3 bg-subtle/50 border border-line rounded-xl flex flex-wrap justify-between gap-2">
                  <p className="font-mono text-xs text-ink">{call.model_name} · {call.latency_ms}ms</p>
                  <p className="font-mono text-xs text-ink-muted">Tokens: {call.input_tokens}+{call.output_tokens}</p>
                </div>
              ))}
            </div>
          </Card>
        )}

        {errors && (
          <Card className="p-6 mt-6">
            <h3 className="font-display text-lg font-semibold text-ink mb-4">{t('recentErrors')}</h3>
            <div className="space-y-2 max-h-[300px] overflow-y-auto pr-1">
              {errors.errors.map((err, index) => (
                <div key={index} className="text-sm p-3 bg-cinnabar/10 border border-cinnabar/25 rounded-xl">
                  <p className="font-medium font-mono text-xs text-cinnabar">{err.error_type}</p>
                  <p className="text-ink-secondary mt-1">{err.message}</p>
                </div>
              ))}
              {errors.errors.length === 0 && <p className="text-ink-muted text-sm">{t('noErrors')}</p>}
            </div>
          </Card>
        )}
      </div>
    </div>
  );
}
