import { describe, expect, it } from 'vitest'
import type { WorkingCopySummary } from './api'
import { copyStatus } from './WorkingCopiesSection'

const base: WorkingCopySummary = {
  id: 'wc1',
  title: 'Pricing',
  mode: 'document',
  revision: 2,
  size_bytes: 10,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  access_lost: false,
}

describe('the status of a draft in My drafts', () => {
  it('calls a never-published document a new artifact', () => {
    expect(copyStatus(base)).toBe('New artifact, never published')
  })

  it('names the artifact for a page draft', () => {
    expect(
      copyStatus({ ...base, artifact_id: 'a1', page_id: 'p1', artifact_title: 'Handbook' }),
    ).toBe('Page of Handbook · Unpublished changes')
  })
})
