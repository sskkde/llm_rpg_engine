import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { NextIntlClientProvider } from 'next-intl';
import type { ReactNode } from 'react';
import messages from '@/messages/en.json';
import { MvpActionsPanel } from '@/components/game/MvpActionsPanel';
import * as api from '@/lib/api';
import type { SessionActionAffordances } from '@/types/api';

jest.mock('@/lib/api', () => ({
  getPlayerCurrentLocation: jest.fn(),
  getSessionActionAffordances: jest.fn(),
}));

const mockGetPlayerCurrentLocation = api.getPlayerCurrentLocation as jest.MockedFunction<typeof api.getPlayerCurrentLocation>;
const mockGetSessionActionAffordances = api.getSessionActionAffordances as jest.MockedFunction<typeof api.getSessionActionAffordances>;

function EnglishIntlProvider({ children }: { children: ReactNode }) {
  return (
    <NextIntlClientProvider locale="en" messages={messages}>
      {children}
    </NextIntlClientProvider>
  );
}

const affordances: SessionActionAffordances = {
  session_id: 'session-actions',
  enabled: true,
  runtime_mode: 'content_v1',
  engine_rules_version: 2,
  location: { location_id: 'loc-gate', name: 'Gate' },
  interactions: [
    { id: 'gate-stele', name: 'Gate Stele', action: 'observe' },
    { id: 'gate-seal', name: 'Gate Seal', action: 'inspect' },
  ],
  known_lore: [
    { id: 'seal-hint', name: 'Seal Hint', text: 'A seam is visible.' },
    { id: 'old-map', name: 'Old Map', text: 'The north road is open.' },
  ],
  visible_items: [
    { id: 'loose-token', name: 'Loose Token', owner_type: 'location', player_can_take: true, player_can_use: false },
    { id: 'heavy-token', name: 'Heavy Token', owner_type: 'location', player_can_take: true, player_can_use: false },
    { id: 'healing-pill', name: 'Healing Pill', owner_type: 'player', player_can_take: false, player_can_use: true },
    { id: 'revitalizing-pill', name: 'Revitalizing Pill', owner_type: 'player', player_can_take: false, player_can_use: true },
    { id: 'display-only', name: 'Display Only', owner_type: 'location', player_can_take: false, player_can_use: false },
  ],
  move_destinations: [
    { location_id: 'loc-plaza', name: 'Plaza', duration_minutes: 4 },
    { location_id: 'loc-hall', name: 'Hall', duration_minutes: 7 },
  ],
  outcome: null,
};

const currentLocation = {
  location_id: 'loc-gate',
  name: 'Gate',
  description: '',
  connections: [],
  is_current: true,
  danger_level: 'safe' as const,
  npcs_present: [
    { npc_id: 'npc-sister', session_npc_id: 'session-npc-sister', name: 'Senior Sister' },
    { npc_id: 'npc-guard', session_npc_id: 'session-npc-guard', name: 'Gate Guard' },
  ],
  items_present: [],
};

describe('MvpActionsPanel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGetSessionActionAffordances.mockResolvedValue(affordances);
    mockGetPlayerCurrentLocation.mockResolvedValue(currentLocation);
  });

  it('builds the exact v3 structured-action payloads from current allowlists', async () => {
    const onSubmit = jest.fn();
    render(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={0} onSubmit={onSubmit} />,
      { wrapper: EnglishIntlProvider },
    );

    await screen.findByTestId('inspect-interaction-submit');
    fireEvent.change(screen.getByTestId('inspect-interaction-select'), { target: { value: 'gate-seal' } });
    fireEvent.click(screen.getByTestId('inspect-interaction-submit'));
    expect(onSubmit).toHaveBeenLastCalledWith('Observe Gate Seal', {
      action_type: 'inspect',
      params: { interaction_id: 'gate-seal' },
    });

    fireEvent.change(screen.getByTestId('move-destination-select'), { target: { value: 'loc-hall' } });
    fireEvent.click(screen.getByTestId('move-submit'));
    expect(onSubmit).toHaveBeenLastCalledWith('Move to Hall', {
      action_type: 'move',
      params: { target_location_id: 'loc-hall' },
    });

    fireEvent.change(screen.getByTestId('talk-npc-select'), { target: { value: 'npc-guard' } });
    fireEvent.change(screen.getByTestId('talk-lore-select'), { target: { value: 'old-map' } });
    fireEvent.click(screen.getByTestId('talk-with-evidence-submit'));
    expect(onSubmit).toHaveBeenLastCalledWith('Show Old Map to Gate Guard', {
      action_type: 'talk',
      params: { target_npc_id: 'session-npc-guard', evidence_lore_id: 'old-map' },
    });

    fireEvent.click(screen.getByTestId('take-item-submit'));
    expect(onSubmit).toHaveBeenLastCalledWith('Take Loose Token', {
      action_type: 'take',
      params: { target_item_id: 'loose-token' },
    });
    fireEvent.click(screen.getByTestId('use-item-submit'));
    expect(onSubmit).toHaveBeenLastCalledWith('Use Healing Pill', {
      action_type: 'use',
      params: { target_item_id: 'healing-pill' },
    });

    fireEvent.change(screen.getByTestId('wait-duration-input'), { target: { value: '60' } });
    fireEvent.click(screen.getByTestId('wait-submit'));
    expect(onSubmit).toHaveBeenLastCalledWith('Wait 60 minutes', {
      action_type: 'wait',
      params: { duration_minutes: 60 },
    });
    expect(onSubmit).toHaveBeenCalledTimes(6);
  });

  it('disables talk when the visible NPC has no session-state action id', async () => {
    const onSubmit = jest.fn();
    mockGetPlayerCurrentLocation.mockResolvedValue({
      ...currentLocation,
      npcs_present: [{ npc_id: 'npc-template-only', session_npc_id: null, name: 'Template Only' }],
    });
    render(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={0} onSubmit={onSubmit} />,
      { wrapper: EnglishIntlProvider },
    );

    const talkButton = await screen.findByTestId('talk-with-evidence-submit');
    expect(talkButton).toBeDisabled();
    fireEvent.click(talkButton);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('refreshes targets per turn and disables submissions while pending or unsupported', async () => {
    const onSubmit = jest.fn();
    const { rerender } = render(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={0} onSubmit={onSubmit} />,
      { wrapper: EnglishIntlProvider },
    );
    await screen.findByTestId('inspect-interaction-submit');
    expect(mockGetSessionActionAffordances).toHaveBeenCalledWith('session-actions');

    rerender(
      <MvpActionsPanel sessionId="session-actions" isDisabled refreshToken={1} onSubmit={onSubmit} />,
    );
    await waitFor(() => expect(mockGetSessionActionAffordances).toHaveBeenCalledTimes(2));
    await screen.findByTestId('inspect-interaction-submit');
    expect(screen.getByTestId('inspect-interaction-submit')).toBeDisabled();
    expect(screen.getByTestId('move-submit')).toBeDisabled();

    mockGetSessionActionAffordances.mockResolvedValueOnce({
      ...affordances,
      enabled: false,
      runtime_mode: 'legacy',
      engine_rules_version: null,
      interactions: [],
      known_lore: [],
      visible_items: [],
      move_destinations: [],
    });
    rerender(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={2} onSubmit={onSubmit} />,
    );
    await screen.findByTestId('structured-actions-unavailable');
    expect(screen.queryByTestId('inspect-interaction-submit')).not.toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('preserves valid choices across a same-session refresh and submits the selected destination', async () => {
    const onSubmit = jest.fn();
    let resolveRefreshedAffordances!: (value: SessionActionAffordances) => void;
    mockGetSessionActionAffordances
      .mockResolvedValueOnce(affordances)
      .mockImplementationOnce(() => new Promise((resolve) => {
        resolveRefreshedAffordances = resolve;
      }));
    const { rerender } = render(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={0} onSubmit={onSubmit} />,
      { wrapper: EnglishIntlProvider },
    );
    await screen.findByTestId('move-destination-select');

    fireEvent.change(screen.getByTestId('inspect-interaction-select'), { target: { value: 'gate-seal' } });
    fireEvent.change(screen.getByTestId('move-destination-select'), { target: { value: 'loc-hall' } });
    fireEvent.change(screen.getByTestId('take-item-select'), { target: { value: 'heavy-token' } });
    fireEvent.change(screen.getByTestId('use-item-select'), { target: { value: 'revitalizing-pill' } });
    fireEvent.change(screen.getByTestId('talk-npc-select'), { target: { value: 'npc-guard' } });
    fireEvent.change(screen.getByTestId('talk-lore-select'), { target: { value: 'old-map' } });
    fireEvent.change(screen.getByTestId('wait-duration-input'), { target: { value: '9' } });

    rerender(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={1} onSubmit={onSubmit} />,
    );
    await waitFor(() => expect(mockGetSessionActionAffordances).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId('move-destination-select')).not.toBeInTheDocument();
    await act(async () => {
      resolveRefreshedAffordances(affordances);
    });
    await waitFor(() => expect(screen.getByTestId('move-destination-select')).toHaveValue('loc-hall'));

    expect(screen.getByTestId('inspect-interaction-select')).toHaveValue('gate-seal');
    expect(screen.getByTestId('take-item-select')).toHaveValue('heavy-token');
    expect(screen.getByTestId('use-item-select')).toHaveValue('revitalizing-pill');
    expect(screen.getByTestId('talk-npc-select')).toHaveValue('npc-guard');
    expect(screen.getByTestId('talk-lore-select')).toHaveValue('old-map');
    expect(screen.getByTestId('wait-duration-input')).toHaveValue(9);

    fireEvent.click(screen.getByTestId('move-submit'));
    expect(onSubmit).toHaveBeenCalledWith('Move to Hall', {
      action_type: 'move',
      params: { target_location_id: 'loc-hall' },
    });
  });

  it('falls back to the first allowed choices when refreshed allowlists remove prior selections', async () => {
    const onSubmit = jest.fn();
    const firstOnly = {
      ...affordances,
      interactions: affordances.interactions.slice(0, 1),
      known_lore: affordances.known_lore.slice(0, 1),
      visible_items: affordances.visible_items.filter((item) => item.id !== 'heavy-token' && item.id !== 'revitalizing-pill'),
      move_destinations: affordances.move_destinations.slice(0, 1),
    };
    const firstNPCOnly = { ...currentLocation, npcs_present: currentLocation.npcs_present.slice(0, 1) };
    mockGetSessionActionAffordances
      .mockResolvedValueOnce(affordances)
      .mockResolvedValueOnce(firstOnly);
    mockGetPlayerCurrentLocation
      .mockResolvedValueOnce(currentLocation)
      .mockResolvedValueOnce(firstNPCOnly);
    const { rerender } = render(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={0} onSubmit={onSubmit} />,
      { wrapper: EnglishIntlProvider },
    );
    await screen.findByTestId('move-destination-select');
    fireEvent.change(screen.getByTestId('inspect-interaction-select'), { target: { value: 'gate-seal' } });
    fireEvent.change(screen.getByTestId('move-destination-select'), { target: { value: 'loc-hall' } });
    fireEvent.change(screen.getByTestId('take-item-select'), { target: { value: 'heavy-token' } });
    fireEvent.change(screen.getByTestId('use-item-select'), { target: { value: 'revitalizing-pill' } });
    fireEvent.change(screen.getByTestId('talk-npc-select'), { target: { value: 'npc-guard' } });
    fireEvent.change(screen.getByTestId('talk-lore-select'), { target: { value: 'old-map' } });

    rerender(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={1} onSubmit={onSubmit} />,
    );
    await waitFor(() => expect(mockGetSessionActionAffordances).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByTestId('move-destination-select')).toHaveValue('loc-plaza'));

    expect(screen.getByTestId('inspect-interaction-select')).toHaveValue('gate-stele');
    expect(screen.getByTestId('take-item-select')).toHaveValue('loose-token');
    expect(screen.getByTestId('use-item-select')).toHaveValue('healing-pill');
    expect(screen.getByTestId('talk-npc-select')).toHaveValue('npc-sister');
    expect(screen.getByTestId('talk-lore-select')).toHaveValue('seal-hint');

    fireEvent.click(screen.getByTestId('move-submit'));
    expect(onSubmit).toHaveBeenCalledWith('Move to Plaza', {
      action_type: 'move',
      params: { target_location_id: 'loc-plaza' },
    });
  });

  it('resets valid old choices when the session changes', async () => {
    const onSubmit = jest.fn();
    mockGetSessionActionAffordances
      .mockResolvedValueOnce(affordances)
      .mockResolvedValueOnce({ ...affordances, session_id: 'session-next' });
    mockGetPlayerCurrentLocation
      .mockResolvedValueOnce(currentLocation)
      .mockResolvedValueOnce(currentLocation);
    const { rerender } = render(
      <MvpActionsPanel sessionId="session-actions" isDisabled={false} refreshToken={0} onSubmit={onSubmit} />,
      { wrapper: EnglishIntlProvider },
    );
    await screen.findByTestId('move-destination-select');
    fireEvent.change(screen.getByTestId('inspect-interaction-select'), { target: { value: 'gate-seal' } });
    fireEvent.change(screen.getByTestId('move-destination-select'), { target: { value: 'loc-hall' } });
    fireEvent.change(screen.getByTestId('take-item-select'), { target: { value: 'heavy-token' } });
    fireEvent.change(screen.getByTestId('use-item-select'), { target: { value: 'revitalizing-pill' } });
    fireEvent.change(screen.getByTestId('talk-npc-select'), { target: { value: 'npc-guard' } });
    fireEvent.change(screen.getByTestId('talk-lore-select'), { target: { value: 'old-map' } });
    fireEvent.change(screen.getByTestId('wait-duration-input'), { target: { value: '9' } });

    rerender(
      <MvpActionsPanel sessionId="session-next" isDisabled={false} refreshToken={0} onSubmit={onSubmit} />,
    );
    await waitFor(() => expect(mockGetSessionActionAffordances).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByTestId('move-destination-select')).toHaveValue('loc-plaza'));

    expect(screen.getByTestId('inspect-interaction-select')).toHaveValue('gate-stele');
    expect(screen.getByTestId('take-item-select')).toHaveValue('loose-token');
    expect(screen.getByTestId('use-item-select')).toHaveValue('healing-pill');
    expect(screen.getByTestId('talk-npc-select')).toHaveValue('npc-sister');
    expect(screen.getByTestId('talk-lore-select')).toHaveValue('seal-hint');
    expect(screen.getByTestId('wait-duration-input')).toHaveValue(1);
  });
});
