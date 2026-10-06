import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { scopeDesignTokensPostcss } from '../src/build-plugins/scope-design-tokens'

const repoRoot = fileURLToPath(new URL('../..', import.meta.url))

export default defineConfig({
  plugins: [react()],
  css: { postcss: { plugins: [scopeDesignTokensPostcss()] } },
  build: { sourcemap: false },
  server: { fs: { allow: [repoRoot] } },
})
