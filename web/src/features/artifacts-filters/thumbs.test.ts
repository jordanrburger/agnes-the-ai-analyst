import { describe, expect, it } from 'vitest'
import { bundleChanges, bundleChunks, pickWidth, settleChanges } from './thumbs'

const thumb = (sha: string, widths = [480, 240]) => ({
  widths,
  sha: Object.fromEntries(widths.map((w) => [String(w), `${sha}-${w}`])),
  placeholder: 'data:',
})

describe('thumbnail bundles', () => {
  it('picks one width from the card width and the screen density', () => {
    expect(pickWidth([480, 240], 300, 2)).toBe(480)
    expect(pickWidth([480, 240], 120, 2)).toBe(240)
    expect(pickWidth([480, 240], 300, 3)).toBe(480)
    expect(pickWidth([], 300, 1)).toBeNull()
  })

  it('asks for at most 50 sorted ids per bundle and skips cards without a copy', () => {
    const items = Array.from({ length: 120 }, (_, i) => ({
      id: `a${String(i).padStart(3, '0')}`,
      thumb: i === 5 ? null : thumb(`s${i}`),
    }))
    const chunks = bundleChunks([[...items].reverse()], 300, 2)
    expect(chunks.map((chunk) => chunk.ids.length)).toEqual([50, 50, 19])
    expect(chunks[0]?.ids).toEqual([...(chunks[0]?.ids ?? [])].sort())
    expect(chunks.flatMap((chunk) => chunk.ids)).not.toContain('a005')
  })

  it('keeps the bundle of an earlier page the same when a later page loads', () => {
    const page = (from: number) =>
      Array.from({ length: 50 }, (_, i) => ({
        id: `p${from + i}`,
        thumb: (from + i) % 3 === 0 ? null : thumb(`s${from + i}`),
      }))
    const first = bundleChunks([page(0)], 300, 2)
    const both = bundleChunks([page(0), page(50)], 300, 2)
    expect(both[0]).toEqual(first[0])
    expect(both).toHaveLength(2)
  })

  it('gives a card that lacks the usual width a bundle of a width it has', () => {
    const chunks = bundleChunks(
      [
        [
          { id: 'a', thumb: thumb('x', [640, 480, 240]) },
          { id: 'b', thumb: thumb('y') },
        ],
      ],
      300,
      2,
    )
    expect(chunks.map((chunk) => [chunk.width, chunk.ids])).toEqual([
      [640, ['a']],
      [480, ['b']],
    ])
  })

  it('reports ids the bundle left out and hashes newer than the list', () => {
    const chunk = { width: 480, ids: ['a', 'b', 'c'], shas: 'sa,sb,sc' }
    const found = bundleChanges('list', chunk, { a: { sha: 'sa' }, c: { sha: 'new' } })
    expect(found.omitted).toEqual(['b'])
    expect(found.present).toEqual(['a', 'c'])
    expect(found.changes.map((change) => change.id)).toEqual(['b', 'c'])
  })

  it('refreshes again when an artifact is left out after it came back, but not twice in a row', () => {
    const chunk = { width: 480, ids: ['a'], shas: 'sa' }
    const listed = new Set(['a'])
    const reported = new Map<string, string>()
    const gone = bundleChanges('list', chunk, {})
    expect(settleChanges(reported, gone.changes, new Set(gone.present), listed)).toBe(true)
    expect(settleChanges(reported, gone.changes, new Set(gone.present), listed)).toBe(false)
    const back = bundleChanges('list', chunk, { a: { sha: 'sa' } })
    expect(settleChanges(reported, back.changes, new Set(back.present), listed)).toBe(false)
    expect(settleChanges(reported, gone.changes, new Set(gone.present), listed)).toBe(true)
    const other = bundleChanges('space', chunk, {})
    expect(settleChanges(reported, other.changes, new Set(other.present), listed)).toBe(true)
  })
})
