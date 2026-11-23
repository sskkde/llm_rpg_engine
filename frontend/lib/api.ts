import type {
  TokenResponse, UserRegisterRequest, UserLoginRequest, User,
  SaveSlot, SaveSlotDetail, SaveSlotCreateRequest, SaveSlotUpdateRequest, ManualSaveRequest, ManualSaveResponse,
  GameSession, SessionSnapshot, LoadSessionResponse, AdventureLogEntry,
  TurnRequest, TurnResponse,
  PublicContentCatalog, InstantiateContentVersionRequest, InstantiateContentVersionResponse,
  SessionActionAffordances, StructuredPlayerAction,
  SSEEventData,
  WorldState, WorldSummary, Chapter, Location, NPC, Quest,
  StartCombatRequest, StartCombatResponse, CombatSession, CombatActionRequest, SubmitActionResponse,
  EndCombatResponse, CombatEventsResponse,
  AdminWorld, AdminWorldDetail, AdminChapter, AdminLocation, AdminNPCTemplate,
  AdminItemTemplate, AdminQuestTemplate, AdminEventTemplate, AdminPromptTemplate,
  DebugSessionLogsResponse, DebugSessionStateResponse, DebugModelCallsResponse, DebugErrorsResponse,
  SystemSettings, SystemSettingsUpdateRequest,
  ReplayResultResponse, SnapshotResponse, ReplayReportResponse, ReplayPerspective,
  PromptInspectorResponse,
  TimelineResponse, TurnTimelineDetail, SessionNPCsResponse, NPCMindResponse,
  TurnDebugResponse, ContextBuildAuditResponse, ValidationResultAuditResponse,
  AssetResponse, AssetJobResponse, PortraitGenerateRequest, SceneGenerateRequest, BGMGenerateRequest,
  PortraitJobRequest, SceneJobRequest, BGMJobRequest,
  UsageLogResponse, CostSummaryResponse, ProviderCapabilityResponse, ProviderHealthResponse, RateLimitEventResponse,
  PrewarmPortraitsResponse, PrewarmStatusResponse,
  PlayerLocation, RawPlayerLocation, PlayerRelationship, RelationshipListResponse, RelationshipSummary, PlayerQuestSummary, PlayerQuestDetail,
  RawQuestDetail, PlayerInventoryItem, InventoryStats,
  StageRoutingResponse,
} from '@/types/api';

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? '';

class APIError extends Error {
  constructor(public status: number, public detail: string) {
    super(detail);
    this.name = 'APIError';
  }
}

async function fetchWithAuth<T>(
  url: string,
  options: RequestInit = {}
): Promise<T> {
  const token = localStorage.getItem('access_token');
  
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  };
  
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  
  const response = await fetch(`${API_BASE_URL}${url}`, {
    ...options,
    headers,
  });
  
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Unknown error' }));
    throw new APIError(response.status, error.detail || 'Request failed');
  }
  
  if (response.status === 204) {
    return undefined as T;
  }
  
  return response.json();
}

// =============================================================================
// Authentication
// =============================================================================

export async function registerUser(data: UserRegisterRequest): Promise<TokenResponse> {
  return fetchWithAuth<TokenResponse>('/auth/register', {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export async function loginUser(data: UserLoginRequest): Promise<TokenResponse> {
  return fetchWithAuth<TokenResponse>('/auth/login', {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export async function getCurrentUser(): Promise<User> {
  return fetchWithAuth<User>('/auth/me');
}

// =============================================================================
// Save Slots
// =============================================================================

export async function createSaveSlot(data: SaveSlotCreateRequest): Promise<SaveSlot> {
  return fetchWithAuth<SaveSlot>('/saves', {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export async function listSaveSlots(): Promise<SaveSlot[]> {
  return fetchWithAuth<SaveSlot[]>('/saves');
}

export async function getSaveSlot(slotId: string): Promise<SaveSlotDetail> {
  return fetchWithAuth<SaveSlotDetail>(`/saves/${slotId}`);
}

export async function updateSaveSlot(slotId: string, data: SaveSlotUpdateRequest): Promise<SaveSlot> {
  return fetchWithAuth<SaveSlot>(`/saves/${slotId}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  });
}

export async function deleteSaveSlot(slotId: string): Promise<void> {
  return fetchWithAuth<void>(`/saves/${slotId}`, {
    method: 'DELETE',
  });
}

export async function manualSave(data: ManualSaveRequest): Promise<ManualSaveResponse> {
  return fetchWithAuth<ManualSaveResponse>('/saves/manual-save', {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

// =============================================================================
// Sessions
// =============================================================================

export async function listSessions(): Promise<GameSession[]> {
  return fetchWithAuth<GameSession[]>('/sessions');
}

export async function getSessionSnapshot(sessionId: string): Promise<SessionSnapshot> {
  return fetchWithAuth<SessionSnapshot>(`/sessions/${sessionId}/snapshot`);
}

export async function loadSession(sessionId: string): Promise<LoadSessionResponse> {
  return fetchWithAuth<LoadSessionResponse>(`/sessions/${sessionId}/load`, {
    method: 'POST',
  });
}

export async function getAdventureLog(sessionId: string): Promise<AdventureLogEntry[]> {
  return fetchWithAuth<AdventureLogEntry[]>(`/sessions/${sessionId}/adventure-log`);
}

export async function getSessionActionAffordances(sessionId: string): Promise<SessionActionAffordances> {
  return fetchWithAuth<SessionActionAffordances>(`/sessions/${encodeURIComponent(sessionId)}/action-affordances`);
}

export async function getPlayerQuests(sessionId: string, status?: string): Promise<PlayerQuestSummary[]> {
  const params = status ? `?status=${encodeURIComponent(status)}` : '';
  return fetchWithAuth<PlayerQuestSummary[]>(`/player/sessions/${sessionId}/quests${params}`);
}

export async function getPlayerQuestDetail(sessionId: string, questId: string): Promise<PlayerQuestDetail> {
  const raw = await fetchWithAuth<RawQuestDetail>(`/player/sessions/${sessionId}/quests/${questId}`);
  return {
    quest_id: raw.quest_id,
    title: raw.title,
    description: raw.description,
    stage: raw.stage,
    status: raw.status,
    objectives: raw.objectives,
    started_at: raw.last_updated_at,
  };
}

function normalizeDangerLevel(value: number): 'safe' | 'dangerous' | 'lethal' {
  if (value <= 0.3) return 'safe';
  if (value <= 0.7) return 'dangerous';
  return 'lethal';
}

export async function getPlayerLocations(sessionId: string, accessible?: boolean): Promise<PlayerLocation[]> {
  const params = accessible !== undefined ? `?accessible=${accessible}` : '';
  const raw = await fetchWithAuth<RawPlayerLocation[]>(`/player/sessions/${sessionId}/locations${params}`);
  return raw.map(loc => ({
    ...loc,
    danger_level: normalizeDangerLevel(loc.danger_level),
  }));
}

export interface TurnStatusResponse {
  session_id: string;
  idempotency_key: string;
  status: 'pending' | 'committed' | 'aborted' | 'expired' | 'unknown';
  transaction_id?: string | null;
  turn_no?: number | null;
  request_fingerprint?: string | null;
  fact_deadline_at?: string | null;
  /** Model actually persisted for a committed turn; null until one is recorded. */
  model?: string | null;
  result?: Partial<TurnResponse> | null;
}

export interface LatestTurnStatusResponse {
  session_id: string;
  status: 'none' | 'pending' | 'committed';
  idempotency_key?: string | null;
  transaction_id?: string | null;
  turn_no?: number | null;
  request_fingerprint?: string | null;
  fact_deadline_at?: string | null;
  /** Model actually persisted for a committed turn; null until one is recorded. */
  model?: string | null;
  result?: Partial<TurnResponse> | null;
}

/** Owner-only, read-only lookup of the persisted receipt for one request key. */
export async function getTurnStatus(sessionId: string, idempotencyKey: string): Promise<TurnStatusResponse> {
  return fetchWithAuth<TurnStatusResponse>(
    `/game/sessions/${encodeURIComponent(sessionId)}/turn-status?idempotency_key=${encodeURIComponent(idempotencyKey)}`
  );
}

/**
 * Owner-only, read-only lookup of the newest pending/unacknowledged receipt.
 * The acknowledged key suppresses only a complete receipt already rendered.
 */
export async function getLatestTurnStatus(
  sessionId: string,
  acknowledgedKey?: string | null,
): Promise<LatestTurnStatusResponse> {
  const query = acknowledgedKey
    ? `?acknowledged_key=${encodeURIComponent(acknowledgedKey)}`
    : '';
  return fetchWithAuth<LatestTurnStatusResponse>(
    `/game/sessions/${encodeURIComponent(sessionId)}/latest-turn-status${query}`
  );
}

/** Public metadata allowlist for published content_v1 versions. */
export async function getPublicContentCatalog(): Promise<PublicContentCatalog> {
  return fetchWithAuth<PublicContentCatalog>('/sessions/content-catalog');
}

/** Create a player-owned instance from one explicitly selected published version. */
export async function instantiateContentV1Version(
  data: InstantiateContentVersionRequest,
): Promise<InstantiateContentVersionResponse> {
  return fetchWithAuth<InstantiateContentVersionResponse>('/sessions/instantiate', {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export async function getPlayerCurrentLocation(sessionId: string): Promise<PlayerLocation> {
  const raw = await fetchWithAuth<RawPlayerLocation>(`/player/sessions/${sessionId}/locations/current`);
  return { ...raw, danger_level: normalizeDangerLevel(raw.danger_level) };
}

export async function getPlayerLocationDetail(sessionId: string, locationId: string): Promise<PlayerLocation> {
  const raw = await fetchWithAuth<RawPlayerLocation>(`/player/sessions/${sessionId}/locations/${locationId}`);
  return { ...raw, danger_level: normalizeDangerLevel(raw.danger_level) };
}

type RelationshipSort = 'trust' | 'respect' | 'fear' | 'last_interaction';

export async function getPlayerRelationships(sessionId: string, sortBy?: RelationshipSort): Promise<PlayerRelationship[]> {
  const params = sortBy ? `?sort=${encodeURIComponent(sortBy)}` : '';
  const response = await fetchWithAuth<RelationshipListResponse>(`/player/sessions/${sessionId}/relationships${params}`);
  return response.relationships;
}

export async function getPlayerRelationshipsSummary(sessionId: string): Promise<RelationshipSummary> {
  return fetchWithAuth<RelationshipSummary>(`/player/sessions/${sessionId}/relationships/summary`);
}

// =============================================================================
// Game
// =============================================================================

export async function executeTurn(sessionId: string, data: TurnRequest): Promise<TurnResponse> {
  return fetchWithAuth<TurnResponse>(`/game/sessions/${sessionId}/turn`, {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

// =============================================================================
// Streaming
// =============================================================================

export interface TurnStreamHandle {
  abort(): void;
  events: AsyncIterable<SSEEventData>;
}

async function* parseSSEStream(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  decoder: TextDecoder,
): AsyncGenerator<SSEEventData> {
  let buffer = '';

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      const chunks = buffer.split('\n\n');
      buffer = chunks.pop() || '';

      for (const chunk of chunks) {
        if (!chunk.trim()) continue;

        let eventType = '';
        const dataLines: string[] = [];

        for (const line of chunk.split('\n')) {
          if (line.startsWith('event: ')) {
            eventType = line.slice(7).trim();
          } else if (line.startsWith('data: ')) {
            dataLines.push(line.slice(6));
          }
        }

        if (eventType && dataLines.length > 0) {
          try {
            const data = JSON.parse(dataLines.join('\n'));
            yield { event: eventType, ...data } as SSEEventData;
          } catch (err) {
            console.warn('Failed to parse SSE event', err);
          }
        }
      }
    }

    if (buffer.trim()) {
      let eventType = '';
      const dataLines: string[] = [];

      for (const line of buffer.split('\n')) {
        if (line.startsWith('event: ')) {
          eventType = line.slice(7).trim();
        } else if (line.startsWith('data: ')) {
          dataLines.push(line.slice(6));
        }
      }

      if (eventType && dataLines.length > 0) {
        try {
          const data = JSON.parse(dataLines.join('\n'));
          yield { event: eventType, ...data } as SSEEventData;
        } catch (err) {
          console.warn('Failed to parse buffered SSE event', err);
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export function createTurnStream(
  sessionId: string,
  action: string,
  useMock: boolean = false,
  idempotencyKey?: string,
  structuredAction?: StructuredPlayerAction,
): TurnStreamHandle {
  const controller = new AbortController();
  const endpoint = useMock
    ? `/streaming/sessions/${sessionId}/turn/mock`
    : `/streaming/sessions/${sessionId}/turn`;

  const token = localStorage.getItem('access_token');
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  const body: Record<string, unknown> = { action };
  if (idempotencyKey) {
    body.idempotency_key = idempotencyKey;
  }
  if (structuredAction) {
    body.structured_action = structuredAction;
  }

  const responsePromise = fetch(`${API_BASE_URL}${endpoint}`, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
    signal: controller.signal,
  });

  const events: AsyncIterable<SSEEventData> = {
    async *[Symbol.asyncIterator]() {
      let response: Response;
      try {
        response = await responsePromise;
      } catch (err) {
        if ((err as Error).name === 'AbortError') return;
        throw err;
      }

      if (!response.ok) {
        const error = await response
          .json()
          .catch(() => ({ detail: 'Stream request failed' }));
        throw new APIError(
          response.status,
          error.detail || 'Stream request failed',
        );
      }

      const reader = response.body!.getReader();
      const decoder = new TextDecoder();
      yield* parseSSEStream(reader, decoder);
    },
  };

  return {
    abort: () => controller.abort(),
    events,
  };
}

// =============================================================================
// World
// =============================================================================

export async function getWorldState(): Promise<WorldState> {
  return fetchWithAuth<WorldState>('/world/state');
}

export async function getWorldSummary(): Promise<WorldSummary> {
  return fetchWithAuth<WorldSummary>('/world/summary');
}

export async function getChapter(chapterId: string): Promise<Chapter> {
  return fetchWithAuth<Chapter>(`/world/chapters/${chapterId}`);
}

export async function getLocation(locationId: string): Promise<Location> {
  return fetchWithAuth<Location>(`/world/locations/${locationId}`);
}

export async function getNPC(npcId: string): Promise<NPC> {
  return fetchWithAuth<NPC>(`/world/npcs/${npcId}`);
}

export async function getQuest(questId: string): Promise<Quest> {
  return fetchWithAuth<Quest>(`/world/quests/${questId}`);
}

// =============================================================================
// Combat
// =============================================================================

export async function startCombat(data: StartCombatRequest): Promise<StartCombatResponse> {
  return fetchWithAuth<StartCombatResponse>('/combat/start', {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export async function getCombat(combatId: string): Promise<CombatSession> {
  return fetchWithAuth<CombatSession>(`/combat/${combatId}`);
}

export async function submitCombatAction(
  combatId: string, 
  data: CombatActionRequest
): Promise<SubmitActionResponse> {
  return fetchWithAuth<SubmitActionResponse>(`/combat/${combatId}/turn`, {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export async function endCombat(combatId: string): Promise<EndCombatResponse> {
  return fetchWithAuth<EndCombatResponse>(`/combat/${combatId}/end`, {
    method: 'POST',
  });
}

export async function getCombatEvents(combatId: string): Promise<CombatEventsResponse> {
  return fetchWithAuth<CombatEventsResponse>(`/combat/${combatId}/events`);
}

// =============================================================================
// Admin
// =============================================================================

export async function listWorlds(): Promise<AdminWorld[]> {
  return fetchWithAuth<AdminWorld[]>('/admin/worlds');
}

export async function getWorldDetail(worldId: string): Promise<AdminWorldDetail> {
  return fetchWithAuth<AdminWorldDetail>(`/admin/worlds/${worldId}`);
}

export async function updateWorld(worldId: string, data: Partial<AdminWorldDetail>): Promise<AdminWorldDetail> {
  return fetchWithAuth<AdminWorldDetail>(`/admin/worlds/${worldId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

export async function listChapters(): Promise<AdminChapter[]> {
  return fetchWithAuth<AdminChapter[]>('/admin/chapters');
}

export async function getChapterDetail(chapterId: string): Promise<AdminChapter> {
  return fetchWithAuth<AdminChapter>(`/admin/chapters/${chapterId}`);
}

export async function updateChapter(chapterId: string, data: Partial<AdminChapter>): Promise<AdminChapter> {
  return fetchWithAuth<AdminChapter>(`/admin/chapters/${chapterId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

export async function listLocations(): Promise<AdminLocation[]> {
  return fetchWithAuth<AdminLocation[]>('/admin/locations');
}

export async function getLocationDetail(locationId: string): Promise<AdminLocation> {
  return fetchWithAuth<AdminLocation>(`/admin/locations/${locationId}`);
}

export async function updateLocation(locationId: string, data: Partial<AdminLocation>): Promise<AdminLocation> {
  return fetchWithAuth<AdminLocation>(`/admin/locations/${locationId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

export async function listNPCTemplates(): Promise<AdminNPCTemplate[]> {
  return fetchWithAuth<AdminNPCTemplate[]>('/admin/npc-templates');
}

export async function getNPCTemplateDetail(npcId: string): Promise<AdminNPCTemplate> {
  return fetchWithAuth<AdminNPCTemplate>(`/admin/npc-templates/${npcId}`);
}

export async function updateNPCTemplate(npcId: string, data: Partial<AdminNPCTemplate>): Promise<AdminNPCTemplate> {
  return fetchWithAuth<AdminNPCTemplate>(`/admin/npc-templates/${npcId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

export async function listItemTemplates(): Promise<AdminItemTemplate[]> {
  return fetchWithAuth<AdminItemTemplate[]>('/admin/item-templates');
}

export async function getItemTemplateDetail(itemId: string): Promise<AdminItemTemplate> {
  return fetchWithAuth<AdminItemTemplate>(`/admin/item-templates/${itemId}`);
}

export async function updateItemTemplate(itemId: string, data: Partial<AdminItemTemplate>): Promise<AdminItemTemplate> {
  return fetchWithAuth<AdminItemTemplate>(`/admin/item-templates/${itemId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

export async function listQuestTemplates(): Promise<AdminQuestTemplate[]> {
  return fetchWithAuth<AdminQuestTemplate[]>('/admin/quest-templates');
}

export async function getQuestTemplateDetail(questId: string): Promise<AdminQuestTemplate> {
  return fetchWithAuth<AdminQuestTemplate>(`/admin/quest-templates/${questId}`);
}

export async function updateQuestTemplate(questId: string, data: Partial<AdminQuestTemplate>): Promise<AdminQuestTemplate> {
  return fetchWithAuth<AdminQuestTemplate>(`/admin/quest-templates/${questId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

export async function listEventTemplates(): Promise<AdminEventTemplate[]> {
  return fetchWithAuth<AdminEventTemplate[]>('/admin/event-templates');
}

export async function getEventTemplateDetail(eventId: string): Promise<AdminEventTemplate> {
  return fetchWithAuth<AdminEventTemplate>(`/admin/event-templates/${eventId}`);
}

export async function updateEventTemplate(eventId: string, data: Partial<AdminEventTemplate>): Promise<AdminEventTemplate> {
  return fetchWithAuth<AdminEventTemplate>(`/admin/event-templates/${eventId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

export async function listPromptTemplates(): Promise<AdminPromptTemplate[]> {
  return fetchWithAuth<AdminPromptTemplate[]>('/admin/prompt-templates');
}

export async function getPromptTemplateDetail(templateId: string): Promise<AdminPromptTemplate> {
  return fetchWithAuth<AdminPromptTemplate>(`/admin/prompt-templates/${templateId}`);
}

export async function updatePromptTemplate(templateId: string, data: Partial<AdminPromptTemplate>): Promise<AdminPromptTemplate> {
  return fetchWithAuth<AdminPromptTemplate>(`/admin/prompt-templates/${templateId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

// =============================================================================
// System Settings
// =============================================================================

export async function getSystemSettings(): Promise<SystemSettings> {
  return fetchWithAuth<SystemSettings>('/admin/system-settings');
}

export async function updateSystemSettings(data: SystemSettingsUpdateRequest): Promise<SystemSettings> {
  return fetchWithAuth<SystemSettings>('/admin/system-settings', {
    method: 'PATCH',
    body: JSON.stringify(data),
  });
}

// =============================================================================
// Debug
// =============================================================================

export async function getDebugSessionLogs(sessionId: string): Promise<DebugSessionLogsResponse> {
  return fetchWithAuth<DebugSessionLogsResponse>(`/debug/sessions/${sessionId}/logs`);
}

export async function getDebugSessionState(sessionId: string): Promise<DebugSessionStateResponse> {
  return fetchWithAuth<DebugSessionStateResponse>(`/debug/sessions/${sessionId}/state`);
}

export async function getDebugModelCalls(): Promise<DebugModelCallsResponse> {
  return fetchWithAuth<DebugModelCallsResponse>('/debug/model-calls');
}

export async function getDebugErrors(): Promise<DebugErrorsResponse> {
  return fetchWithAuth<DebugErrorsResponse>('/debug/errors');
}

// =============================================================================
// Debug Response Adapters
// =============================================================================

export function normalizeDebugSessionLogs(response: DebugSessionLogsResponse): DebugSessionLogsResponse {
  return response;
}

export function normalizeDebugModelCalls(response: DebugModelCallsResponse): DebugModelCallsResponse {
  return response;
}

export function normalizeDebugErrors(response: DebugErrorsResponse): DebugErrorsResponse {
  return response;
}

export async function getPromptInspector(
  sessionId: string,
  startTurn?: number,
  endTurn?: number,
  promptType?: string,
): Promise<PromptInspectorResponse> {
  const params = new URLSearchParams();
  if (startTurn !== undefined) params.append('start_turn', String(startTurn));
  if (endTurn !== undefined) params.append('end_turn', String(endTurn));
  if (promptType) params.append('prompt_type', promptType);

  const queryString = params.toString();
  const url = `/debug/sessions/${sessionId}/prompt-inspector${queryString ? `?${queryString}` : ''}`;

  return fetchWithAuth<PromptInspectorResponse>(url);
}

// =============================================================================
// Replay
// =============================================================================

export interface ReplayRequest {
  start_turn: number;
  end_turn: number;
  perspective: ReplayPerspective;
  snapshot_id?: string;
}

export async function replaySession(
  sessionId: string,
  params: ReplayRequest
): Promise<ReplayResultResponse> {
  const queryParams = new URLSearchParams({
    start_turn: params.start_turn.toString(),
    end_turn: params.end_turn.toString(),
    perspective: params.perspective,
  });
  if (params.snapshot_id) {
    queryParams.append('snapshot_id', params.snapshot_id);
  }
  return fetchWithAuth<ReplayResultResponse>(
    `/debug/sessions/${sessionId}/replay?${queryParams.toString()}`,
    { method: 'POST' }
  );
}

export interface CreateSnapshotRequest {
  turn_no: number;
}

export async function createSnapshot(
  sessionId: string,
  data: CreateSnapshotRequest
): Promise<SnapshotResponse> {
  const queryParams = new URLSearchParams({
    turn_no: data.turn_no.toString(),
  });
  return fetchWithAuth<SnapshotResponse>(
    `/debug/sessions/${sessionId}/snapshots?${queryParams.toString()}`,
    { method: 'POST' }
  );
}

export interface ReplayReportRequest {
  start_turn: number;
  end_turn: number;
  perspective: ReplayPerspective;
  snapshot_id?: string;
}

export async function getReplayReport(
  sessionId: string,
  params: ReplayReportRequest
): Promise<ReplayReportResponse> {
  const queryParams = new URLSearchParams({
    start_turn: params.start_turn.toString(),
    end_turn: params.end_turn.toString(),
    perspective: params.perspective,
  });
  if (params.snapshot_id) {
    queryParams.append('snapshot_id', params.snapshot_id);
  }
  return fetchWithAuth<ReplayReportResponse>(
    `/debug/sessions/${sessionId}/replay-report?${queryParams.toString()}`,
    { method: 'POST' }
  );
}

export async function getSessionTimeline(
  sessionId: string,
  startTurn?: number,
  endTurn?: number,
  limit?: number,
  offset?: number,
): Promise<TimelineResponse> {
  const params = new URLSearchParams();
  if (startTurn !== undefined) params.append('start_turn', String(startTurn));
  if (endTurn !== undefined) params.append('end_turn', String(endTurn));
  if (limit !== undefined) params.append('limit', String(limit));
  if (offset !== undefined) params.append('offset', String(offset));
  const query = params.toString();
  return fetchWithAuth<TimelineResponse>(
    `/debug/sessions/${sessionId}/timeline${query ? `?${query}` : ''}`,
  );
}

export async function getTurnTimeline(sessionId: string, turnNo: number): Promise<TurnTimelineDetail> {
  return fetchWithAuth<TurnTimelineDetail>(`/debug/sessions/${sessionId}/timeline/${turnNo}`);
}

export async function listSessionNpcs(sessionId: string): Promise<SessionNPCsResponse> {
  return fetchWithAuth<SessionNPCsResponse>(`/debug/sessions/${sessionId}/npcs`);
}

export async function getNpcMind(sessionId: string, npcId: string): Promise<NPCMindResponse> {
  return fetchWithAuth<NPCMindResponse>(`/debug/sessions/${sessionId}/npcs/${npcId}/mind`);
}

export async function getTurnDebug(sessionId: string, turnNo: number): Promise<TurnDebugResponse> {
  return fetchWithAuth<TurnDebugResponse>(`/debug/sessions/${sessionId}/turns/${turnNo}`);
}

export async function getContextBuildAudit(sessionId: string, buildId: string): Promise<ContextBuildAuditResponse> {
  return fetchWithAuth<ContextBuildAuditResponse>(`/debug/sessions/${sessionId}/context-builds/${buildId}`);
}

export async function getValidationAudit(sessionId: string, validationId: string): Promise<ValidationResultAuditResponse> {
  return fetchWithAuth<ValidationResultAuditResponse>(`/debug/sessions/${sessionId}/validations/${validationId}`);
}

export async function getStageRoutingResolved(): Promise<StageRoutingResponse> {
  return fetchWithAuth<StageRoutingResponse>('/debug/llm/stage-routing/resolved');
}

// ── Media / Asset API ──────────────────────────────────────

export async function generatePortrait(request: PortraitGenerateRequest): Promise<AssetResponse> {
  return fetchWithAuth<AssetResponse>('/media/portraits/generate', {
    method: 'POST',
    body: JSON.stringify(request),
  });
}

export async function generateSceneAsset(request: SceneGenerateRequest): Promise<AssetResponse> {
  return fetchWithAuth<AssetResponse>('/media/scenes/generate', {
    method: 'POST',
    body: JSON.stringify(request),
  });
}

export async function generateBGM(request: BGMGenerateRequest): Promise<AssetResponse> {
  return fetchWithAuth<AssetResponse>('/media/bgm/generate', {
    method: 'POST',
    body: JSON.stringify(request),
  });
}

export async function getAsset(assetId: string): Promise<AssetResponse> {
  return fetchWithAuth<AssetResponse>(`/media/assets/${assetId}`);
}

export async function listSessionAssets(sessionId: string, assetType?: string): Promise<AssetResponse[]> {
  const params = assetType ? `?asset_type=${encodeURIComponent(assetType)}` : '';
  return fetchWithAuth<AssetResponse[]>(`/media/sessions/${sessionId}/assets${params}`);
}

export async function createPortraitJob(request: PortraitJobRequest): Promise<AssetResponse | AssetJobResponse> {
  return fetchWithAuth<AssetResponse | AssetJobResponse>('/media/jobs/portraits', {
    method: 'POST',
    body: JSON.stringify(request),
  });
}

export async function createSceneJob(request: SceneJobRequest): Promise<AssetResponse | AssetJobResponse> {
  return fetchWithAuth<AssetResponse | AssetJobResponse>('/media/jobs/scenes', {
    method: 'POST',
    body: JSON.stringify(request),
  });
}

export async function createBGMJob(request: BGMJobRequest): Promise<AssetResponse | AssetJobResponse> {
  return fetchWithAuth<AssetResponse | AssetJobResponse>('/media/jobs/bgm', {
    method: 'POST',
    body: JSON.stringify(request),
  });
}

export async function getAssetJob(jobId: string): Promise<AssetJobResponse> {
  return fetchWithAuth<AssetJobResponse>(`/media/jobs/${jobId}`);
}

export async function listSessionAssetJobs(sessionId: string, assetType?: string): Promise<AssetJobResponse[]> {
  const params = assetType ? `?asset_type=${encodeURIComponent(assetType)}` : '';
  return fetchWithAuth<AssetJobResponse[]>(`/media/sessions/${sessionId}/jobs${params}`);
}

export async function retryAssetJob(jobId: string): Promise<AssetJobResponse> {
  return fetchWithAuth<AssetJobResponse>(`/media/jobs/${jobId}/retry`, { method: 'POST' });
}

export async function cancelAssetJob(jobId: string): Promise<AssetJobResponse> {
  return fetchWithAuth<AssetJobResponse>(`/media/jobs/${jobId}/cancel`, { method: 'POST' });
}

export async function prewarmPortraits(sessionId: string): Promise<PrewarmPortraitsResponse> {
  return fetchWithAuth<PrewarmPortraitsResponse>(`/media/sessions/${sessionId}/prewarm-portraits`, {
    method: 'POST',
  });
}

export async function getPrewarmStatus(sessionId: string): Promise<PrewarmStatusResponse> {
  return fetchWithAuth<PrewarmStatusResponse>(`/media/sessions/${sessionId}/prewarm-status`);
}

export async function listDebugSessionAssets(sessionId: string, assetType?: string): Promise<AssetResponse[]> {
  const params = assetType ? `?asset_type=${encodeURIComponent(assetType)}` : '';
  return fetchWithAuth<AssetResponse[]>(`/debug/sessions/${sessionId}/assets${params}`);
}

export async function getDebugAsset(assetId: string): Promise<AssetResponse> {
  return fetchWithAuth<AssetResponse>(`/debug/assets/${assetId}`);
}

export async function listDebugAssetJobs(skip?: number, limit?: number): Promise<{ total: number; jobs: AssetJobResponse[] }> {
  const params = new URLSearchParams();
  if (skip !== undefined) params.append('skip', String(skip));
  if (limit !== undefined) params.append('limit', String(limit));
  const query = params.toString();
  return fetchWithAuth<{ total: number; jobs: AssetJobResponse[] }>(`/debug/assets/jobs${query ? `?${query}` : ''}`);
}

export async function getDebugAssetJob(jobId: string): Promise<AssetJobResponse> {
  return fetchWithAuth<AssetJobResponse>(`/debug/assets/jobs/${jobId}`);
}

export async function listDebugSessionAssetJobs(sessionId: string, assetType?: string): Promise<AssetJobResponse[]> {
  const params = assetType ? `?asset_type=${encodeURIComponent(assetType)}` : '';
  return fetchWithAuth<AssetJobResponse[]>(`/debug/sessions/${sessionId}/asset-jobs${params}`);
}

export async function retryDebugAssetJob(jobId: string): Promise<AssetJobResponse> {
  return fetchWithAuth<AssetJobResponse>(`/debug/assets/jobs/${jobId}/retry`, { method: 'POST' });
}

export async function cancelDebugAssetJob(jobId: string): Promise<AssetJobResponse> {
  return fetchWithAuth<AssetJobResponse>(`/debug/assets/jobs/${jobId}/cancel`, { method: 'POST' });
}

// ── Debug Usage, Provider, Rate Limit API ──────────────────────────────────────

export async function getDebugUsage(
  skip?: number,
  limit?: number,
  sessionId?: string,
): Promise<{ total: number; items: UsageLogResponse[] }> {
  const params = new URLSearchParams();
  if (skip !== undefined) params.append('skip', String(skip));
  if (limit !== undefined) params.append('limit', String(limit));
  if (sessionId) params.append('session_id', sessionId);
  const query = params.toString();
  return fetchWithAuth<{ total: number; items: UsageLogResponse[] }>(
    `/debug/assets/usage${query ? `?${query}` : ''}`,
  );
}

export async function getDebugUsageSummary(sessionId?: string): Promise<CostSummaryResponse> {
  const params = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
  return fetchWithAuth<CostSummaryResponse>(`/debug/assets/usage/summary${params}`);
}

export async function getDebugSessionUsage(
  sessionId: string,
  skip?: number,
  limit?: number,
): Promise<{ total: number; items: UsageLogResponse[] }> {
  const params = new URLSearchParams();
  if (skip !== undefined) params.append('skip', String(skip));
  if (limit !== undefined) params.append('limit', String(limit));
  const query = params.toString();
  return fetchWithAuth<{ total: number; items: UsageLogResponse[] }>(
    `/debug/sessions/${sessionId}/asset-usage${query ? `?${query}` : ''}`,
  );
}

export async function getDebugProviders(): Promise<ProviderCapabilityResponse[]> {
  const response = await fetchWithAuth<{ providers: ProviderCapabilityResponse[] }>('/debug/assets/providers');
  return response.providers;
}

export async function getDebugProviderHealth(providerName: string): Promise<ProviderHealthResponse> {
  return fetchWithAuth<ProviderHealthResponse>(`/debug/assets/providers/${encodeURIComponent(providerName)}/health`);
}

export async function getDebugRateLimitEvents(
  skip?: number,
  limit?: number,
  userId?: string,
): Promise<{ total: number; items: RateLimitEventResponse[] }> {
  const params = new URLSearchParams();
  if (skip !== undefined) params.append('skip', String(skip));
  if (limit !== undefined) params.append('limit', String(limit));
  if (userId) params.append('user_id', userId);
  const query = params.toString();
  const response = await fetchWithAuth<{ total: number; events: RateLimitEventResponse[] }>(
    `/debug/assets/rate-limit-events${query ? `?${query}` : ''}`,
  );
  return { total: response.total, items: response.events };
}

// =============================================================================
// Inventory
// =============================================================================

export async function getPlayerInventory(
  sessionId: string,
  category?: string,
): Promise<PlayerInventoryItem[]> {
  const params = category ? `?category=${encodeURIComponent(category)}` : '';
  return fetchWithAuth<PlayerInventoryItem[]>(
    `/player/sessions/${sessionId}/inventory${params}`,
  );
}

export async function getPlayerInventoryItem(
  sessionId: string,
  itemId: string,
): Promise<PlayerInventoryItem> {
  return fetchWithAuth<PlayerInventoryItem>(
    `/player/sessions/${sessionId}/inventory/${itemId}`,
  );
}

export async function getPlayerInventoryStats(
  sessionId: string,
): Promise<InventoryStats> {
  return fetchWithAuth<InventoryStats>(
    `/player/sessions/${sessionId}/inventory/stats`,
  );
}

export { APIError, fetchWithAuth as apiRequest };
