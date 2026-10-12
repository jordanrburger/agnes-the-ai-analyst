import { build } from 'esbuild'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const require = createRequire(import.meta.url)
const here = path.dirname(fileURLToPath(import.meta.url))
const outfile = path.resolve(here, '../../app/web/static/vendor/mermaid.min.js')
const GLOBAL = '__esbuild_esm_mermaid_nm'

await build({
  entryPoints: [require.resolve('mermaid')],
  outfile,
  bundle: true,
  minify: true,
  format: 'iife',
  globalName: `${GLOBAL}.mermaid`,
  legalComments: 'eof',
  footer: { js: `globalThis["mermaid"] = globalThis.${GLOBAL}["mermaid"].default;` },
  logLevel: 'info',
})
