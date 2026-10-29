import { expect, type Page } from '@playwright/test';
import type { TurnStatusResponse } from '../lib/api';

interface AdminApiResponse {
  ok(): boolean;
  status(): number;
  text(): Promise<string>;
  json(): Promise<unknown>;
}

interface AdminApiContext {
  post(
    url: string,
    options?: { headers?: Record<string, string>; data?: Record<string, unknown> },
  ): Promise<AdminApiResponse>;
  dispose(): Promise<void>;
}

interface PlaywrightRequestFactory {
  request: {
    newContext(options?: { baseURL?: string }): Promise<AdminApiContext>;
  };
}

export interface PublishedMvpStory {
  storyPackageId: string;
  versionId: string;
}

export function hasMvpE2ECredentials(): boolean {
  return Boolean(
    process.env.MVP_E2E_ADMIN_USERNAME &&
    process.env.MVP_E2E_ADMIN_PASSWORD &&
    process.env.MVP_E2E_DOCUMENT_JSON,
  );
}

function uniqueDocument(suffix: string): { document: Record<string, unknown>; packageId: string } {
  const raw = process.env.MVP_E2E_DOCUMENT_JSON;
  if (!raw) throw new Error('MVP_E2E_DOCUMENT_JSON is required for the real MVP E2E fixture.');
  const decoded = JSON.parse(raw) as Record<string, unknown>;
  const document = structuredClone(
    (decoded.document && typeof decoded.document === 'object' ? decoded.document : decoded),
  ) as Record<string, unknown>;
  const packFile = document['pack.yaml'] ?? document.pack;
  if (!packFile || typeof packFile !== 'object' || Array.isArray(packFile)) {
    throw new Error('MVP_E2E_DOCUMENT_JSON must contain a pack.yaml document object.');
  }
  const packRoot = packFile as Record<string, unknown>;
  const pack = (packRoot.pack && typeof packRoot.pack === 'object'
    ? packRoot.pack
    : packRoot) as Record<string, unknown>;
  const originalId = typeof pack.id === 'string' ? pack.id : 'mvp_story';
  const packageId = `${originalId.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 24)}_e2e_${suffix}`;
  pack.id = packageId;

  const worldFile = document['world.yaml'] ?? document.world;
  if (worldFile && typeof worldFile === 'object' && !Array.isArray(worldFile)) {
    const worldRoot = worldFile as Record<string, unknown>;
    const world = (worldRoot.world && typeof worldRoot.world === 'object'
      ? worldRoot.world
      : worldRoot) as Record<string, unknown>;
    if (typeof world.id === 'string') world.id = `${world.id.slice(0, 24)}_e2e_${suffix}`;
    if (typeof world.code === 'string') world.code = `${world.code.slice(0, 24)}_e2e_${suffix}`;
  }
  return { document, packageId };
}

export async function createPublishedMvpStory(
  playwright: PlaywrightRequestFactory,
  suffix: string,
): Promise<PublishedMvpStory> {
  const username = process.env.MVP_E2E_ADMIN_USERNAME;
  const password = process.env.MVP_E2E_ADMIN_PASSWORD;
  if (!username || !password) {
    throw new Error('MVP_E2E_ADMIN_USERNAME and MVP_E2E_ADMIN_PASSWORD are required.');
  }
  const { document, packageId } = uniqueDocument(suffix);
  const api = await playwright.request.newContext({
    baseURL: process.env.PLAYWRIGHT_BASE_URL ?? 'http://127.0.0.1:3000',
  });
  try {
    const login = await api.post('/auth/login', { data: { username, password } });
    if (!login.ok()) throw new Error(`MVP E2E admin login failed: ${login.status()} ${await login.text()}`);
    const { access_token: accessToken } = await login.json() as { access_token: string };
    const headers = { Authorization: `Bearer ${accessToken}` };
    const createdResponse = await api.post('/admin/content-drafts', {
      headers,
      data: { title: `MVP E2E ${packageId}`, document },
    });
    if (!createdResponse.ok()) {
      throw new Error(`MVP E2E draft creation failed: ${createdResponse.status()} ${await createdResponse.text()}`);
    }
    const created = await createdResponse.json() as { id: string; revision: number };
    const validation = await api.post(`/admin/content-drafts/${created.id}/validate`, { headers });
    if (!validation.ok()) {
      throw new Error(`MVP E2E draft validation request failed: ${validation.status()} ${await validation.text()}`);
    }
    const validationBody = await validation.json() as { is_valid?: boolean; errors?: unknown[] };
    if (validationBody.is_valid !== true) {
      throw new Error(`MVP E2E document validation failed: ${JSON.stringify(validationBody.errors ?? validationBody)}`);
    }
    const publishedResponse = await api.post(`/admin/content-drafts/${created.id}/publish`, {
      headers,
      data: { expected_revision: created.revision },
    });
    if (!publishedResponse.ok()) {
      throw new Error(`MVP E2E publish failed: ${publishedResponse.status()} ${await publishedResponse.text()}`);
    }
    const published = await publishedResponse.json() as { version_id: string };
    if (!published.version_id) throw new Error('MVP E2E publish response did not contain version_id.');
    return { storyPackageId: packageId, versionId: published.version_id };
  } finally {
    await api.dispose();
  }
}

export async function registerAndLogin(page: Page, prefix: string): Promise<void> {
  const username = `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
  const password = 'TestPass123!';
  await page.goto('/zh/auth/register');
  await page.fill('[data-testid="register-username-input"]', username);
  await page.fill('[data-testid="register-password-input"]', password);
  await page.click('[data-testid="register-submit"]');
  await expect(page).toHaveURL(/\/zh\/auth\/login\?registered=1/);
  await page.goto('/zh/auth/login');
  await page.fill('[data-testid="username-input"]', username);
  await page.fill('[data-testid="password-input"]', password);
  await page.click('[data-testid="login-submit"]');
  await expect(page).toHaveURL(/\/zh\/game/);
}

export async function createSaveAndStartPublishedStory(page: Page, versionId: string): Promise<string> {
  const saveName = `MVP Story ${Date.now().toString(36)} ${Math.random().toString(36).slice(2, 8)}`;
  await page.goto('/zh/saves');
  await page.getByRole('button', { name: '新建存档' }).click();
  await page.getByLabel('存档名称').fill(saveName);
  await page.getByRole('button', { name: '创建存档' }).click();
  await expect(page.getByText(saveName, { exact: true })).toBeVisible();
  await page.getByText(saveName, { exact: true }).click();
  await expect(page.getByTestId('published-version-select')).toBeVisible();
  await page.getByTestId('published-version-select').selectOption(versionId);
  await page.getByTestId('start-selected-version').click();
  await expect(page).toHaveURL(/\/zh\/game\/[^/]+$/);
  const sessionId = page.url().split('/').pop();
  if (!sessionId) throw new Error('The newly instantiated session id was not present in the route.');
  return sessionId;
}

interface PublicTurnReceipt {
  validation_passed: boolean;
  time_advance_result: { actual_elapsed_minutes: number };
  content_outcome: { status: string; reason: string; tick: number } | null;
}

interface MvpUiStep {
  button: string;
  minutes: number;
  destination?: string;
  interactionId?: string;
  loreId?: string;
}

export async function playFastMvp(page: Page, sessionId: string, alreadyAtPlaza = false): Promise<void> {
  const steps: MvpUiStep[] = [
    ...(!alreadyAtPlaza ? [{ button: 'move-submit', minutes: 2, destination: '外门广场' }] : []),
    { button: 'inspect-interaction-submit', minutes: 1 },
    { button: 'take-item-submit', minutes: 1 },
    { button: 'move-submit', minutes: 4, destination: '试炼峰' },
    { button: 'use-item-submit', minutes: 1 },
  ];
  await playMvpSteps(page, sessionId, steps, 9);
}

export async function playAssistedMvp(page: Page, sessionId: string): Promise<void> {
  await playMvpSteps(page, sessionId, [
    { button: 'move-submit', minutes: 2, destination: '外门广场' },
    { button: 'inspect-interaction-submit', minutes: 1, interactionId: 'trial_announcement' },
    { button: 'take-item-submit', minutes: 1 },
    { button: 'move-submit', minutes: 2, destination: '藏书阁' },
    { button: 'inspect-interaction-submit', minutes: 2, interactionId: 'formation_archive' },
    { button: 'talk-with-evidence-submit', minutes: 1, loreId: 'formation_flaw_evidence' },
    { button: 'move-submit', minutes: 2, destination: '外门广场' },
    { button: 'move-submit', minutes: 1, destination: '试炼峰' },
    { button: 'move-submit', minutes: 4, destination: '试炼峰' },
    { button: 'use-item-submit', minutes: 1 },
  ], 17);
}

async function playMvpSteps(page: Page, sessionId: string, steps: MvpUiStep[], outcomeTick: number): Promise<void> {
  let final: PublicTurnReceipt | null = null;
  for (const step of steps) {
    let expectedDestinationId: string | undefined;
    if (step.destination) {
      const select = page.getByTestId('move-destination-select');
      const option = select.locator('option').filter({ hasText: step.destination }).first();
      await expect(option).toHaveCount(1);
      const value = await option.getAttribute('value');
      if (!value) throw new Error('A published move destination has no authorized id.');
      expectedDestinationId = value;
      await select.selectOption(value);
    }
    if (step.interactionId) {
      await page.getByTestId('inspect-interaction-select').selectOption(step.interactionId);
    }
    if (step.loreId) {
      await page.getByTestId('talk-lore-select').selectOption(step.loreId);
    }
    const responsePromise = page.waitForResponse((response) => (
      response.request().method() === 'POST'
      && new URL(response.url()).pathname === `/streaming/sessions/${sessionId}/turn`
    ));
    await page.getByTestId(step.button).click();
    const response = await responsePromise;
    expect(response.status()).toBe(200);
    const submitted = response.request().postDataJSON() as { idempotency_key: string };
    const key = submitted.idempotency_key;
    expect(key).toBeTruthy();
    if (expectedDestinationId) {
      expect(submitted).toMatchObject({ structured_action: {
        action_type: 'move', params: { target_location_id: expectedDestinationId },
      } });
    }
    await expect(async () => {
      const status = await page.evaluate(async ({ id, requestKey }) => {
        const token = window.localStorage.getItem('access_token');
        const reply = await fetch(`/game/sessions/${id}/turn-status?idempotency_key=${encodeURIComponent(requestKey)}`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (!reply.ok) throw new Error(`Owner receipt lookup failed: ${reply.status}`);
        return reply.json();
      }, { id: sessionId, requestKey: key }) as Pick<TurnStatusResponse, 'status'> & { result: PublicTurnReceipt | null };
      expect(status.status).toBe('committed');
      expect(status.result?.validation_passed).toBe(true);
      final = status.result;
    }).toPass({ timeout: 90000 });
    // Committed elapsed time is immutable: a mismatch is a failure, not a poll.
    expect(final).toMatchObject({ time_advance_result: { actual_elapsed_minutes: step.minutes } });
  }
  expect(final).toMatchObject({ content_outcome: { status: 'succeeded', reason: 'delivered_in_time', tick: outcomeTick } });
  await expect(page.getByTestId('terminal-outcome')).toContainText('delivered_in_time');
  await expect(page.getByTestId('start-another-game')).toBeEnabled();
  await page.reload();
  await expect(page.getByTestId('terminal-outcome')).toContainText('delivered_in_time');
  await expect(page.getByTestId('start-another-game')).toBeEnabled();
  await expect(page.getByTestId('action-input')).toHaveCount(0);
}
