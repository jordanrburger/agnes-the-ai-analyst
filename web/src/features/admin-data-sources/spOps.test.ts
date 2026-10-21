import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import { testSharePoint } from './sharepoint'
import { EMPTY_RUN_NOW, notIndexedRows, runNowBody, spStatusFrom } from './spOps'

describe('runNowBody', () => {
  it('sends only the ticked options and no body when nothing is ticked', () => {
    expect(runNowBody(EMPTY_RUN_NOW)).toEqual({ body: null, problem: null })
    expect(runNowBody({ ...EMPTY_RUN_NOW, retry_failed: true, concurrency: '4' }).body).toEqual({
      retry_failed: true,
      concurrency: 4,
    })
  })

  it('refuses parallelism or a time limit out of range', () => {
    expect(runNowBody({ ...EMPTY_RUN_NOW, concurrency: '17' }).problem).toMatch(/out of range/)
    expect(runNowBody({ ...EMPTY_RUN_NOW, timeout_s: '86401' }).problem).toMatch(/out of range/)
  })
})

describe('notIndexedRows', () => {
  it('lists only the reasons with files, each failed or empty one with its retry', () => {
    const status = spStatusFrom({
      failed_items_count: 3,
      empty_items_count: 0,
      skipped_unsupported_count: 2,
      last_completed: { mode: 'single', files_done: 1, files_seen: 1, oversize_files: 1 },
    })
    expect(notIndexedRows(status).map((r) => [r.key, r.count, r.action?.kind])).toEqual([
      ['failed', 3, 'retry-failed'],
      ['unsupported', 2, undefined],
      ['oversize', 1, undefined],
    ])
  })
})

describe('testSharePoint', () => {
  it('reports the sites a Sites.Selected connection has no grant on', async () => {
    const forbidden = new ApiError('forbidden', 403, [], {
      error: 'sharepoint_discovery_forbidden',
    })
    const notGranted = new ApiError('forbidden', 403, [], { error: 'sharepoint_site_not_granted' })
    const result = await testSharePoint(
      {
        spCertificate: async () => ({ ok: true, reason: null }),
        spTree: async (_id, query) => {
          if (!query.site_id) throw forbidden
          if (query.site_id === 'h,b,c') throw notGranted
          return { items: [] }
        },
        spScopes: async () => ({ items: [{ source_scope_id: 'h,b,c', display_path: 'Finance' }] }),
      },
      'conn',
      [{ id: 'h,a,c', name: 'Sales' }],
    )
    expect(result).toEqual({
      tone: 'warn',
      text: 'Token authenticated, but 1 of 2 saved sites reachable. No grant on: Finance.',
    })
  })
})
