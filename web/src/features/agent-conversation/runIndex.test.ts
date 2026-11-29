import { describe, expect, it } from 'vitest'
import { applyFacets } from '../../patterns/facets'
import { FINISHED_WORD } from '../../patterns/statusWords'
import { runFacets, runFoldKey, runHeadline, runTone, RUN_FACETS, type IndexRun } from './runIndex'

const run = (id: string, over: Partial<IndexRun> = {}): IndexRun =>
  ({
    id,
    status: 'succeeded',
    started_at: '2026-10-14T08:00:00',
    summary: 'Revenue is up. Details follow.',
    trigger_ref: 's1',
    ...over,
  }) as IndexRun

describe('run index', () => {
  it('folds the same failure of one schedule and nothing that did not fail', () => {
    const failed = { status: 'failed', error_message: 'boom' }
    expect(runFoldKey(run('a', failed))).toBe(runFoldKey(run('b', failed)))
    expect(runFoldKey(run('a', failed))).not.toBe(
      runFoldKey(run('b', { ...failed, trigger_ref: 's2' })),
    )
    expect(runFoldKey(run('c'))).toBeNull()
  })

  it('names every run in the shared words and filters by them', () => {
    expect(runTone(run('a', { report_kind: 'question' })).label).toBe('Needs you')
    expect(runTone(run('a', { report_kind: 'problem' })).label).toBe('Failed')
    expect(runTone(run('a', { report_kind: 'none' })).label).toBe('Nothing new')
    expect(runTone(run('a', { status: 'cancelled', report_kind: 'none' })).label).toBe('Stopped')
    expect(
      runTone(run('a', { status: 'running', started_at: new Date().toISOString() })).label,
    ).toBe('Running')
    expect(runTone(run('a')).label).toBe('Found something')
    expect(runTone(run('a', { report_kind: null })).label).toBe(FINISHED_WORD)
    const finished = applyFacets([run('old', { report_kind: null }), run('new')], RUN_FACETS, {
      result: [FINISHED_WORD],
    })
    expect(finished.map((r) => r.id)).toEqual(['old'])
    const runs = [run('a'), run('b', { report_kind: 'none' })]
    expect(applyFacets(runs, RUN_FACETS, { result: ['Nothing new'] }).map((r) => r.id)).toEqual([
      'b',
    ])
  })

  it('offers a schedule facet only with several schedules', () => {
    const nameOf = (r: IndexRun) => (r.trigger_ref === 's1' ? 'Daily' : 'Weekly')
    expect(runFacets(['Daily'], nameOf).map((f) => f.key)).toEqual(['result'])
    const facets = runFacets(['Daily', 'Weekly'], nameOf)
    const runs = [run('a'), run('b', { trigger_ref: 's2' })]
    expect(applyFacets(runs, facets, { schedule: ['Weekly'] }).map((r) => r.id)).toEqual(['b'])
  })

  it('says Running too long for a run past the stuck threshold, never a calm Working on it', () => {
    const fresh = run('a', {
      status: 'running',
      summary: null,
      started_at: new Date().toISOString(),
    })
    expect(runTone(fresh)).toEqual({ tone: 'running', label: 'Running' })
    expect(runHeadline(fresh)).toBe('Working on it')
    const hoursAgo = new Date(Date.now() - 3 * 3_600_000).toISOString()
    const stuck = run('b', { status: 'running', summary: null, started_at: hoursAgo })
    expect(runTone(stuck)).toEqual({ tone: 'stuck', label: 'Running too long' })
    expect(runHeadline(stuck)).toBe('Running too long')
  })

  it('says the run needs you while its conversation waits for your answer or OK', () => {
    const working = run('c', { status: 'running', summary: null })
    const asking = { ...working, awaits: 'answer' as const }
    expect(runTone(asking).tone).toBe('needs-you')
    expect(runHeadline(asking)).not.toBe(runHeadline(working))
    expect(runHeadline({ ...asking, awaits: 'approval' })).not.toBe(runHeadline(asking))
  })

  it('uses the headline, then the first sentence of the summary', () => {
    expect(runHeadline(run('a', { headline: 'Short' }))).toBe('Short')
    expect(runHeadline(run('a'))).toBe('Revenue is up.')
  })

  it('shows the preview as plain text, not markdown', () => {
    expect(runHeadline(run('a', { headline: '**2 high-priority tickets**, see snake_case' }))).toBe(
      '2 high-priority tickets, see snake_case',
    )
    expect(runHeadline(run('a', { headline: '**2 high-priority…' }))).toBe('2 high-priority…')
    expect(runHeadline(run('a', { headline: 'Read reports/*.csv…' }))).toBe('Read reports/*.csv…')
    expect(runHeadline(run('a', { headline: 'Export failed—**43 invoices…' }))).toBe(
      'Export failed—43 invoices…',
    )
    expect(runHeadline(run('a', { headline: 'Missing <invoice-id> in \\*row\\*' }))).toBe(
      'Missing <invoice-id> in *row*',
    )
    expect(runHeadline(run('a', { headline: '- [ ] Export invoices' }))).toBe('[ ] Export invoices')
    expect(runHeadline(run('a', { headline: 'Check sales__daily and my_table, __now__' }))).toBe(
      'Check sales__daily and my_table, now',
    )
    expect(
      runHeadline(
        run('a', {
          headline: null,
          summary: 'I created [Helpdesk Digest](https://x.test/a) for you. More.',
        }),
      ),
    ).toBe('I created Helpdesk Digest for you.')
  })
})
