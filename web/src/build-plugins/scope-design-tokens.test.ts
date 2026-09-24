import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import postcss from 'postcss'
import { describe, expect, it } from 'vitest'
import { scopeDesignTokensPostcss, scopeRootSelector } from './scope-design-tokens'

const require_ = createRequire(import.meta.url)
const DESIGN_CSS = require_.resolve('@keboola/design/styles/compiled')
// Vitest's root is web/, so the legacy sheet sits one level up.
const LEGACY_CSS = resolve(process.cwd(), '../app/web/static/css/design-tokens.css')

const run = (css: string, from: string) =>
  postcss([scopeDesignTokensPostcss()]).process(css, { from }).css

describe('scopeRootSelector', () => {
  it('replaces :root with the SPA subtree', () => {
    expect(scopeRootSelector(':root')).toBe('#agnes-spa, .tailwindcss-preflight')
  })

  it('keeps :host, which addresses a shadow root and never the legacy document', () => {
    expect(scopeRootSelector(':root,:host')).toBe('#agnes-spa, .tailwindcss-preflight, :host')
  })
})

describe('scopeDesignTokensPostcss', () => {
  it('scopes the design system’s token block', () => {
    expect(run(':root{--border:229 231 235}', DESIGN_CSS)).toBe(
      '#agnes-spa, .tailwindcss-preflight{--border:229 231 235}',
    )
  })

  it('leaves a :root block that is ours alone', () => {
    const css = ':root{--spa-gap:8px}'
    expect(run(css, '/repo/web/src/styles.css')).toBe(css)
  })

  it('leaves the design system with no :root rule at all', () => {
    const css = readFileSync(DESIGN_CSS, 'utf8')
    expect(css).toMatch(/(^|[}\s;]):root\s*[,{]/)
    expect(run(css, DESIGN_CSS)).not.toMatch(/(^|[}\s;]):root\s*[,{]/)
  })

  it('names tokens the legacy stylesheets already own on :root', () => {
    // The collision is the whole reason for this plugin: same name, different
    // format. A legacy rule reading one of these would substitute bare channels
    // where a color belongs, and be dropped as invalid at computed-value time.
    const declared = (file: string) =>
      new Set(readFileSync(file, 'utf8').match(/--[\w-]+(?=\s*:)/g) ?? [])
    const design = declared(DESIGN_CSS)
    const overlap = [...declared(LEGACY_CSS)].filter((name) => design.has(name))
    expect(overlap).toEqual(expect.arrayContaining(['--border', '--primary', '--background']))
  })
})
