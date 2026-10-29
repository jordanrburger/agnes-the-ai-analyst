import { describe, expect, it } from 'vitest'
import type { CodeReview, DataManifest, DataPanel } from './api'
import { cadenceItems, dataBody, dataForm, dataStatus, mayRerun, reviewHeadline } from './data'

const PANEL: DataPanel = {
  settings: {
    data_mode: 'none',
    refresh_min_interval_s: 3600,
    remote_allowed: false,
    public_snapshot_allowed: false,
    share_generation: 1,
  },
  backing_accounts: [{ id: 'sa-1', label: 'Reporting bot', audience_names: ['Sales'] }],
  other_service_accounts: 0,
  remote_tables_available: false,
  viewer_authors: { approved: true, group: 'Artifact authors' },
  cadence_choices: [
    { seconds: 3600, label: 'Hourly' },
    { seconds: 86400, label: 'Daily' },
  ],
}

const REVIEW: CodeReview = {
  artifact_id: 'a',
  data_mode: 'viewer',
  applies: true,
  data_released: false,
  author: { approved: true, group: 'Artifact authors' },
  findings: [],
  current_policy: 'auto',
  automatic: true,
}

describe('dataBody', () => {
  it('needs an account for shared data and sends remote only when it applies', () => {
    const form = { ...dataForm(PANEL), mode: 'shared' as const }
    expect(() => dataBody(form, PANEL)).toThrow('Choose the technical account')
    expect(dataBody({ ...form, account: 'sa-1' }, PANEL)).toEqual({
      data_mode: 'shared',
      refresh_min_interval_s: 3600,
      data_identity_user_id: 'sa-1',
    })
    expect(() =>
      dataBody({ ...form, account: 'sa-1' }, { ...PANEL, backing_accounts: [] }),
    ).toThrow('No technical account is available yet')
    expect(
      dataBody(dataForm(PANEL), { ...PANEL, remote_tables_available: true }).remote_allowed,
    ).toBe(false)
  })
})

describe('cadenceItems', () => {
  it('keeps a stored cadence that is not one of the choices', () => {
    expect(cadenceItems(PANEL, 3600)).toHaveLength(2)
    expect(cadenceItems(PANEL, 120).at(-1)?.label).toBe('Every 120 seconds (current)')
  })
})

describe('dataStatus', () => {
  const manifest: DataManifest = {
    mode: 'shared',
    queries: [{ name: 'q', last_error: 'boom' }],
    generation: 1,
    refresh_min_interval_s: 3600,
    can_refresh: true,
    snapshots: {},
  }
  it('says when nothing was fetched yet and that a query failed', () => {
    expect(dataStatus(manifest)).toEqual({
      text: 'Not refreshed yet — press Refresh now to fetch the first numbers. · a refresh is possible now · the last refresh of a query failed',
      failed: true,
    })
    expect(dataStatus({ ...manifest, mode: 'none' }).text).toBe(
      'Live data is off for this artifact.',
    )
  })
})

describe('reviewHeadline', () => {
  it('holds an approved version whose author is not approved', () => {
    expect(reviewHeadline({ ...REVIEW, state: 'approved' }).failed).toBe(false)
    expect(
      reviewHeadline({ ...REVIEW, state: 'approved', author: { approved: false, group: 'g' } })
        .text,
    ).toMatch(/author of this version is not approved/)
    expect(reviewHeadline({ ...REVIEW, state: 'needs_admin', automatic: false }).text).toMatch(
      /no automatic check/,
    )
  })

  it('lets an editor re-run only a check that never ran or broke', () => {
    expect(mayRerun({ ...REVIEW, state: 'flagged' }, false)).toBe(false)
    expect(mayRerun({ ...REVIEW, state: 'error' }, false)).toBe(true)
    expect(mayRerun({ ...REVIEW, state: 'flagged' }, true)).toBe(true)
  })
})
