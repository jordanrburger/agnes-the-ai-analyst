import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, type UserConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { tanstackRouter } from '@tanstack/router-plugin/vite'
import { routeSkeletonKinds } from '../build-plugins/page-skeleton'
import { dropRemoteFontFacesPostcss } from '../build-plugins/drop-remote-font-faces'
import { scopeDesignTokensPostcss } from '../build-plugins/scope-design-tokens'
import { leaveInPlace } from './leaveInPlace'

const webRoot = fileURLToPath(new URL('../..', import.meta.url))
const here = (file: string) => fileURLToPath(new URL(file, import.meta.url))
const outDir = process.env.PROTOTYPE_ARTIFACT_OUT ?? join(tmpdir(), 'agnes-prototype-artifact')

const replayConfig: UserConfig = {
  root: webRoot,
  publicDir: false,
  build: {
    outDir: `${outDir}/replay`,
    emptyOutDir: true,
    minify: true,
    lib: { entry: here('./replay.ts'), formats: ['iife'], name: 'agnesPrototypeReplay' },
  },
}

const appConfig: UserConfig = {
  root: webRoot,
  publicDir: false,
  plugins: [
    leaveInPlace(),
    tanstackRouter({ target: 'react', autoCodeSplitting: false }),
    react(),
    routeSkeletonKinds(),
  ],
  base: './',
  css: { postcss: { plugins: [scopeDesignTokensPostcss(), dropRemoteFontFacesPostcss()] } },
  build: {
    outDir: `${outDir}/app`,
    emptyOutDir: true,
    cssCodeSplit: false,
    assetsInlineLimit: (file) => !file.endsWith('.wasm'),
    modulePreload: false,
    chunkSizeWarningLimit: 100_000,
    rollupOptions: {
      input: { main: here('./main.tsx') },
      output: {
        inlineDynamicImports: true,
        entryFileNames: 'app.js',
        assetFileNames: '[name][extname]',
      },
    },
  },
}

export default defineConfig(({ mode }) => (mode === 'replay' ? replayConfig : appConfig))
