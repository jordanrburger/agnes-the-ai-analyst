import { defineConfig } from '@playwright/test'

// The deterministic rendering contract every gate relies on. Change a value
// here and every baseline in gates/ changes with it — so do not.
export const GATE_CLOCK = new Date('2026-01-01T12:00:00Z')
export const BASE_URL =
  process.env.AGNES_GATES_BASE_URL ?? `http://127.0.0.1:${process.env.AGNES_GATES_PORT ?? '8000'}`

export default defineConfig({
  testDir: './gates',
  testMatch: /.*\.spec\.ts/,
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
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
    // Partial raster lets the compositor reuse a tile it already rastered instead
    // of re-rastering it, and the two paths do not agree to the last bit: an
    // anti-aliased curve — a rounded corner, an icon stroke — comes out one LSB
    // apart depending on which path produced it. Nothing on the page changes, so
    // it is invisible under perceptual compare, but the selftest compares in
    // `'exact'` mode at zero tolerance and counts it. Measured over six renders of
    // one page, the rail's search pill flipped between two rasterizations at
    // random (`0 17 17 17 0` differing pixels); with partial raster off, every
    // page in the manifest is byte-identical render over render. This is the only
    // flag the gate sets, and it makes the capture deterministic rather than
    // tolerant — do not trade it for a diff allowance.
    launchOptions: { args: ['--disable-partial-raster'] },
  },
  // `instance-state` seeds what more than one page lists (see gates/instance.setup.ts), so no
  // page's render depends on which spec the runner scheduled first.
  projects: [
    { name: 'instance-state', testMatch: /instance\.setup\.ts/ },
    { name: 'chromium', dependencies: ['instance-state'] },
  ],
})
