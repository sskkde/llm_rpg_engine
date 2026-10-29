import { defineConfig, devices } from '@playwright/test';

/**
 * Playwright configuration for E2E testing
 * @see https://playwright.dev/docs/test-configuration
 */
const externalServer = process.env.PLAYWRIGHT_EXTERNAL_SERVER === '1';
const mvpAcceptance = process.env.MVP_E2E === '1';
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? 'http://127.0.0.1:3000';

export default defineConfig({
  testDir: './e2e',
  fullyParallel: !mvpAcceptance,
  forbidOnly: !!process.env.CI,
  retries: mvpAcceptance ? 0 : process.env.CI ? 2 : 0,
  workers: mvpAcceptance ? 1 : process.env.CI ? 1 : undefined,
  reporter: 'list',
  timeout: mvpAcceptance ? 130000 : 30000,
  use: {
    baseURL,
    trace: mvpAcceptance ? 'off' : 'on-first-retry',
    screenshot: mvpAcceptance ? 'off' : 'only-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
    {
      name: 'Mobile Chrome',
      use: { ...devices['Pixel 5'] },
    },
    {
      name: 'Mobile Safari',
      use: { ...devices['iPhone 13'] },
    },
    {
      name: 'Tablet',
      use: { ...devices['iPad Pro 11'] },
    },
  ],
  webServer: externalServer ? undefined : {
    command: 'npm run dev -- --hostname 127.0.0.1 --port 3000',
    url: baseURL,
    reuseExistingServer: !process.env.CI,
    timeout: 120000,
  },
});
