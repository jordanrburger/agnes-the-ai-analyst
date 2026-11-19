import { describe, expect, it } from 'vitest'
import { bundleChunks, pickWidth } from './thumbs'

const thumb = (sha: string) => ({
  widths: [480, 240],
  sha: { '480': sha, '240': sha },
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
    const chunks = bundleChunks([...items].reverse(), 480)
    expect(chunks.map((chunk) => chunk.ids.length)).toEqual([50, 50, 19])
    expect(chunks[0]?.ids).toEqual([...(chunks[0]?.ids ?? [])].sort())
    expect(chunks.flatMap((chunk) => chunk.ids)).not.toContain('a005')
  })
})
