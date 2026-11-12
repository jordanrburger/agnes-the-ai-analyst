import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import { testSharePoint } from './sharepoint'
import {
  EMPTY_RUN_NOW,
  notIndexedRows,
  rejectionGroups,
  runDiagnostics,
  runClock,
  runNowBody,
  shardRows,
  spStatusFrom,
} from './spOps'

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
    expect(result.tone).toBe('warn')
    expect(result.text).toContain('Finance')
    expect(result.text).not.toContain('Sales')
  })
})

describe('rejectionGroups', () => {
  it('folds repeats of the same document and reason into one row with a count', () => {
    const rows = rejectionGroups([
      {
        doc_id: 'a',
        reason: 'verbatim_gate_failed',
        doc: { name: 'Plan.docx', collection: 'Sales' },
      },
      {
        doc_id: 'a',
        reason: 'verbatim_gate_failed',
        doc: { name: 'Plan.docx', collection: 'Sales' },
      },
      { doc_id: 'b', reason: 'unresolved_doc_id', doc: null },
    ])
    expect(rows.map((r) => r.count)).toEqual([2, 1])
  })
})

describe('runDiagnostics and shardRows', () => {
  it('flags throttling and a stuck shard on a running crawl', () => {
    const run = {
      mode: 'sharded',
      files_done: 1,
      files_seen: 2,
      http_429: 3,
      shards: [
        { index: 0, label: 'Root', outcome: 'running', files_done: 1, files_seen: 2, stuck: true },
      ],
    } as never
    expect(runDiagnostics(run).warnings).toHaveLength(1)
    expect(shardRows(run)[0]?.warn).toBe(true)
  })
})

describe('runClock', () => {
  it('reads when a running crawl started, how long it has run and its last checkpoint', () => {
    const status = spStatusFrom({
      running: {
        started_at: '2026-08-31T14:02:10+00:00',
        checkpoint_at: '2026-08-31T14:08:41+00:00',
        elapsed_s: 391,
        enumeration_done: false,
      },
    })
    expect(runClock(status)).toEqual({
      startedAt: '2026-08-31T14:02:10+00:00',
      elapsed: '6\u00a0min',
      asOf: '2026-08-31T14:08:41+00:00',
    })
  })

  it("reads a sharded crawl's elapsed time from when the status was read", () => {
    const status = spStatusFrom({
      running: {
        started_at: '2026-08-31T14:00:00+00:00',
        checkpoint_at: '2026-08-31T14:29:00+00:00',
        enumeration_done: true,
      },
      as_of: '2026-08-31T14:30:00+00:00',
    })
    expect(runClock(status)?.elapsed).toBe('30\u00a0min')
  })

  it('says nothing when no crawl is running', () => {
    expect(runClock(spStatusFrom({ running: null }))).toBeNull()
  })
})
