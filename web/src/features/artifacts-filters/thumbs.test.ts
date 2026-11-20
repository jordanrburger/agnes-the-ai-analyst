import { describe, expect, it } from 'vitest'
import {
  CHUNK_SIZE,
  bundleChanges,
  bundleChunks,
  chunkWanted,
  pickWidth,
  withSeen,
  settleChanges,
} from './thumbs'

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

  it('cuts the cards into fixed chunks in list order, sorted ids each, skipping cards without a copy', () => {
    const items = Array.from({ length: 20 }, (_, i) => ({
      id: `a${String(i).padStart(3, '0')}`,
      thumb: i === 5 ? null : thumb(`s${i}`),
    }))
    const chunks = bundleChunks([[...items].reverse()], 300, 2)
    expect(chunks.map((chunk) => chunk.ids.length)).toEqual([CHUNK_SIZE, CHUNK_SIZE, 3])
    expect(chunks[0]?.at).toEqual(['a019', 'a018', 'a017', 'a016', 'a015', 'a014', 'a013', 'a012'])
    expect(chunks[0]?.ids).toEqual([...(chunks[0]?.ids ?? [])].sort())
    expect(chunks.flatMap((chunk) => chunk.ids)).not.toContain('a005')
  })

  it('keeps the same chunk urls when the same cards come back', () => {
    const items = Array.from({ length: 12 }, (_, i) => ({ id: `c${i}`, thumb: thumb(`s${i}`) }))
    const key = (chunks: ReturnType<typeof bundleChunks>) =>
      chunks.map((chunk) => [chunk.width, chunk.ids.join(','), chunk.shas])
    expect(key(bundleChunks([items], 300, 2))).toEqual(key(bundleChunks([[...items]], 300, 2)))
  })

  it('loads only the chunks holding a card that was on screen, or every chunk without an observer', () => {
    const items = Array.from({ length: 20 }, (_, i) => ({ id: `c${i}`, thumb: thumb(`s${i}`) }))
    const chunks = bundleChunks([items], 300, 2)
    expect(chunks.map((chunk) => chunkWanted(chunk, new Set(['c1', 'c9'])))).toEqual([
      true,
      true,
      false,
    ])
    expect(chunks.map((chunk) => chunkWanted(chunk, new Set()))).toEqual([false, false, false])
    expect(chunks.every((chunk) => chunkWanted(chunk, null))).toBe(true)
  })

  it('keeps every card once seen and the same set when nothing new came into view', () => {
    const first = withSeen(new Set(), ['a', 'b'])
    expect([...first].sort()).toEqual(['a', 'b'])
    expect(withSeen(first, ['b'])).toBe(first)
    expect([...withSeen(first, ['c'])].sort()).toEqual(['a', 'b', 'c'])
  })

  it('ties a space member picture to the space card it is drawn on', () => {
    const chunks = bundleChunks(
      [
        [
          { id: 'm1', thumb: thumb('a'), at: 'space' },
          { id: 'm2', thumb: thumb('b'), at: 'space' },
        ],
      ],
      120,
      2,
    )
    expect(chunks.map((chunk) => chunk.at)).toEqual([['space']])
    expect(chunks.map((chunk) => chunkWanted(chunk, new Set(['space'])))).toEqual([true])
    expect(chunks.map((chunk) => chunkWanted(chunk, new Set(['m1'])))).toEqual([false])
  })

  it('loads a member picture shown in two spaces when either space card is seen', () => {
    const chunks = bundleChunks(
      [
        [
          { id: 'm1', thumb: thumb('a'), at: 'space-a' },
          { id: 'm1', thumb: thumb('a'), at: 'space-b' },
        ],
      ],
      120,
      2,
    )
    expect(chunks.map((chunk) => chunk.ids)).toEqual([['m1']])
    expect(chunks.map((chunk) => chunkWanted(chunk, new Set(['space-b'])))).toEqual([true])
  })

  it('keeps the bundle of an earlier page the same when a later page loads', () => {
    const page = (from: number) =>
      Array.from({ length: 50 }, (_, i) => ({
        id: `p${from + i}`,
        thumb: (from + i) % 3 === 0 ? null : thumb(`s${from + i}`),
      }))
    const first = bundleChunks([page(0)], 300, 2)
    const both = bundleChunks([page(0), page(50)], 300, 2)
    expect(both.slice(0, first.length)).toEqual(first)
    expect(both).toHaveLength(first.length * 2)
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
