import { describe, expect, it } from 'vitest'
import {
  formatValue,
  failureFix,
  fixPrompt,
  humanFailure,
  repeatedNames,
  reviewHref,
  tileBlocked,
  tileLabel,
  givesOneNumber,
  tileStatus,
  shapeOf,
  tileView,
  waitingTitle,
  waitsForApproval,
  type QueryResult,
} from './tileView'

function result(over: Partial<QueryResult>): QueryResult {
  return {
    name: 'q',
    mode: 'shared',
    columns: [],
    rows: [],
    row_count: 0,
    truncated: false,
    ...over,
  } as QueryResult
}

describe('tileView', () => {
  it('reads a single-row KPI with a previous value and a good direction', () => {
    const view = tileView(
      result({
        columns: ['value', 'previous', 'unit', 'good', 'note'],
        rows: [[1360000, 1210000, 'EUR', 'up', 'Three renewals closed early.']],
      }),
    )

    expect(view.state).toMatchObject({
      kind: 'ready',
      value: '€1.36M',
      change: { movement: 'up', tone: 'good', text: '12% vs previous' },
      note: 'Three renewals closed early.',
    })
  })

  it('marks a rise as bad when down is good', () => {
    const view = tileView(
      result({
        columns: ['value', 'previous', 'good'],
        rows: [{ value: 37, previous: 28, good: 'down' }],
      }),
    )

    expect(view.state).toMatchObject({ value: '37', change: { movement: 'up', tone: 'bad' } })
  })

  it('compares against a target in words', () => {
    const view = tileView(
      result({ columns: ['value', 'target', 'unit'], rows: [[1.17e6, 1.14e6, 'EUR']] }),
    )

    expect(view.state).toMatchObject({
      change: { text: '2.6% over target', tone: 'neutral', against: 'target' },
    })
  })

  it('takes the change from the previous the app gives a series, not from the row before', () => {
    const view = tileView({
      columns: ['period', 'value', 'previous'],
      rows: [
        { period: '2026-10', value: 20, previous: null },
        { period: '2026-11', value: 30, previous: 15 },
      ],
      row_count: 2,
      error: null,
    } as never)
    expect(view.state).toMatchObject({ change: { movement: 'up', short: '+15' } })
  })

  it('falls back to the row before when a series has a null previous column', () => {
    const view = tileView({
      columns: ['period', 'value', 'previous'],
      rows: [
        { period: '2026-10', value: 20, previous: null },
        { period: '2026-11', value: 30, previous: null },
      ],
      row_count: 2,
      error: null,
    } as never)
    expect(view.state).toMatchObject({ change: { movement: 'up', short: '+50%' } })
  })

  it('turns a series into the latest value, the change since the period before and a sparkline', () => {
    const view = tileView(
      result({
        columns: ['period', 'value', 'good'],
        rows: [
          ['2026-10-18', 400, 'up'],
          ['2026-10-19', 420, 'up'],
          ['2026-10-20', 412, 'up'],
        ],
      }),
    )

    expect(view.state).toMatchObject({
      value: '412',
      spark: [400, 420, 412],
      change: { movement: 'down', tone: 'bad', text: '1.9% vs previous period' },
    })
  })

  it('shows a rate at the precision of its history and names the period it is compared with', () => {
    const view = tileView(
      result({
        columns: ['period', 'value', 'unit'],
        rows: [
          ['2026-08', 112.4, '%'],
          ['2026-09', 112.6, '%'],
          ['2026-10', 112.2, '%'],
          ['2026-11', 112, '%'],
        ],
      }),
    )
    expect(view.state).toMatchObject({ value: '112.0%', vs: 'vs Oct' })
  })

  it('leaves the period out when the change already says there was none', () => {
    const view = tileView(
      result({
        columns: ['period', 'value'],
        rows: [
          ['2026-10', 40],
          ['2026-11', 40],
        ],
      }),
    )
    expect(view.state).toMatchObject({ vs: undefined })
  })

  it('counts a small change in units, not as a large percentage', () => {
    const view = tileView(
      result({
        columns: ['period', 'value'],
        rows: [
          ['2026-10', 3],
          ['2026-11', 4],
        ],
      }),
    )
    expect(view.state).toMatchObject({ change: { short: '+1', text: '+1 vs previous period' } })
  })

  it('keeps a small money change in percent so the currency is not lost', () => {
    const view = tileView(
      result({
        columns: ['period', 'value', 'unit'],
        rows: [
          ['2026-10', 12, 'USD'],
          ['2026-11', 15, 'USD'],
        ],
      }),
    )
    expect(view.state).toMatchObject({ change: { short: '+25%' } })
  })

  it('moves a percentage in points, not in percent of itself', () => {
    const series = tileView(
      result({
        columns: ['period', 'value', 'unit'],
        rows: [
          ['2026-09', 63.4, '%'],
          ['2026-10', 64.1, '%'],
        ],
      }),
    )
    const target = tileView(
      result({ columns: ['value', 'target', 'unit'], rows: [[96.5, 98, '%']] }),
    )

    expect(series.state).toMatchObject({
      value: '64.1%',
      change: { movement: 'up', text: '0.7 pt vs previous period' },
    })
    expect(target.state).toMatchObject({
      change: { text: '1.5 pt under target', short: '−1.5 pt' },
    })
  })

  it('falls back to the first numeric column and says so when there is none', () => {
    expect(tileView(result({ columns: ['n'], rows: [[5]] })).state).toMatchObject({ value: '5' })
    expect(tileView(result({ columns: ['label'], rows: [['x']] })).state).toMatchObject({
      kind: 'unavailable',
      title: 'No number to show',
    })
  })

  it('explains the query error and flags data older than two days', () => {
    const view = tileView(
      result({ error: 'Table orders no longer exists', stale_seconds: 3 * 86400 }),
    )

    expect(view.stale).toBe(true)
    expect(view.state).toMatchObject({
      kind: 'unavailable',
      message: 'Something went wrong running this number',
      detail: 'Table orders no longer exists',
    })
  })
})

describe('formatValue and tileLabel', () => {
  it('formats money, percentages and counts', () => {
    expect(formatValue(4820000, 'EUR')).toBe('€4.82M')
    expect(formatValue(950, 'USD')).toBe('$950')
    expect(formatValue(3.24, '%')).toBe('3.2%')
    expect(formatValue(64.1, '%')).toBe('64.1%')
    expect(formatValue(64, '%')).toBe('64%')
    expect(formatValue(412, 'tickets')).toBe('412')
  })

  it('prefers the query description, else the readable query name', () => {
    expect(tileLabel('open_pipeline', null)).toBe('Open pipeline')
    expect(tileLabel('x', ' Open support tickets ')).toBe('Open support tickets')
    expect(
      tileLabel('open_tickets', 'Unresolved support tickets now vs a week earlier, all queues'),
    ).toBe('Open tickets')
  })
})

describe('tileBlocked', () => {
  it('names the gate that holds a tile back instead of a generic failure', () => {
    expect(tileBlocked('code_review_needs_admin').title).toBe(
      'Waiting for an admin to approve this artifact',
    )
    expect(tileBlocked('code_review_pending').title).toBe('Waiting for the security check')
    expect(tileBlocked('audience_exceeded').title).toBe('Not available to you yet')
    expect(tileBlocked('no_snapshot').title).toBe('This number couldn’t be loaded')
    expect(tileBlocked(undefined).title).toBe('This number couldn’t be loaded')
  })
})

describe('tiles waiting for approval', () => {
  it('groups every security-check hold, not other failures', () => {
    expect(waitsForApproval('code_review_needs_admin')).toBe(true)
    expect(waitsForApproval('code_review_pending')).toBe(true)
    expect(waitsForApproval('audience_exceeded')).toBe(false)
    expect(waitsForApproval(undefined)).toBe(false)
    expect(waitingTitle(2)).toBe('2 numbers are waiting for approval')
  })

  it('sends a review to the one artifact, or to the list when several are held', () => {
    expect(reviewHref(['a1', 'a1'])).toBe('/artifacts/a1')
    expect(reviewHref(['a1', 'a2'])).toBe('/artifacts')
  })
})

describe('number failures in plain words', () => {
  it('maps a query error to a reason and keeps the raw text for Details', () => {
    const view = tileView(
      result({
        error: "Query error: Conversion Error: Could not convert string 'n/a' to INT32 LINE 1",
      }),
    )
    expect(view.state).toMatchObject({
      kind: 'unavailable',
      message: 'The query returned text where a number was expected',
      detail: "Query error: Conversion Error: Could not convert string 'n/a' to INT32 LINE 1",
    })
  })

  it('names a source that did not answer, lost access, and anything else', () => {
    expect(humanFailure({ status: 504, text: 'Gateway Timeout' })).toBe(
      'The data source didn’t answer',
    )
    expect(humanFailure({ text: 'Query error: timed out after 30s' })).toBe(
      'The data source didn’t answer',
    )
    expect(humanFailure({ status: 403, text: 'Forbidden' })).toBe(
      'You no longer have access to this artifact',
    )
    expect(humanFailure({ text: 'Binder Error: column x not found' })).toBe(
      'Something went wrong running this number',
    )
  })
})

describe('what a failing number offers', () => {
  it('retries a silent source, fixes a broken query, and leaves gates and lost access alone', () => {
    expect(failureFix({ status: 504, text: 'Gateway Timeout' })).toBe('retry')
    expect(failureFix({ text: 'Could not reach the server. Check your connection.' })).toBe('retry')
    expect(failureFix({ status: 500, text: 'Internal Server Error' })).toBe('retry')
    expect(failureFix({ text: "Conversion Error: Could not convert string 'n/a'" })).toBe(
      'fix_query',
    )
    expect(failureFix({ text: 'Binder Error: column x not found' })).toBe('fix_query')
    expect(failureFix({ status: 404, text: 'Not found' })).toBe('none')
    expect(failureFix({ code: 'refresh_quota_exhausted', status: 429 })).toBe('none')
    expect(failureFix({ code: 'audience_exceeded', status: 409 })).toBe('open')
  })

  it('sends a missing credential to whoever can connect it', () => {
    expect(failureFix({ text: 'credential_missing', dataMode: 'viewer' })).toBe('connect')
    expect(failureFix({ text: 'credential_expired' })).toBe('connect')
    expect(failureFix({ text: 'credential_missing', dataMode: 'shared' })).toBe('data_account')
  })

  it('asks Agnes to fix the query by name, artifact and error', () => {
    expect(
      fixPrompt({
        query: 'churn_rate',
        title: 'Churn report',
        error: 'Binder Error: column n\n\nLINE 1: SELECT n',
      }),
    ).toBe(
      'The live number “churn_rate” in artifact “Churn report” fails with: Binder Error: column n LINE 1: SELECT n. Fix the query so it returns a number.',
    )
  })

  it('says when the daily refreshes ran out', () => {
    expect(tileBlocked('refresh_quota_exhausted').message).toBe(
      'This artifact used up today’s refreshes; it works again tomorrow.',
    )
  })
})

describe('givesOneNumber', () => {
  it('accepts one row or a period series and refuses a list of lines', () => {
    expect(givesOneNumber(result({ columns: ['value'], rows: [[3]] }))).toBe(true)
    expect(
      givesOneNumber(
        result({
          columns: ['period', 'value'],
          rows: [
            ['q1', 1],
            ['q2', 2],
          ],
        }),
      ),
    ).toBe(true)
    expect(
      givesOneNumber(
        result({
          columns: ['bucket', 'value'],
          rows: [
            ['a', 1],
            ['b', 2],
          ],
        }),
      ),
    ).toBe(false)
    expect(
      givesOneNumber(
        result({
          columns: ['period', 'region', 'value'],
          rows: [
            ['Oct', 'East', 12],
            ['Oct', 'West', 7],
          ],
        }),
      ),
    ).toBe(false)
    expect(tileLabel('kpi_summary', null)).toBe('KPI summary')
  })
})

describe('Target line on a tile', () => {
  it('shows only when the latest row of a series carries a target', () => {
    const rows = (target: number | null) => ({
      columns: ['period', 'value', 'target'],
      rows: [
        ['2026-10', 90, target],
        ['2026-11', 98, target],
      ],
    })
    const plan = (target: number | null) => {
      const view = tileView(rows(target) as never)
      return view.state.kind === 'ready' ? view.state.plan : 'not ready'
    }
    expect(plan(100)).toBeDefined()
    expect(plan(null)).toBeUndefined()
    const tone = (target: number, good: string) => {
      const view = tileView({
        columns: ['period', 'value', 'target', 'good'],
        rows: [
          ['2026-10', 90, target, good],
          ['2026-11', 98, target, good],
        ],
      } as never)
      return view.state.kind === 'ready' ? view.state.planTone : 'not ready'
    }
    expect(tone(100, 'up')).toBe('bad')
    expect(tone(95, 'up')).toBe('good')
    expect(tone(100, 'down')).toBe('good')
    expect(tone(100, '')).toBe('bad')
    expect(tone(95, '')).toBe('good')
  })
})

describe('tileStatus', () => {
  const ready = (planTone: 'good' | 'bad', planRatio: number, plan: string) =>
    ({ kind: 'ready', value: 'x', planTone, planRatio, plan }) as const

  it('gives one status per number, attention first, then the target band', () => {
    expect(tileStatus(ready('bad', 0.98, '98% of target'), true)).toEqual({
      label: 'Needs attention',
      tone: 'bad',
    })
    expect(tileStatus(ready('bad', 0.98, '98% of target'), false)).toEqual({
      label: 'Close to target',
      tone: 'warn',
      detail: '98%',
    })
    expect(tileStatus(ready('bad', 0.8, '80% of target'), false)?.label).toBe('Off target')
    expect(tileStatus(ready('good', 1.02, '102% of target'), false)?.label).toBe('On target')
    expect(tileStatus({ kind: 'ready', value: 'x' }, false)).toBeUndefined()
  })
})

describe('the shape a number takes on Home', () => {
  const series = (values: number[], extra: Record<string, unknown> = {}) =>
    result({
      columns: ['period', 'value', ...Object.keys(extra)],
      rows: values.map((value, i) => [`2026-0${i + 1}`, value, ...Object.values(extra)]),
    })
  const shape = (r: QueryResult) => {
    const state = tileView(r).state
    return state.kind === 'ready' ? state.figure?.shape : undefined
  }

  it('shows progress to the goal when the number has a target', () => {
    const r = series([90, 95, 98], { target: 100, good: 'up' })
    const state = tileView(r).state
    expect(shape(r)).toBe('goal')
    expect(state.kind === 'ready' && state.figure?.goalText).toBe('98% of 100 goal')
  })

  it('treats a target on a lower-is-better number as a line with a goal, not a bar', () => {
    expect(shape(series([5, 4, 3.6], { target: 4, good: 'down' }))).toBe('lower')
  })

  it('draws shares, money and whole counts differently', () => {
    expect(shape(series([110, 112], { unit: '%' }))).toBe('rate')
    expect(shape(series([1000.5, 1200.25], { unit: 'EUR' }))).toBe('money')
    expect(shape(series([71, 78, 74, 87]))).toBe('count')
    expect(shape(series([3.1, 3.4, 3.2]))).toBe('trend')
  })

  it('gives a single value no chart', () => {
    expect(shape(result({ columns: ['value'], rows: [[42]] }))).toBeUndefined()
    expect(shapeOf({ series: undefined, target: null, good: null, unit: null })).toBeUndefined()
  })
})

describe('repeatedNames', () => {
  it('finds names that more than one card uses, ignoring case and spaces', () => {
    expect(
      repeatedNames(['Monthly recurring revenue', 'Churn rate', ' monthly recurring revenue ']),
    ).toEqual(new Set(['monthly recurring revenue']))
    expect(repeatedNames(['Churn rate', 'New trials'])).toEqual(new Set())
  })
})
