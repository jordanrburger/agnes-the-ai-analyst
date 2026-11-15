import { describe, expect, it } from 'vitest'
import {
  EXPORT_MAX_SIDE,
  escapeXml,
  exportSize,
  fitText,
  initialsOf,
  layoutToSvg,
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
    expect(svg.match(/stroke="#06f" stroke-width="2.5"/g)).toHaveLength(1)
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
