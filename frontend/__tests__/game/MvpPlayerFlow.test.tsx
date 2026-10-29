import { Suspense, type ReactNode } from 'react';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { renderWithIntl } from '@/test-utils';
import { MvpPlayerFlow } from '@/components/game/MvpPlayerFlow';
import SaveDetailPage from '@/app/[locale]/saves/[id]/page';
import { GameSessionContent } from '@/app/[locale]/game/[sessionId]/page';
import * as api from '@/lib/api';
import * as navigation from '@/i18n/navigation';
import * as turnStream from '@/hooks/useTurnStream';
import type { PublicContentCatalog, SaveSlotDetail, SessionSnapshot, TurnResponse, WorldState } from '@/types/api';

jest.mock('@/lib/api', () => ({
  getPublicContentCatalog: jest.fn(),
  instantiateContentV1Version: jest.fn(),
  getSaveSlot: jest.fn(),
  getWorldState: jest.fn(),
  manualSave: jest.fn(),
  loadSession: jest.fn(),
  getSessionSnapshot: jest.fn(),
  getAdventureLog: jest.fn(),
  getPlayerCurrentLocation: jest.fn(),
  getPlayerLocations: jest.fn(),
  getPlayerQuests: jest.fn(),
  getPlayerQuestDetail: jest.fn(),
  getPlayerInventory: jest.fn(),
  getPlayerInventoryStats: jest.fn(),
  getPlayerRelationships: jest.fn(),
  getPlayerRelationshipsSummary: jest.fn(),
  generateBGM: jest.fn(),
}));

jest.mock('@/i18n/navigation', () => ({ useRouter: jest.fn() }));
jest.mock('@/hooks/useTurnStream', () => ({ useTurnStream: jest.fn() }));
jest.mock('@/components/ui/ProtectedRoute', () => ({
  ProtectedRoute: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

const mockGetPublicContentCatalog = api.getPublicContentCatalog as jest.MockedFunction<typeof api.getPublicContentCatalog>;
const mockInstantiateContent = api.instantiateContentV1Version as jest.MockedFunction<typeof api.instantiateContentV1Version>;
const mockGetSaveSlot = api.getSaveSlot as jest.MockedFunction<typeof api.getSaveSlot>;
const mockGetWorldState = api.getWorldState as jest.MockedFunction<typeof api.getWorldState>;
const mockManualSave = api.manualSave as jest.MockedFunction<typeof api.manualSave>;
const mockLoadSession = api.loadSession as jest.MockedFunction<typeof api.loadSession>;
const mockGetSessionSnapshot = api.getSessionSnapshot as jest.MockedFunction<typeof api.getSessionSnapshot>;
const mockGetAdventureLog = api.getAdventureLog as jest.MockedFunction<typeof api.getAdventureLog>;
const mockGetPlayerCurrentLocation = api.getPlayerCurrentLocation as jest.MockedFunction<typeof api.getPlayerCurrentLocation>;
const mockGetPlayerLocations = api.getPlayerLocations as jest.MockedFunction<typeof api.getPlayerLocations>;
const mockGetPlayerQuests = api.getPlayerQuests as jest.MockedFunction<typeof api.getPlayerQuests>;
const mockGetPlayerInventory = api.getPlayerInventory as jest.MockedFunction<typeof api.getPlayerInventory>;
const mockGetPlayerInventoryStats = api.getPlayerInventoryStats as jest.MockedFunction<typeof api.getPlayerInventoryStats>;
const mockGetPlayerRelationships = api.getPlayerRelationships as jest.MockedFunction<typeof api.getPlayerRelationships>;
const mockGetPlayerRelationshipsSummary = api.getPlayerRelationshipsSummary as jest.MockedFunction<typeof api.getPlayerRelationshipsSummary>;
const mockGenerateBGM = api.generateBGM as jest.MockedFunction<typeof api.generateBGM>;
const mockUseRouter = navigation.useRouter as jest.MockedFunction<typeof navigation.useRouter>;
const mockUseTurnStream = turnStream.useTurnStream as jest.MockedFunction<typeof turnStream.useTurnStream>;
const mockRouterPush = jest.fn();
const mockRouter = {
  push: mockRouterPush,
  replace: jest.fn(),
  prefetch: jest.fn(),
  back: jest.fn(),
  forward: jest.fn(),
  refresh: jest.fn(),
} satisfies ReturnType<typeof navigation.useRouter>;

const saveDetail: SaveSlotDetail = {
  id: 'save-slot-1',
  user_id: 'ordinary-player-1',
  slot_number: 1,
  name: '普通玩家存档',
  created_at: '2026-01-01T00:00:00Z',
  session_count: 0,
  sessions: [],
};

const legacyWorld: WorldState = {
  world: { id: 'legacy-world', code: 'legacy-world', name: '旧世界', status: 'active' },
  chapters: [{ id: 'legacy-chapter', world_id: 'legacy-world', name: '旧章节', sequence: 1 }],
  locations: [],
  npcs: [],
  items: [],
  quests: [],
  endings: [],
  event_templates: [],
  prompt_templates: [],
};

const sessionSnapshot: SessionSnapshot = {
  session_id: 'terminal-session',
  user_id: 'ordinary-player-1',
  world_id: 'world-1',
  status: 'active',
  started_at: '2026-01-01T00:00:00Z',
  last_played_at: '2026-01-01T00:00:00Z',
  session_state: { active_mode: 'exploration' },
};

const terminalResult: TurnResponse = {
  turn_index: 4,
  narration: '试炼已完成。',
  recommended_actions: [],
  world_time: { day: 2, period: 'dawn' },
  player_state: { location_id: 'mountain-gate' },
  events_committed: 1,
  actions_committed: 1,
  validation_passed: true,
  transaction_id: 'transaction-terminal',
  idempotency_key: 'terminal-key',
  content_outcome: { status: 'succeeded', reason: 'goal_complete', tick: 12 },
};

function makeTurnStreamState(lastResult: TurnResponse | null = null) {
  return {
    isStreaming: false,
    isPending: false,
    isComplete: lastResult !== null,
    narration: lastResult?.narration ?? '',
    error: null,
    usedFallback: false,
    streamingDuration: 0,
    currentStage: null,
    stageHistory: [],
    streamFallbackNotice: null,
    recoveryState: 'idle' as const,
    lastResult,
    submitTurn: jest.fn().mockResolvedValue(null),
    clearError: jest.fn(),
    recoverPendingTurn: jest.fn().mockResolvedValue(null),
  };
}

const catalog: PublicContentCatalog = {
  packages: [
    {
      story_package_id: 'qingyun-trial',
      versions: [
        { version_id: 'qingyun-v1', version: '1.0.0', published_at: '2026-01-01T00:00:00Z' },
        { version_id: 'qingyun-v2', version: '1.1.0', published_at: '2026-02-01T00:00:00Z' },
      ],
    },
    {
      story_package_id: 'mountain-journey',
      versions: [
        { version_id: 'mountain-v1', version: '0.9.0', published_at: '2026-03-01T00:00:00Z' },
      ],
    },
  ],
};

async function renderSaveDetail() {
  await act(async () => {
    renderWithIntl(
      <Suspense fallback={<p data-testid="save-detail-suspense">Loading save detail</p>}>
        <SaveDetailPage params={Promise.resolve({ id: saveDetail.id })} />
      </Suspense>,
      { locale: 'zh' },
    );
  });
}

describe('MvpPlayerFlow', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGetPublicContentCatalog.mockResolvedValue(catalog);
    mockInstantiateContent.mockResolvedValue({
      playthrough_instance_id: 'instance-2',
      session_id: 'session-2',
      version_id: 'qingyun-v2',
    });
    mockGetSaveSlot.mockResolvedValue(saveDetail);
    mockGetWorldState.mockResolvedValue(legacyWorld);
    mockManualSave.mockResolvedValue({
      session_id: 'legacy-session',
      save_slot_id: saveDetail.id,
      message: 'Legacy session created',
    });
    mockLoadSession.mockResolvedValue({
      session_id: 'legacy-session',
      world_id: legacyWorld.world.id,
      message: 'Session loaded',
    });
    mockGetSessionSnapshot.mockResolvedValue(sessionSnapshot);
    mockGetAdventureLog.mockResolvedValue([]);
    mockGetPlayerCurrentLocation.mockResolvedValue({
      location_id: 'location-1',
      name: '测试地点',
      description: '',
      connections: [],
      is_current: true,
      danger_level: 'safe',
      npcs_present: [],
      items_present: [],
    });
    mockGetPlayerLocations.mockResolvedValue([]);
    mockGetPlayerQuests.mockResolvedValue([]);
    mockGetPlayerInventory.mockResolvedValue([]);
    mockGetPlayerInventoryStats.mockResolvedValue({ total_items: 0, unique_items: 0, categories: {} });
    mockGetPlayerRelationships.mockResolvedValue([]);
    mockGetPlayerRelationshipsSummary.mockResolvedValue({
      total_npcs: 0,
      highest_trust: null,
      lowest_trust: null,
      average_trust: 0,
      average_respect: 0,
    });
    mockGenerateBGM.mockRejectedValue(new Error('BGM disabled in unit test'));
    mockRouterPush.mockReset();
    mockUseRouter.mockReturnValue(mockRouter);
    mockUseTurnStream.mockReturnValue(makeTurnStreamState());
  });

  it('lets an ordinary player select an exact published version and starts that instance', async () => {
    mockGetPublicContentCatalog.mockResolvedValue(catalog);
    mockInstantiateContent.mockResolvedValue({
      playthrough_instance_id: 'instance-2',
      session_id: 'session-2',
      version_id: 'qingyun-v2',
    });
    const onStarted = jest.fn();

    renderWithIntl(<MvpPlayerFlow onStarted={onStarted} />, { locale: 'zh' });

    const selector = await screen.findByTestId('published-version-select');
    expect(screen.getByRole('option', { name: /1\.1\.0.*qingyun-trial/ })).toBeInTheDocument();
    fireEvent.change(selector, { target: { value: 'qingyun-v2' } });
    fireEvent.click(screen.getByTestId('start-selected-version'));

    await waitFor(() => expect(mockInstantiateContent).toHaveBeenCalledWith({
      story_package_id: 'qingyun-trial',
      version_id: 'qingyun-v2',
      runtime_mode: 'content_v1',
    }));
    expect(onStarted).toHaveBeenCalledWith({
      playthrough_instance_id: 'instance-2',
      session_id: 'session-2',
      version_id: 'qingyun-v2',
    });
  });

  it('displays catalog and instantiation failures instead of silently falling back', async () => {
    mockGetPublicContentCatalog.mockResolvedValue(catalog);
    mockInstantiateContent.mockRejectedValue(new Error('feature gate is closed'));
    const onStarted = jest.fn();

    renderWithIntl(<MvpPlayerFlow onStarted={onStarted} />, { locale: 'en' });
    await screen.findByTestId('published-version-select');
    fireEvent.click(screen.getByTestId('start-selected-version'));

    expect(await screen.findByText('feature gate is closed')).toBeInTheDocument();
    expect(onStarted).not.toHaveBeenCalled();
  });

  it('instantiates the exact published version selected from an ordinary player save slot', async () => {
    mockInstantiateContent.mockResolvedValue({
      playthrough_instance_id: 'instance-2',
      session_id: 'session-2',
      version_id: 'qingyun-v2',
    });
    await renderSaveDetail();

    const selector = await screen.findByTestId('published-version-select');
    fireEvent.change(selector, { target: { value: 'qingyun-v2' } });
    fireEvent.click(screen.getByTestId('start-selected-version'));

    expect(mockGetSaveSlot).toHaveBeenCalledWith(saveDetail.id);
    await waitFor(() => expect(mockInstantiateContent).toHaveBeenCalledWith({
      story_package_id: 'qingyun-trial',
      version_id: 'qingyun-v2',
      runtime_mode: 'content_v1',
    }));
    await waitFor(() => expect(mockRouterPush).toHaveBeenCalledWith('/game/session-2'));
    expect(mockInstantiateContent).toHaveBeenCalledTimes(1);
    expect(mockManualSave).not.toHaveBeenCalled();
  });

  it('shows a content-start error without silently invoking the legacy manualSave path', async () => {
    mockInstantiateContent.mockRejectedValue(new Error('selected version is no longer published'));
    await renderSaveDetail();

    const selector = await screen.findByTestId('published-version-select');
    fireEvent.change(selector, { target: { value: 'qingyun-v2' } });
    fireEvent.click(screen.getByTestId('start-selected-version'));

    expect(await screen.findByText('selected version is no longer published')).toBeInTheDocument();
    expect(screen.getByTestId('start-legacy-game')).toBeEnabled();
    expect(mockManualSave).not.toHaveBeenCalled();
    expect(mockGetWorldState).not.toHaveBeenCalled();
    expect(mockLoadSession).not.toHaveBeenCalled();
    expect(mockRouterPush).not.toHaveBeenCalled();
  });

  it('preserves the explicit legacy save-slot start flow', async () => {
    mockGetPublicContentCatalog.mockResolvedValue({ packages: [] });
    await renderSaveDetail();

    await screen.findByTestId('content-catalog-empty');
    fireEvent.click(screen.getByTestId('start-legacy-game'));

    await waitFor(() => expect(mockManualSave).toHaveBeenCalledWith({
      world_id: 'legacy-world',
      save_slot_id: saveDetail.id,
      current_chapter_id: 'legacy-chapter',
    }));
    expect(mockGetWorldState).toHaveBeenCalledTimes(1);
    expect(mockLoadSession).toHaveBeenCalledWith('legacy-session');
    expect(mockRouterPush).toHaveBeenCalledWith('/game/legacy-session');
  });

  it('keeps the start-another-game path available after a terminal turn receipt', async () => {
    mockUseTurnStream.mockReturnValue(makeTurnStreamState(terminalResult));
    renderWithIntl(<GameSessionContent sessionId="terminal-session" />, { locale: 'zh' });

    expect(await screen.findByTestId('terminal-outcome')).toBeInTheDocument();
    expect(screen.getByText('goal_complete')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('start-another-game'));

    expect(mockRouterPush).toHaveBeenCalledWith('/saves');
    expect(screen.queryByTestId('mvp-actions-panel')).not.toBeInTheDocument();
  });

  it('shows an empty catalog explicitly and does not enable a content start', async () => {
    mockGetPublicContentCatalog.mockResolvedValue({ packages: [] });

    renderWithIntl(<MvpPlayerFlow onStarted={jest.fn()} />, { locale: 'en' });

    expect(await screen.findByTestId('content-catalog-empty')).toBeInTheDocument();
    expect(screen.queryByTestId('start-selected-version')).not.toBeInTheDocument();
  });
});
