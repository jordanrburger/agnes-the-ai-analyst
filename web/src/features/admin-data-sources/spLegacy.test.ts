import { describe, expect, it } from 'vitest'
import {
  EMPTY_SPLIT,
  consolidateBody,
  consolidatePreview,
  mergePreview,
  splitProblem,
} from './spLegacy'

describe('splitProblem', () => {
  it('refuses a part count out of range and two collection targets at once', () => {
    expect(splitProblem(EMPTY_SPLIT)).toBeNull()
    expect(splitProblem({ ...EMPTY_SPLIT, n: '51' })).not.toBeNull()
    expect(
      splitProblem({ ...EMPTY_SPLIT, collectionId: 'c1', collectionName: 'New' }),
    ).not.toBeNull()
  })
})

describe('consolidateBody', () => {
  it('targets an existing collection by id or a new one by name, never both', () => {
    expect(consolidateBody({ name: '', targetId: 'c1', siblings: true }, true)).toEqual({
      dry_run: true,
      include_split_siblings: true,
      target_collection_id: 'c1',
    })
    expect(typeof consolidateBody({ name: 'A', targetId: 'c1', siblings: false }, true)).toBe(
      'string',
    )
  })
})

describe('consolidatePreview', () => {
  it('refuses a fold whose sources hold a mirrored scope', () => {
    const preview = consolidatePreview({
      sources: [{ file_count: 3 }],
      target: { name: 'T' },
      mirrored_sources: ['c1'],
    })
    expect(preview.problems).toHaveLength(1)
  })
})

describe('mergePreview', () => {
  it('only allows the merge when there are siblings and nothing blocks it', () => {
    expect(mergePreview({ siblings: [] }, 'T').ok).toBe(false)
    expect(mergePreview({ siblings: [{ scopes_moved: 2 }], blocking: ['x'] }, 'T').ok).toBe(false)
    expect(mergePreview({ siblings: [{ scopes_moved: 2 }], blocking: [] }, 'T').ok).toBe(true)
  })
})
