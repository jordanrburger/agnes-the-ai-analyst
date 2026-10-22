import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import { pageSkeletonHtml } from './src/build-plugins/page-skeleton'
import { dropRemoteFontFacesPostcss } from './src/build-plugins/drop-remote-font-faces'
import { scopeDesignTokensPostcss } from './src/build-plugins/scope-design-tokens'

// `base` matches SPA_PUBLIC_BASE in app/web/spa.py. It applies in dev too, so the
// dev-server URLs the shell emits are `<dev>/static/spa/@vite/client` etc.
const domTestsInTs = [
  'src/artifact-review-helper.test.ts',
  'src/features/notifications/railBadges.test.ts',
  'src/features/wallet/overview/spend.test.ts',
  'src/islands/agent-avatar/main.test.ts',
  'src/features/library/library.test.ts',
  'src/patterns/savedViews.test.ts',
  'src/patterns/askHandoff.test.ts',
]

export default defineConfig({
  plugins: [
    tanstackRouter({
      target: 'react',
      autoCodeSplitting: true,
    }),
    react(),
    pageSkeletonHtml(),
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
        // Widget islands (ADR-FE-7) — each also listed in app/web/spa.py::ISLAND_ENTRIES.
        'deck-preview': 'src/islands/deck-preview/main.tsx',
        'agent-conversation': 'src/islands/agent-conversation/main.tsx',
        'share-request-review': 'src/islands/share-request-review/main.tsx',
        'share-dialog': 'src/islands/share-dialog/main.tsx',
        'decision-panel': 'src/islands/decision-panel/main.tsx',
        'transcript-items': 'src/islands/transcript-items/main.tsx',
        'agent-avatar': 'src/islands/agent-avatar/main.ts',
        'thinking-orb': 'src/islands/thinking-orb/main.tsx',
        'ask-anywhere': 'src/islands/ask-anywhere/main.ts',
        'chat-starters': 'src/islands/chat-starters/main.ts',
        'run-cards': 'src/islands/run-cards/main.tsx',
        'agent-panel': 'src/islands/agent-panel/main.tsx',
        'artifact-reading': 'src/islands/artifact-reading/main.tsx',
      },
    },
  },
  server: { port: 5173, strictPort: true, origin: 'http://localhost:5173' },
  test: {
    server: { deps: { inline: [/@keboola\/design/, '@keboola/tailwind-config'] } },
    projects: [
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          include: ['src/**/*.test.ts', 'gates/lib/*.test.ts'],
          exclude: domTestsInTs,
        },
      },
      {
        extends: true,
        test: {
          name: 'jsdom',
          environment: 'jsdom',
          setupFiles: ['./src/test-setup.ts'],
          include: ['src/**/*.test.tsx', ...domTestsInTs],
        },
      },
    ],
  },
})
