import { expect, test } from '@playwright/test';
import {
  createPublishedMvpStory,
  createSaveAndStartPublishedStory,
  hasMvpE2ECredentials,
  registerAndLogin,
} from './mvp-fixture';

test.describe('real MVP turn receipt recovery', () => {
  test.skip(!hasMvpE2ECredentials(), 'Requires the remote MVP admin account and full published sample document.');
  let published: { storyPackageId: string; versionId: string };

  test.beforeAll(async ({ playwright }) => {
    published = await createPublishedMvpStory(playwright, `recovery_${Date.now().toString(36)}`);
  });

  test('recovers the real committed move after losing its response without replaying the POST', async ({ page }) => {
    await registerAndLogin(page, 'mvp_recovery');
    const sessionId = await createSaveAndStartPublishedStory(page, published.versionId);
    await expect(page.getByTestId('move-submit')).toBeVisible();

    const turnPosts: Array<Record<string, unknown>> = [];
    const perKeyStatusGets: string[] = [];
    let upstreamTurnStatus: number | null = null;
    await page.route(`**/streaming/sessions/${sessionId}/turn`, async (route) => {
      turnPosts.push(route.request().postDataJSON() as Record<string, unknown>);
      const upstream = await route.fetch();
      upstreamTurnStatus = upstream.status();
      if (upstream.ok()) {
        // This executes the real API request and only then drops the browser-side
        // response; the server commit and idempotency claim remain authoritative.
        await route.abort('failed');
      } else {
        await route.fulfill({ response: upstream });
      }
    });
    page.on('request', (request) => {
      const url = new URL(request.url());
      if (request.method() === 'GET' && url.pathname === `/game/sessions/${sessionId}/turn-status`) {
        const key = url.searchParams.get('idempotency_key');
        if (key) perKeyStatusGets.push(key);
      }
    });

    await page.getByTestId('move-submit').click();
    await expect.poll(() => upstreamTurnStatus, { timeout: 90000 }).toBe(200);
    expect(turnPosts).toHaveLength(1);
    expect(turnPosts[0]).toMatchObject({
      idempotency_key: expect.any(String),
      structured_action: { action_type: 'move' },
    });
    const submittedKey = turnPosts[0].idempotency_key;
    if (typeof submittedKey !== 'string') throw new Error('The actual turn POST omitted its idempotency key.');
    await expect.poll(() => perKeyStatusGets, { timeout: 90000 }).toContain(submittedKey);
    await expect(page.getByTestId('action-input')).toBeEnabled({ timeout: 90000 });

    const storageAfterRecovery = await page.evaluate(() => Object.keys(localStorage));
    const acknowledgedRecord = await page.evaluate((keyPrefix) => {
      const key = Object.keys(localStorage).find((entry) => entry.startsWith(keyPrefix));
      return key ? localStorage.getItem(key) : null;
    }, 'mvp_last_ack_turn_v1:');
    expect(storageAfterRecovery.some((key) => key.startsWith('mvp_pending_turn_v1:'))).toBe(false);
    expect(acknowledgedRecord).toContain(submittedKey);

    await page.reload();
    await expect(page.getByTestId('action-input')).toBeEnabled({ timeout: 90000 });
    expect(turnPosts).toHaveLength(1);
    expect(perKeyStatusGets.filter((key) => key === submittedKey).length).toBeGreaterThanOrEqual(2);
  });
});
