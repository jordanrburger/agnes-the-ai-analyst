import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import { pageSkeletonHtml } from './src/build-plugins/page-skeleton'
import { scopeDesignTokensPostcss } from './src/build-plugins/scope-design-tokens'

// `base` matches SPA_PUBLIC_BASE in app/web/spa.py. It applies in dev too, so the
// dev-server URLs the shell emits are `<dev>/static/spa/@vite/client` etc.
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
  css: { postcss: { plugins: [scopeDesignTokensPostcss()] } },
  build: {
    manifest: true,
    outDir: '../app/web/static/spa',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main: 'src/main.tsx',
        // Widget islands (ADR-FE-7) — each also listed in app/web/spa.py::ISLAND_ENTRIES.
        'deck-preview': 'src/islands/deck-preview/main.tsx',
        'share-request-review': 'src/islands/share-request-review/main.tsx',
        'share-dialog': 'src/islands/share-dialog/main.tsx',
        'decision-panel': 'src/islands/decision-panel/main.tsx',
      },
    },
  },
  server: { port: 5173, strictPort: true, origin: 'http://localhost:5173' },
  // Two projects: the 50 `.test.ts` files (pure logic) never touch the DOM, so
  // they run under `node` and skip jsdom setup; `.test.tsx` route/component
  // tests keep jsdom + Testing Library setup. A `.ts` test that needs a DOM
  // opts in with a per-file `// @vitest-environment jsdom` comment.
  test: {
    projects: [
      {
        extends: true,
        test: {
          name: 'node',
          environment: 'node',
          include: ['src/**/*.test.ts', 'gates/lib/*.test.ts'],
        },
      },
      {
        extends: true,
        test: {
          name: 'jsdom',
          environment: 'jsdom',
          setupFiles: ['./src/test-setup.ts'],
          include: ['src/**/*.test.tsx'],
        },
      },
    ],
  },
})
