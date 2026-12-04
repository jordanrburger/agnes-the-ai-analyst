import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import { pageSkeletonHtml, routeSkeletonKinds } from './src/build-plugins/page-skeleton'
import { dropRemoteFontFacesPostcss } from './src/build-plugins/drop-remote-font-faces'
import { scopeDesignTokensPostcss } from './src/build-plugins/scope-design-tokens'

// `base` matches SPA_PUBLIC_BASE in app/web/spa.py. It applies in dev too, so the
// dev-server URLs the shell emits are `<dev>/static/spa/@vite/client` etc.
const domTestsInTs = [
  'src/patterns/chartMeasureHost.test.ts',
  'src/artifact-review-helper.test.ts',
  'src/artifact-view-bridge.test.ts',
  'src/features/notifications/railBadges.test.ts',
  'src/features/wallet/overview/spend.test.ts',
  'src/chrome/agentAvatars.test.ts',
  'src/features/library/library.test.ts',
  'src/patterns/savedViews.test.ts',
  'src/patterns/askHandoff.test.ts',
  'src/features/data-app-view/askHistory.test.ts',
  'src/features/data-app-view/askDockPrefs.test.ts',
  'src/features/data-app-view/model.test.ts',
]

export default defineConfig({
  plugins: [
    tanstackRouter({
      target: 'react',
      autoCodeSplitting: true,
    }),
    react(),
    pageSkeletonHtml(),
    routeSkeletonKinds(),
  ],
  base: '/static/spa/',
  css: { postcss: { plugins: [scopeDesignTokensPostcss(), dropRemoteFontFacesPostcss()] } },
  build: {
    manifest: true,
    outDir: '../app/web/static/spa',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main: 'src/main.tsx',
        'space-map': 'src/reader/space-map/main.tsx',
        'page-map': 'src/reader/page-map/main.tsx',
      },
    },
  },
  server: { port: 5173, strictPort: true, origin: 'http://localhost:5173' },
  test: {
    env: { AGNES_REPO_ROOT: fileURLToPath(new URL('..', import.meta.url)) },
    server: { deps: { inline: [/@keboola\/design/, '@keboola/tailwind-config'] } },
    projects: [
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          setupFiles: ['./src/test-quarantine.ts'],
          include: ['src/**/*.test.ts', 'gates/lib/*.test.ts'],
          exclude: domTestsInTs,
          testTimeout: 15000,
        },
      },
      {
        extends: true,
        test: {
          name: 'jsdom',
          environment: 'jsdom',
          setupFiles: ['./src/test-quarantine.ts', './src/test-setup.ts'],
          include: ['src/**/*.test.tsx', ...domTestsInTs],
          testTimeout: 15000,
        },
      },
    ],
  },
})
