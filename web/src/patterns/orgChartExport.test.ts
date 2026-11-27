import { describe, expect, it } from 'vitest'
import {
  EXPORT_MAX_SIDE,
  escapeXml,
  exportExtent,
  exportSize,
  fitText,
  initialsOf,
  layoutToSvg,
  cropLayout,
  exportChoiceProblem,
  exportSelection,
  type ExportCard,
  type ExportChoice,
  type ExportPalette,
} from './orgChartExport'
import { layoutOrgChart, type LayoutTree } from './orgChartLayout'

const palette: ExportPalette = {
  background: '#eee',
  surface: '#fff',
  accentSoft: '#ddf',
  selected: '#def',
  border: '#ccc',
  borderStrong: '#999',
  accent: '#06f',
  text: '#111',
  muted: '#666',
  warning: '#a50',
  font: 'sans-serif',
}

const tree: LayoutTree = {
  nodes: new Map([
    ['a', { childCount: 2, missing: 0, group: undefined }],
    ['b', { childCount: 0, missing: 0, group: undefined }],
    ['c', { childCount: 0, missing: 0, group: undefined }],
  ]),
  children: new Map([['a', ['b', 'c']]]),
  roots: ['a'],
}

describe('export', () => {
  it('sizes the picture to the chart at twice the scale and caps a huge one', () => {
    expect(exportSize({ width: 1000, height: 600 })).toMatchObject({
      width: 1000,
      height: 600,
      scale: 2,
      pixelWidth: 2000,
      pixelHeight: 1200,
    })
    const huge = exportSize({ width: 40000, height: 3000 })
    expect(huge.pixelWidth).toBeLessThanOrEqual(EXPORT_MAX_SIDE)
    expect(huge.width).toBe(40000)
    expect(huge.readable).toBe(false)
    expect(exportSize({ width: 1000, height: 600 }).readable).toBe(true)
    const tall = exportSize({ width: 30000, height: 30000 })
    expect(tall.pixelWidth * tall.pixelHeight).toBeLessThanOrEqual(48_000_000)
    const wide = exportSize({ width: 400000, height: 3000 })
    expect(wide.pixelWidth).toBeLessThanOrEqual(EXPORT_MAX_SIDE)
    expect(wide.readable).toBe(false)
  })

  it('writes one rect per card at the size of the layout, with the inked path', () => {
    const layout = layoutOrgChart({ tree, isOpen: () => true, hasMoreAtTop: false })
    const cards = new Map(
      ['a', 'b', 'c'].map((id) => [id, { title: `Name <${id}>`, initials: id.toUpperCase() }]),
    )
    const svg = layoutToSvg({
      layout,
      density: 'detailed',
      palette,
      cards,
      frames: new Map(),
      more: new Map(),
      ink: new Set(['a', 'b']),
      title: 'Lines & people',
    })
    expect(svg).toContain(`width="${layout.width}" height="${layout.height}"`)
    expect(svg.match(/rx="10"/g)).toHaveLength(3)
    expect(svg).toContain('Name &lt;a&gt;')
    expect(svg).toContain('Lines &amp; people')
    expect(svg.match(/stroke="#06f" stroke-width="1.5"/g)).toHaveLength(1)
  })

  it('draws the dots of a card in their slots and a key under the chart only when given', () => {
    const layout = layoutOrgChart({ tree, isOpen: () => true, hasMoreAtTop: false })
    const source = {
      layout,
      density: 'detailed' as const,
      palette,
      frames: new Map(),
      more: new Map(),
      ink: new Set<string>(),
      title: 'Chart',
    }
    const plain = new Map<string, ExportCard>(
      ['a', 'b', 'c'].map((id) => [id, { title: id, initials: id }]),
    )
    const read = (markup: string) => ({
      text: markup.replace(/<[^>]+>/g, ''),
      fills: new Set(Array.from(markup.matchAll(/fill="([^"]+)"/g), (match) => match[1])),
      height: Number(/<svg[^>]* height="(\d+(?:\.\d+)?)"/.exec(markup)?.[1]),
    })
    const bare = read(layoutToSvg({ ...source, cards: plain }))
    expect(bare.text).not.toContain('Groups')
    expect(bare.fills.has('#f00')).toBe(false)
    expect(bare.height).toBe(layout.height)
    const cards = new Map([
      ...plain,
      ['a', { title: 'a', initials: 'a', dots: ['#f00', null, '#0f0'] }],
    ])
    const svg = layoutToSvg({
      ...source,
      cards,
      key: {
        title: 'Groups',
        rows: [
          { label: 'Platform guild', colour: '#f00', detail: '12 members' },
          { label: 'CS leads', colour: '#0f0' },
        ],
      },
    })
    const keyed = read(svg)
    expect(keyed.text).toContain('Platform guild · 12 members')
    expect(keyed.text).toContain('CS leads')
    expect(keyed.fills.has('#f00') && keyed.fills.has('#0f0')).toBe(true)
    expect(keyed.height).toBe(exportExtent(layout, { rows: [0, 1] }).height)
    expect(keyed.height).toBeGreaterThan(layout.height)
    const narrow = read(
      layoutToSvg({
        ...source,
        layout: { ...layout, width: 272 },
        cards,
        key: {
          title: 'Groups',
          rows: [
            { label: 'Platform guild', colour: '#f00', detail: 'first 2,000 of 3,214 members' },
          ],
        },
      }),
    )
    expect(narrow.text).toContain('Platform guild')
  })

  it('escapes, shortens and takes initials', () => {
    expect(escapeXml('a & "b" <c>')).toBe('a &amp; &quot;b&quot; &lt;c&gt;')
    expect(fitText('Short', 200, 13)).toBe('Short')
    expect(fitText('A very long job title indeed', 80, 13).endsWith('…')).toBe(true)
    expect(initialsOf('Ana Novak (you)')).toBe('AN')
    expect(initialsOf('prince')).toBe('PR')
    expect(initialsOf('')).toBe('?')
  })
})

const all: ExportChoice = {
  format: 'png',
  scope: 'all',
  agents: true,
  photos: false,
  onlyHighlighted: false,
  transparent: false,
}

describe('export choices', () => {
  const layout = layoutOrgChart({ tree, isOpen: () => true, hasMoreAtTop: false })
  const nodes = new Map([
    ['a', { muted: true }],
    ['b', { muted: false }],
    ['c', { muted: true, kind: 'accent' as const }],
  ])
  const everything = { x: 0, y: 0, width: layout.width, height: layout.height }

  it('picks a branch from the selected card down', () => {
    const branch = { ...all, scope: 'branch' as const }
    expect([...exportSelection(layout, nodes, branch, everything, 'b')]).toEqual(['b'])
    expect(new Set(exportSelection(layout, nodes, branch, everything, 'a'))).toEqual(
      new Set(['a', 'b', 'c']),
    )
  })

  it('picks only the cards on screen', () => {
    const a = layout.byId.get('a')!
    const view = { x: a.x, y: a.y, width: a.w, height: a.h }
    expect([...exportSelection(layout, nodes, { ...all, scope: 'view' }, view)]).toEqual(['a'])
  })

  it('keeps highlighted cards with the path to them, and leaves agents out when asked', () => {
    const lit = { ...all, onlyHighlighted: true }
    expect(new Set(exportSelection(layout, nodes, lit, everything))).toEqual(new Set(['a', 'b']))
    expect(exportSelection(layout, nodes, { ...all, agents: false }, everything).has('c')).toBe(
      false,
    )
  })

  it('says why a choice cannot run', () => {
    const size = exportSize(layout)
    expect(exportChoiceProblem({ ...all, onlyHighlighted: true }, { lensOn: false, size })).toBe(
      'Turn on a view first to export only the highlighted cards.',
    )
    expect(exportChoiceProblem({ ...all, scope: 'branch' }, { lensOn: true, size })).toBe(
      'Pick a person first to export their branch.',
    )
    const huge = exportSize({ width: EXPORT_MAX_SIDE * 40, height: 400 })
    expect(exportChoiceProblem(all, { lensOn: false, size: huge })).toBe(
      'This chart is too large for a PNG. Export it as SVG instead.',
    )
    expect(exportChoiceProblem(all, { lensOn: false, size })).toBeUndefined()
    expect(exportChoiceProblem(all, { lensOn: true, size, picked: 0 })).toBe(
      'Nothing to export with these choices. Pick what to export or what to include.',
    )
  })

  it('crops the layout to the picked cards', () => {
    const b = layout.byId.get('b')!
    const cropped = cropLayout(layout, new Set(['b']), 24)
    expect(cropped.boxes.map((box) => box.id)).toEqual(['b'])
    expect(cropped.links).toEqual([])
    expect(cropped.byId.get('b')).toMatchObject({ x: 24, y: 24, w: b.w, h: b.h })
    expect([cropped.width, cropped.height]).toEqual([b.w + 48, b.h + 48])
  })

  it('draws a muted card faded, a warning note in its tone and no ground when transparent', () => {
    const cards = new Map([
      ['a', { title: 'Ann', initials: 'AN', muted: true }],
      ['b', { title: 'Bo', initials: 'BO', note: 'Manager is gone', noteTone: 'warning' as const }],
    ])
    const svg = layoutToSvg({
      layout,
      density: 'detailed',
      palette,
      cards,
      frames: new Map(),
      more: new Map(),
      ink: new Set(),
      title: 'Chart',
      transparent: true,
    })
    expect(svg).toContain('opacity="0.45"')
    expect(svg).toContain('fill="#a50"')
    expect(svg).not.toContain('fill="#eee"')
  })
})
