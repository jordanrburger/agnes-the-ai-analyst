import { defineConfig } from '@playwright/test'
import base from './playwright.config'

export default defineConfig({
  ...base,
  testMatch: /.*\.nav\.ts/,
  fullyParallel: false,
  workers: 1,
  projects: undefined,
  outputDir: './gates/output/nav-results',
  reporter: [['list'], ['html', { open: 'never', outputFolder: './gates/output/nav-report' }]],
})
