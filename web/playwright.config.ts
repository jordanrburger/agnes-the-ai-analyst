import { defineConfig } from '@playwright/test';

// The deterministic rendering contract every gate relies on. Change a value
// here and every baseline in gates/ changes with it — so do not.
export const GATE_CLOCK = new Date('2026-01-01T12:00:00Z');
export const BASE_URL =
  process.env.AGNES_GATES_BASE_URL ?? `http://127.0.0.1:${process.env.AGNES_GATES_PORT ?? '8000'}`;

export default defineConfig({
  testDir: './gates',
  testMatch: /.*\.spec\.ts/,
  fullyParallel: true,
  retries: 0,
  workers: process.env.CI ? 2 : 4,
  timeout: 60_000,
  outputDir: './gates/output/test-results',
  reporter: [['list'], ['html', { open: 'never', outputFolder: './gates/output/report' }]],
  use: {
    baseURL: BASE_URL,
    browserName: 'chromium',
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 1,
    reducedMotion: 'reduce',
    colorScheme: 'light',
    locale: 'en-US',
    timezoneId: 'UTC',
    ignoreHTTPSErrors: false,
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium' }],
});
