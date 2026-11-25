import { describe, expect, it } from 'vitest'
import { acquireSlot, isDocument, slotState } from './ArtifactPreview'

describe('preview loading slots', () => {
  it('lets three load at a time and hands a freed slot to the next in line', () => {
    const frees: (() => void)[] = []
    const cancels = Array.from({ length: 5 }, () => acquireSlot((free) => frees.push(free)))
    expect(frees).toHaveLength(3)
    expect(slotState()).toEqual({ loading: 3, waiting: 2 })
    frees[0]!()
    expect(frees).toHaveLength(4)
    frees[0]!()
    expect(slotState()).toEqual({ loading: 3, waiting: 1 })
    cancels.forEach((cancel) => cancel())
    expect(slotState()).toEqual({ loading: 0, waiting: 0 })
  })

  it('never stalls when queued cards go away before their turn', () => {
    const frees: (() => void)[] = []
    const held = Array.from({ length: 3 }, () => acquireSlot((free) => frees.push(free)))
    const queued = Array.from({ length: 4 }, () => acquireSlot(() => {}))
    queued.forEach((cancel) => cancel())
    expect(slotState()).toEqual({ loading: 3, waiting: 0 })
    held.forEach((cancel) => cancel())
    let later = false
    const next = acquireSlot(() => {
      later = true
    })
    expect(later).toBe(true)
    next()
    expect(slotState()).toEqual({ loading: 0, waiting: 0 })
  })
})

describe('document or visual page', () => {
  const row = (head_source_type: 'markdown' | 'html' | null) =>
    ({ id: 'a', head_source_type }) as Parameters<typeof isDocument>[0]

  it('treats a Markdown head as a document', () => {
    expect(isDocument(row('markdown'))).toBe(true)
  })

  it('treats an HTML head, or an unknown one, as a visual page', () => {
    expect(isDocument(row('html'))).toBe(false)
    expect(isDocument(row(null))).toBe(false)
  })
})
