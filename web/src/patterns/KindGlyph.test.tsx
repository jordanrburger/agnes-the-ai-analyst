import { render } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { KindGlyph } from './KindGlyph'

const STATIC = join(__dirname, '..', '..', '..', 'app', 'web', 'static', 'js', 'kind_glyph.js')
const ICONS = join(__dirname, '..', '..', '..', 'app', 'web', 'templates', 'macros', '_icon.html')

function describeSvg(markup: string): string[] {
  const doc = new DOMParser().parseFromString(markup, 'image/svg+xml')
  return Array.from(doc.querySelectorAll('svg, svg *')).map((el) => {
    const attrs = Array.from(el.attributes)
      .map((attr) => `${attr.name}=${attr.value}`)
      .sort()
    return `${el.tagName} ${attrs.join(' ')}`
  })
}

function legacy(name: string): string {
  const source = readFileSync(STATIC, 'utf8')
  const match = new RegExp(`\\n  ${name}: '(<svg.*?</svg>)'`).exec(source)
  if (!match?.[1]) throw new Error(`no ${name} glyph in kind_glyph.js`)
  return match[1]
}

function rendered(kind: Parameters<typeof KindGlyph>[0]['kind']): string {
  const { container } = render(<KindGlyph kind={kind} />)
  return container.innerHTML
}

describe('KindGlyph', () => {
  it.each(['group', 'doc', 'plugins', 'memory', 'agent'] as const)(
    'draws %s exactly as kind_glyph.js does',
    (kind) => {
      expect(describeSvg(rendered(kind))).toEqual(describeSvg(legacy(kind)))
    },
  )

  it.each([
    ['connection', 'connection'],
    ['app', 'app'],
    ['collection', 'folder'],
    ['metric', 'definitions'],
  ] as const)('draws %s as kind_glyph.js draws %s', (kind, legacyName) => {
    expect(describeSvg(rendered(kind))).toEqual(describeSvg(legacy(legacyName)))
  })

  it('draws the neutral square for the unknown-kind fallback', () => {
    const fallback = /FALLBACK = '(<svg.*?<\/svg>)'/.exec(readFileSync(STATIC, 'utf8'))?.[1]
    expect(describeSvg(rendered('fallback'))).toEqual(describeSvg(fallback ?? ''))
  })

  it.each(['flag', 'bulb'] as const)('draws %s with the path ds.icon draws', (kind) => {
    const template = readFileSync(ICONS, 'utf8')
    const line = template.split('\n').find((row) => row.includes(`name == '${kind}'`)) ?? ''
    const path = /<path d="([^"]+)"/.exec(line)?.[1]
    expect(rendered(kind)).toContain(`d="${path}"`)
  })

  it('is decorative', () => {
    expect(rendered('doc')).toContain('aria-hidden="true"')
  })
})
