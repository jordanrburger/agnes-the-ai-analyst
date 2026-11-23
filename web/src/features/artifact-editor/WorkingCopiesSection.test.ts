import { describe, expect, it } from 'vitest'
import type { WorkingCopySummary } from './api'
import {
  collapsedSummary,
  copyDetail,
  copyStatus,
  hasUnpublishedChanges,
} from './WorkingCopiesSection'

const base: WorkingCopySummary = {
  id: 'wc1',
  title: 'Pricing',
  mode: 'document',
  revision: 2,
  size_bytes: 10,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  access_lost: false,
  pending_pages: 0,
}

describe('the status of a draft in My drafts', () => {
  it('tells a never-published document from a published artifact', () => {
    expect(copyStatus(base)).not.toBe(copyStatus({ ...base, artifact_id: 'a1' }))
  })

  it('names the artifact for a page draft', () => {
    expect(
      copyStatus({ ...base, artifact_id: 'a1', page_id: 'p1', artifact_title: 'Handbook' }),
    ).toContain('Handbook')
  })
})

describe('a document with draft pages', () => {
  const published = { ...base, artifact_id: 'a1', published_revision: 2 }

  it('stays in the list after its own text was published', () => {
    expect(hasUnpublishedChanges(published)).toBe(false)
    expect(hasUnpublishedChanges({ ...published, pending_pages: 2 })).toBe(true)
  })

  it('names the draft pages and the last save in the sub line', () => {
    const detail = copyDetail({ ...base, pending_pages: 2 })
    expect(detail).toContain('2 draft pages')
    expect(detail).toContain('Last saved')
  })
})

describe('the collapsed list of unpublished changes', () => {
  it('names the artifacts in plain words, not by where they were edited', () => {
    const line = collapsedSummary([{ ...base, title: 'Q3 revenue review' }])
    expect(line).toBe('1 with unpublished changes: Q3 revenue review')
    expect(line).not.toContain('editor')
  })
})
