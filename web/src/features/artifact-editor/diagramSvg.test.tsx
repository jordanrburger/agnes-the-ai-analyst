import { describe, expect, it } from 'vitest'
import cases from '../../../../tests/fixtures/diagram_svg_cases.json'
import outputs from '../../../../tests/fixtures/diagram_svg_outputs.json'
import { parseFigure, sanitizeSvg } from './diagramSvg'

interface Case {
  name: string
  svg: string
  valid: boolean
  contains?: string[]
  absent?: string[]
  repeat?: [string, number] | [string, number, string]
}

function expand(entry: Case): string {
  if (!entry.repeat) return entry.svg
  const [filler, count, closer] = entry.repeat
  return entry.svg
    .replace('{{R}}', filler.repeat(count))
    .replace('{{C}}', (closer ?? '').repeat(count))
}

const SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 300" width="760" height="300">' +
  '<defs><marker id="d1-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">' +
  '<path d="M0 0L10 5L0 10z" fill="#666666"/></marker></defs>' +
  '<line x1="1" y1="1" x2="9" y2="9" stroke="#666666" marker-end="url(#d1-arrow)"/>' +
  '<text x="1" y="1">Kotel</text></svg>'

function figure(caption: string, svg = SVG): string {
  return `<figure class="agnes-diagram" data-agnes-diagram="1"><figcaption>${caption}</figcaption>${svg}</figure>`
}

describe('diagram svg checks shared with the server', () => {
  it.each(cases as Case[])('$name', (entry) => {
    const result = sanitizeSvg(expand(entry))
    expect(result.ok).toBe(entry.valid)
    if (!result.ok) return
    for (const needle of entry.contains ?? []) expect(result.svg).toContain(needle)
    for (const needle of entry.absent ?? []) expect(result.svg).not.toContain(needle)
    expect(result.svg.startsWith('<svg xmlns="http://www.w3.org/2000/svg" viewBox=')).toBe(true)
  })
})

describe('what the server builds', () => {
  it.each(Object.entries(outputs as Record<string, string>))('%s is shown', (_name, raw) => {
    const shown = parseFigure(raw)
    expect(shown).not.toBeNull()
    expect(shown?.caption).toBe('Parní & <stroj> č')
  })
})

describe('the canonical figure', () => {
  it('shows a canonical figure as a data-uri picture with the caption', () => {
    const shown = parseFigure(figure('Parní stroj &amp; kotel'))
    expect(shown?.caption).toBe('Parní stroj & kotel')
    expect(shown?.src.startsWith('data:image/svg+xml;charset=utf-8,')).toBe(true)
    expect(decodeURIComponent(shown?.src ?? '')).toContain('Kotel')
  })

  it('accepts one trailing newline', () => {
    expect(parseFigure(`${figure('A')}\n`)).not.toBeNull()
  })

  it.each([
    ['another class', figure('A').replace('agnes-diagram', 'other')],
    ['a missing marker attribute', figure('A').replace(' data-agnes-diagram="1"', '')],
    ['extra attributes', figure('A').replace('<figure ', '<figure onclick="x" ')],
    ['a markup caption', figure('<b>A</b>')],
    ['an entity caption', figure('A &copy; B')],
    ['an empty caption', figure('')],
    ['a long caption', figure('x'.repeat(201))],
    ['text after the figure', `${figure('A')}<p>x</p>`],
    ['a standalone svg', SVG],
    ['a script inside the svg', figure('A', SVG.replace('<text', '<script>x</script><text'))],
    ['an event handler', figure('A', SVG.replace('<line ', '<line onload="x" '))],
    ['a blank line inside', figure('A').replace('<text', '\n\n<text')],
  ])('keeps %s as source', (_name, raw) => {
    expect(parseFigure(raw)).toBeNull()
  })

  it('never builds the picture from the stored bytes', () => {
    const noisy = figure('A', SVG.replace('<line ', '<line   stroke-width = "1"   '))
    const shown = parseFigure(noisy)
    expect(shown?.svg).not.toContain('   ')
  })
})
