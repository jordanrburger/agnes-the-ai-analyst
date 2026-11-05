import { render } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { KindGlyph } from './KindGlyph'

const STATIC = join(__dirname, '..', '..', '..', 'app', 'web', 'static', 'js', 'kind_glyph.js')
const ICONS = join(__dirname, '..', '..', '..', 'app', 'web', 'templates', 'macros', '_icon.html')
const SET = join(__dirname, '..', '..', '..', 'app', 'web', 'static', 'js', 'agnes_icons.js')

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

function agnes(name: string): string {
  const match = new RegExp(`\\n  "${name}": '(<svg.*?</svg>)'`).exec(readFileSync(SET, 'utf8'))
  if (!match?.[1]) throw new Error(`no ${name} icon in agnes_icons.js`)
  return match[1]
}

function rendered(kind: Parameters<typeof KindGlyph>[0]['kind']): string {
  const { container } = render(<KindGlyph kind={kind} />)
  return container.innerHTML
}

describe('KindGlyph', () => {
  it.each([
    ['group', 'group'],
    ['doc', 'file'],
    ['plugins', 'plugin'],
    ['memory', 'memory'],
    ['agent', 'agents'],
    ['data', 'data'],
    ['library', 'collection'],
    ['collection', 'folder'],
    ['connection', 'connection'],
    ['app', 'app'],
    ['recipe', 'recipe'],
    ['skill', 'skill'],
    ['table', 'table'],
    ['metrics', 'metrics'],
    ['certified', 'certified'],
  ] as const)(
    'draws %s as the Agnes icon %s, the same drawing the server pages use',
    (kind, name) => {
      expect(describeSvg(rendered(kind))).toEqual(describeSvg(agnes(name)))
    },
  )

  it('draws metric as kind_glyph.js draws definitions', () => {
    expect(describeSvg(rendered('metric'))).toEqual(describeSvg(legacy('definitions')))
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
