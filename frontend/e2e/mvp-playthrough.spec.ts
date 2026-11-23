import { expect, test } from '@playwright/test';
import {
  createPublishedMvpStory,
  createSaveAndStartPublishedStory,
  hasMvpE2ECredentials,
  playAssistedMvp,
  playFastMvp,
  registerAndLogin,
} from './mvp-fixture';

test.describe('real MVP player playthrough', () => {
  test.skip(!hasMvpE2ECredentials(), 'Requires the remote MVP admin account and full published sample document.');
  let published: { storyPackageId: string; versionId: string };

  test.beforeAll(async ({ playwright }) => {
    published = await createPublishedMvpStory(playwright, `play_${Date.now().toString(36)}`);
  });

  test('ordinary player completes the published chapter and restores its terminal receipt after reload', async ({ page }) => {
    await registerAndLogin(page, 'mvp_player');
    const sessionId = await createSaveAndStartPublishedStory(page, published.versionId);
    expect(sessionId).toBeTruthy();
    await expect(page.getByTestId('mvp-actions-panel')).toBeVisible();
    await expect(page.getByTestId('move-destination-select')).toBeVisible();
    await expect(page.getByTestId('action-input')).toBeVisible();

    const moveSelect = page.getByTestId('move-destination-select');
    const optionTexts = await moveSelect.locator('option').allTextContents();
    const plazaLabel = optionTexts.find((text) => text.includes('外门广场'));
    expect(plazaLabel).toBeTruthy();
    const plazaOption = moveSelect.locator('option').filter({ hasText: '外门广场' }).first();
    const locationId = await plazaOption.getAttribute('value');
    expect(locationId).toBeTruthy();
    await moveSelect.selectOption(locationId!);

    const turnPosts: Array<Record<string, unknown>> = [];
    page.on('request', (request) => {
      const url = new URL(request.url());
      if (request.method() === 'POST' && url.pathname === `/streaming/sessions/${sessionId}/turn`) {
        turnPosts.push(request.postDataJSON() as Record<string, unknown>);
      }
    });
    await page.getByTestId('move-submit').click();

    // The successful turn reloads the current-location projection and the action
    // allowlist. The trial announcement only appears after arriving at the plaza.
    await expect(page.getByTestId('inspect-interaction-select')).toContainText('试炼公告', { timeout: 90000 });
    expect(turnPosts).toHaveLength(1);
    expect(turnPosts[0]).toMatchObject({
      action: expect.any(String),
      idempotency_key: expect.any(String),
      structured_action: {
        action_type: 'move',
        params: { target_location_id: locationId },
      },
    });
    await expect(page.getByTestId('action-input')).toBeEnabled();
    await playFastMvp(page, sessionId, true);
    expect(turnPosts).toHaveLength(5);
    expect(new Set(turnPosts.map((post) => post.idempotency_key)).size).toBe(5);
  });

  test('learned evidence reaches the present NPC and enables the interrupted assisted route', async ({ page }) => {
    await registerAndLogin(page, 'mvp_evidence');
    const sessionId = await createSaveAndStartPublishedStory(page, published.versionId);
    const turnPosts: Array<Record<string, unknown>> = [];
    page.on('request', (request) => {
      if (request.method() === 'POST' && new URL(request.url()).pathname === `/streaming/sessions/${sessionId}/turn`) {
        turnPosts.push(request.postDataJSON() as Record<string, unknown>);
      }
    });
    await playAssistedMvp(page, sessionId);
    expect(turnPosts).toHaveLength(10);
    expect(new Set(turnPosts.map((post) => post.idempotency_key)).size).toBe(10);
    expect(turnPosts[5]).toMatchObject({ structured_action: {
      action_type: 'talk', params: { target_npc_id: expect.any(String), evidence_lore_id: 'formation_flaw_evidence' },
    } });

    // R1 gate: the quest declared by the published schema-4 document must be
    // consumed by the real backend and reach the owner-only projection the
    // browser can read. This is a real request through the Next server, never a
    // mocked business response, and plot-beat markers stay out of it.
    const accessToken = await page.evaluate(() => window.localStorage.getItem('access_token'));
    expect(accessToken).toBeTruthy();
    const affordances = await page.request.get(
      `${process.env.PLAYWRIGHT_BASE_URL ?? 'http://127.0.0.1:3005'}/sessions/${sessionId}/action-affordances`,
      { headers: { Authorization: `Bearer ${accessToken}` } },
    );
    expect(affordances.ok()).toBeTruthy();
    const projection = (await affordances.json()) as {
      engine_rules_version?: number;
      quests?: Array<{
        id: string;
        name: string;
        completed: boolean;
        steps: Array<{ id: string; name: string | null; completed: boolean }>;
      }>;
      plot_beats_fired?: unknown;
    };
    expect(projection.engine_rules_version).toBe(3);
    expect(projection.quests).toEqual([
      {
        id: 'submit_token_quest',
        name: '送达试炼令牌',
        steps: [
          { id: 'reach_plaza', name: null, completed: true },
          { id: 'reach_peak', name: null, completed: true },
        ],
        completed: true,
      },
    ]);
    expect(projection.plot_beats_fired).toBeUndefined();
  });
});
