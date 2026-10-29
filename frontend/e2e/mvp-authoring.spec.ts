import {randomUUID} from 'node:crypto';
import {expect, test} from '@playwright/test';
import {createSaveAndStartPublishedStory, playFastMvp, registerAndLogin} from './mvp-fixture';

type JsonObject = Record<string, unknown>;
type LoginResponse = {access_token: string; user?: {is_admin?: boolean}};
type DraftResponse = {id: string; title: string; revision: number; document: JsonObject; last_published_version_id?: string | null};
type PublishResponse = {version_id: string; revision: number};
type InstantiateResponse = {session_id: string};

function asJsonObject(value: unknown, label: string): JsonObject {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be a JSON object`);
  }
  return value as JsonObject;
}

function prepareUniqueDocument(raw: string, suffix: string): JsonObject {
  const document = asJsonObject(JSON.parse(raw) as unknown, 'MVP_E2E_DOCUMENT_JSON');
  const packFile = asJsonObject(document['pack.yaml'], 'pack.yaml');
  const worldFile = asJsonObject(document['world.yaml'], 'world.yaml');
  const world = asJsonObject(worldFile.world, 'world.yaml.world');
  const packageId = typeof packFile.id === 'string' ? packFile.id : 'qingyun_trial_mvp';
  const worldId = typeof world.id === 'string' ? world.id : 'qingyun_trial_world';
  packFile.id = `${packageId}_e2e_${suffix}`;
  packFile.name = `${typeof packFile.name === 'string' ? packFile.name : '青云试炼'} E2E ${suffix}`;
  world.id = `${worldId}_e2e_${suffix}`;
  return document;
}

function isApiResponse(response: {url(): string; request(): {method(): string}}, pathSuffix: string, method: string): boolean {
  return new URL(response.url()).pathname.endsWith(pathSuffix) && response.request().method() === method;
}

test('admin publishes a database draft and an ordinary player completes that exact version', async ({page, browser}, testInfo) => {
  test.skip(process.env.MVP_E2E !== '1', 'Requires MVP_E2E=1 and a configured real backend admin account.');
  test.setTimeout(130000);

  const username = process.env.MVP_E2E_ADMIN_USERNAME;
  const password = process.env.MVP_E2E_ADMIN_PASSWORD;
  const sourceDocumentJson = process.env.MVP_E2E_DOCUMENT_JSON;
  if (!username || !password || !sourceDocumentJson) {
    throw new Error('MVP_E2E=1 requires MVP_E2E_ADMIN_USERNAME, MVP_E2E_ADMIN_PASSWORD, and MVP_E2E_DOCUMENT_JSON.');
  }
  const suffix = randomUUID().replaceAll('-', '').slice(0, 12);
  const document = prepareUniqueDocument(sourceDocumentJson, suffix);
  const pack = asJsonObject(document['pack.yaml'], 'pack.yaml');
  const packageId = String(pack.id);
  const draftTitle = `MVP E2E 青云试炼 ${suffix}`;
  const locationName = `试炼山门-${suffix}`;
  const npcName = `静璃师姐-${suffix}`;

  // Authentication is real; only the returned token is copied into the browser
  // storage so the remainder of the test follows the same AdminRoute path as a user.
  await page.goto('/zh');
  const origin = new URL(page.url()).origin;
  const loginResponse = await page.request.post(`${origin}/auth/login`, {
    data: {username, password},
    timeout: 30000,
  });
  expect(loginResponse.status()).toBe(200);
  const login = await loginResponse.json() as LoginResponse;
  expect(login.access_token).toBeTruthy();
  expect(login.user?.is_admin).toBe(true);
  await page.evaluate((token) => window.localStorage.setItem('access_token', token), login.access_token);

  await page.goto('/zh/admin/content-packs');
  await expect(page.getByRole('heading', {name: 'MVP 数据库草稿编辑器'})).toBeVisible();

  const createResponsePromise = page.waitForResponse((response) => isApiResponse(response, '/admin/content-drafts', 'POST'));
  await page.getByRole('button', {name: '新建数据库草稿'}).click();
  const createResponse = await createResponsePromise;
  expect(createResponse.status()).toBe(201);
  const created = await createResponse.json() as DraftResponse;
  expect(created.id).toBeTruthy();
  expect(created.revision).toBe(1);
  await expect(page.getByText('草稿内容')).toBeVisible();

  await page.getByLabel('完整文档 JSON').fill(JSON.stringify(document, null, 2));
  await page.getByRole('button', {name: '应用完整文档 JSON'}).click();
  await page.getByLabel('草稿标题').fill(draftTitle);
  await page.getByLabel('地点 1 名称').fill(locationName);
  await page.getByLabel('NPC 1 名称').fill(npcName);

  const saveResponsePromise = page.waitForResponse((response) => isApiResponse(response, `/admin/content-drafts/${created.id}`, 'PUT'));
  await page.getByRole('button', {name: '保存草稿'}).click();
  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status()).toBe(200);
  const saved = await saveResponse.json() as DraftResponse;
  expect(saved.revision).toBe(2);
  expect(saved.title).toBe(draftTitle);
  expect(asJsonObject(saved.document['pack.yaml'], 'saved pack').id).toBe(packageId);
  const savedLocations = asJsonObject(saved.document['locations.yaml'], 'saved locations').locations as JsonObject[];
  const savedCharacters = asJsonObject(saved.document['characters.yaml'], 'saved characters').characters as JsonObject[];
  expect(savedLocations[0].name).toBe(locationName);
  expect(savedCharacters[0].name).toBe(npcName);

  // Reload and explicitly restore the newly saved draft through the real list/detail APIs.
  await page.reload();
  const draftButton = page.getByRole('button', {name: draftTitle});
  await expect(draftButton).toBeVisible();
  await expect(draftButton).toBeEnabled();
  const restoreResponsePromise = page.waitForResponse((response) => (
    isApiResponse(response, `/admin/content-drafts/${created.id}`, 'GET')
  ));
  await draftButton.click();
  const restoreResponse = await restoreResponsePromise;
  expect(restoreResponse.status()).toBe(200);
  const restored = await restoreResponse.json() as DraftResponse & {document: JsonObject};
  expect(restored.id).toBe(created.id);
  expect(asJsonObject(restored.document['pack.yaml'], 'restored pack').id).toBe(packageId);
  for (const filename of ['items.yaml', 'lore.yaml', 'interactions.yaml', 'beliefs.yaml', 'outcomes.yaml']) {
    expect(restored.document[filename]).toEqual(document[filename]);
  }
  await expect(page.getByLabel('草稿标题')).toHaveValue(draftTitle);
  await expect(page.getByLabel('内容包 ID')).toHaveValue(packageId);
  await expect(page.getByLabel('地点 1 名称')).toHaveValue(locationName);
  await expect(page.getByLabel('NPC 1 名称')).toHaveValue(npcName);

  const validateResponsePromise = page.waitForResponse((response) => (
    isApiResponse(response, `/admin/content-drafts/${created.id}/validate`, 'POST')
  ));
  await page.getByRole('button', {name: '保存并校验'}).click();
  const validateResponse = await validateResponsePromise;
  expect(validateResponse.status()).toBe(200);
  const diagnostics = await validateResponse.json() as {is_valid: boolean; issues: unknown[]};
  expect(diagnostics.is_valid).toBe(true);
  await expect(page.getByText('校验通过')).toBeVisible();

  const publishResponsePromise = page.waitForResponse((response) => (
    isApiResponse(response, `/admin/content-drafts/${created.id}/publish`, 'POST')
  ));
  const versionResponsePromise = page.waitForResponse((response) => (
    new URL(response.url()).pathname.startsWith('/admin/story-package-versions/')
      && response.request().method() === 'GET'
  ));
  await page.getByRole('button', {name: '发布不可变版本'}).click();
  const publishResponse = await publishResponsePromise;
  expect(publishResponse.status()).toBe(200);
  const publishRequest = publishResponse.request().postDataJSON() as {expected_revision: number};
  expect(publishRequest.expected_revision).toBe(2);
  const published = await publishResponse.json() as PublishResponse;
  expect(published.version_id).toBeTruthy();
  const versionResponse = await versionResponsePromise;
  expect(versionResponse.status()).toBe(200);
  const publishedVersion = await versionResponse.json() as {id: string; story_package_id: string; status: string};
  expect(publishedVersion.id).toBe(published.version_id);
  expect(publishedVersion.story_package_id).toBe(packageId);
  expect(publishedVersion.status).toBe('published');
  await expect(page.getByRole('region', {name: '已发布只读版本'})).toBeVisible();
  await expect(page.getByText(published.version_id)).toBeVisible();

  const instantiateResponsePromise = page.waitForResponse((response) => isApiResponse(response, '/sessions/instantiate', 'POST'));
  await page.getByRole('button', {name: '创建试玩链接'}).click();
  const instantiateResponse = await instantiateResponsePromise;
  expect(instantiateResponse.status()).toBe(201);
  const instantiateRequest = instantiateResponse.request().postDataJSON() as {
    story_package_id: string; version_id: string; runtime_mode: string;
  };
  expect(instantiateRequest).toEqual({
    story_package_id: packageId,
    version_id: published.version_id,
    runtime_mode: 'content_v1',
  });
  const playthrough = await instantiateResponse.json() as InstantiateResponse;
  expect(playthrough.session_id).toBeTruthy();
  const trialLink = page.getByRole('link', {name: '进入试玩会话'});
  await expect(trialLink).toHaveAttribute('href', new RegExp(`/game/${playthrough.session_id}$`));
  expect(playthrough.session_id).not.toBe('session-e2e');
  expect(packageId).toContain(`_e2e_${suffix}`);

  // A different authenticated player uses the exact version just authored in
  // the browser, not a separately seeded or API-only substitute version.
  const playerContext = await browser.newContext({
    baseURL: origin,
    viewport: page.viewportSize(),
    isMobile: testInfo.project.use.isMobile,
    hasTouch: testInfo.project.use.hasTouch,
    userAgent: testInfo.project.use.userAgent,
    deviceScaleFactor: testInfo.project.use.deviceScaleFactor,
  });
  try {
    const playerPage = await playerContext.newPage();
    await registerAndLogin(playerPage, 'mvp_authored');
    const isAdmin = await playerPage.evaluate(async () => {
      const token = window.localStorage.getItem('access_token');
      const response = await fetch('/auth/me', { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error('The ordinary player identity could not be verified.');
      return (await response.json()).is_admin;
    });
    expect(isAdmin).toBe(false);
    const playerSessionId = await createSaveAndStartPublishedStory(playerPage, published.version_id);
    expect(playerSessionId).not.toBe(playthrough.session_id);
    await playFastMvp(playerPage, playerSessionId);
  } finally {
    await playerContext.close();
  }
});
