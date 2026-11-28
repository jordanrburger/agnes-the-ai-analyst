import { describe, expect, it } from 'vitest'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import type { HomePin, HomeSummary, InboxItem, ScheduleRun } from './api'
import {
  briefLabel,
  withoutFigure,
  agentDayRows,
  agentResults,
  figureAmount,
  figureChange,
  firstName,
  greeting,
  humanRunMessage,
  keyFigure,
  newForYou,
  dayOrder,
  numberQuestion,
  personalSuggestions,
  reportHeadline,
  recentArtifacts,
  sameQuestion,
  staleReason,
  staleSince,
  seesNoData,
  shortAction,
  suggestedNumbers,
  todayRuns,
} from './model'

const NOW = new Date('2026-10-21T09:00:00Z')

function agent(over: Partial<AgentIndexRow>): AgentIndexRow {
  return {
    id: 'agent-1',
    name: 'Monthly close checker',
    slug: 'monthly-close',
    status: 'ready',
    is_default: false,
    mine: true,
    asking: 0,
    attention: 0,
    failed: false,
    stuck: false,
    running: false,
    updated_at: '2026-10-15T08:00:00Z',
    ownership: { kind: 'own', owner_active: true },
    ...over,
  } as AgentIndexRow
}

function schedule(over: Partial<ScheduleRow>): ScheduleRow {
  return {
    agent_id: 'agent-1',
    agent_name: 'Monthly close checker',
    agent_slug: 'monthly-close',
    attention_count: 0,
    attention_summary: null,
    id: 'sched-1',
    last_run: null,
    name: 'Morning variance scan',
    ...over,
  } as ScheduleRow
}

function reported(id: string, finishedAt: string) {
  return schedule({
    id,
    last_success: {
      id: `run-${id}`,
      finished_at: finishedAt,
      summary: 'Revenue is 2% ahead.',
    } as ScheduleRun,
  })
}

function summary(over: Partial<HomeSummary>): HomeSummary {
  return { agents: [], schedules: [], connections: null, ...over }
}

describe('greeting and firstName', () => {
  it.each([
    { hour: 8, expected: 'Good morning' },
    { hour: 14, expected: 'Good afternoon' },
    { hour: 22, expected: 'Good evening' },
  ])('greets at $hour h with $expected', ({ hour, expected }) => {
    expect(greeting(hour)).toBe(expected)
  })

  it.each([
    { name: 'Dana Novak', expected: 'Dana' },
    { name: null, expected: null },
  ])('takes $expected as the first name of $name', ({ name, expected }) => {
    expect(firstName(name)).toBe(expected)
  })
})

describe('agentDayRows', () => {
  it('lists agents that need an action, newest first, with the action up front', () => {
    const asking = agent({ asking: 1 })
    const failing = agent({
      id: 'agent-2',
      name: 'Pipeline digest',
      failed: true,
      updated_at: '2026-10-10T08:00:00Z',
    })
    const quiet = agent({ id: 'agent-3', name: 'Invoice lookup' })
    const sched = schedule({
      attention_count: 1,
      attention_summary: {
        last_at: '2026-10-21T07:00:00Z',
        last_status: 'needs_input',
        last_message: 'Which period should I close?',
        fix: { kind: 'conversation', href: '/chat?session=s-1', label: 'Answer it' },
      } as ScheduleRow['attention_summary'],
    })

    const rows = agentDayRows(summary({ agents: [asking, failing, quiet], schedules: [sched] }))

    expect(rows.map((r) => r.key)).toEqual(['agent:agent-1', 'agent:agent-2'])
    expect(rows[0]).toMatchObject({
      title: 'Monthly close checker',
      sub: 'Which period should I close?',
      action: { label: 'Answer', href: '/chat?session=s-1' },
    })
    expect(rows[1]?.action).toEqual({ label: 'See why', href: '/agents?open=agent-2' })
  })

  it.each([
    { id: 'one reason', second: 'Keboola: 504 Gateway Timeout.', sharedReason: true },
    { id: 'different reasons', second: 'The model stayed busy.', sharedReason: false },
  ])('says how many schedules failed for one agent: $id', ({ second, sharedReason }) => {
    const failing = (id: string, message: string) =>
      schedule({
        id,
        attention_count: 1,
        attention_summary: {
          last_at: '2026-10-21T07:00:00Z',
          last_status: 'failed',
          all_failed: true,
          last_error_code: 'source_timeout',
          last_message: message,
        } as ScheduleRow['attention_summary'],
      })
    const [row] = agentDayRows(
      summary({
        agents: [agent({ failed: true })],
        schedules: [failing('a', 'Keboola: 504 Gateway Timeout.'), failing('b', second)],
      }),
    )
    expect(row?.sub).toMatch(/^2\b/)
    expect(row?.sub?.includes('·')).toBe(sharedReason)
    expect(row?.action.href).toBe('/agents?open=agent-1')
  })

  it.each([
    {
      id: 'mapped label',
      fix: { kind: 'section', label: 'Allow the tool it needed' },
      expected: 'Allow tool',
    },
    {
      id: 'reconnect prefix',
      fix: { kind: 'section', label: 'Reconnect Notion' },
      expected: 'Reconnect',
    },
    { id: 'retry kind', fix: { kind: 'retry', label: 'Run it again' }, expected: 'Retry' },
    { id: 'no fix', fix: null, expected: 'Open' },
  ] as const)('shortens the server’s fix label: $id', ({ fix, expected }) => {
    expect(shortAction(fix)).toBe(expected)
  })
})

describe('agentResults', () => {
  it('keeps results from the last 7 days, newest first', () => {
    const rows = agentResults(
      [
        reported('b', '2026-10-19T06:00:00Z'),
        reported('old', '2026-10-01T06:00:00Z'),
        schedule({ id: 'never' }),
        reported('a', '2026-10-21T06:00:00Z'),
      ],
      NOW,
    )

    expect(rows.map((r) => r.schedule.id)).toEqual(['a', 'b'])
  })
})

const LOCAL = (h: number, m = 0) => new Date(2026, 9, 21, h, m).toISOString()
const LOCAL_NOW = new Date(2026, 9, 21, 12, 0)

function ran(id: string, over: Partial<ScheduleRun>, sched: Partial<ScheduleRow> = {}) {
  return schedule({
    id,
    name: `Schedule ${id}`,
    last_run: { id: `run-${id}`, ...over } as ScheduleRun,
    ...sched,
  })
}

describe('todayRuns', () => {
  it('lists today’s runs in time order with one plain line and a state each', () => {
    const rows = todayRuns(
      [
        ran('late', {
          status: 'succeeded',
          finished_at: LOCAL(11),
          summary: 'All 14 checked. More.',
        }),
        ran('early', {
          status: 'failed',
          finished_at: LOCAL(9),
          error_code: 'mcp_auth_failed',
          error_message: 'notion: 401 Unauthorized',
        }),
        ran('now', { status: 'running', started_at: LOCAL(11, 30) }),
        schedule({ id: 'next', name: 'Digest', next_run_at: LOCAL(17), schedule_label: 'Daily' }),
        schedule({ id: 'gone', name: 'Missed', next_run_at: LOCAL(8) }),
        ran('yesterday', { status: 'succeeded', finished_at: '2026-10-20T08:00:00' }),
      ],
      LOCAL_NOW,
    )
    expect(rows.map((r) => [r.key, r.state, r.sub])).toEqual([
      ['run:early', 'failed', 'Notion sign-in expired.'],
      ['run:late', 'done', 'All 14 checked.'],
      ['run:now', 'running', 'Working on it now'],
      ['run:next', 'next', 'Daily'],
    ])
  })
})

describe('suggestedNumbers', () => {
  it('turns recent reports with a figure into tiles that fill the free slots', () => {
    const results = agentResults(
      [
        reported('a', '2026-10-21T06:00:00Z'),
        schedule({
          id: 'words',
          last_success: {
            id: 'run-words',
            finished_at: '2026-10-21T05:00:00Z',
            summary: 'Nothing unusual.',
          } as ScheduleRun,
        }),
        reported('b', '2026-10-20T06:00:00Z'),
      ],
      NOW,
    )
    const tiles = suggestedNumbers(results, 1)
    expect(tiles).toEqual([
      {
        key: 'report:a',
        label: 'Morning variance scan',
        value: '2%',
        href: '/agents?open=agent-1&run=run-a',
        at: '2026-10-21T06:00:00Z',
        change: undefined,
        stale: false,
        agentId: 'agent-1',
        headline: expect.any(String),
        before: undefined,
        summary: expect.any(String),
      },
    ])
    expect(suggestedNumbers(results, 0)).toEqual([])
  })

  it('shows the change since the last report, and says stale when a later run failed', () => {
    const row = schedule({
      id: 'inv',
      last_success: {
        id: 'run-2',
        finished_at: '2026-10-15T06:00:00Z',
        summary: '4 invoices became overdue (31,200 EUR).',
      } as ScheduleRun,
      previous_success: {
        id: 'run-1',
        finished_at: '2026-10-14T06:00:00Z',
        summary: '3 invoices became overdue (22,800 EUR).',
      } as ScheduleRun,
      last_run: {
        id: 'run-3',
        status: 'failed',
        finished_at: '2026-10-16T06:00:00Z',
      } as ScheduleRun,
    })
    const [tile] = suggestedNumbers(agentResults([row], NOW), 1)
    expect(tile?.value).toBe('31,200 EUR')
    expect(tile?.change?.text).toBe('37% vs last report')
    expect(tile?.stale).toBe(true)
  })
})

describe('recentArtifacts', () => {
  it('makes cards newest first with who and when, and keeps only the author’s own cover', () => {
    const items = recentArtifacts(
      [
        { id: 'a2', title: 'Churn drivers', updated_at: LOCAL(9), created_by_agent_name: 'Pulse' },
        {
          id: 'a1',
          title: 'Board deck',
          updated_at: LOCAL(11),
          cover_source: 'author',
          cover_url: '/c/a1.png',
        },
        {
          id: 'a3',
          title: 'Variance',
          updated_at: LOCAL(8),
          cover_source: 'generated',
          cover_url: '/c/a3.png',
        },
        { id: 'a4', title: '  ', updated_at: LOCAL(10) },
      ],
      LOCAL_NOW,
    )
    expect(items.map((i) => [i.title, i.meta, i.href, i.cover])).toEqual([
      ['Board deck', 'You · 1\u00a0h ago', '/artifacts/a1', '/c/a1.png'],
      ['Churn drivers', 'Pulse · 3\u00a0h ago', '/artifacts/a2', null],
      ['Variance', 'You · 4\u00a0h ago', '/artifacts/a3', null],
    ])
  })
})

describe('seesNoData', () => {
  const base = summary({})
  const quiet = { needs: 0, updates: 0 }
  it('is true only when nothing at all is visible', () => {
    expect(
      seesNoData({ summary: base, pins: [], tables: [{ source_type: 'internal' }], ...quiet }),
    ).toBe(true)
    expect(
      seesNoData({ summary: base, pins: [], tables: [{ source_type: 'keboola' }], ...quiet }),
    ).toBe(false)
    expect(seesNoData({ summary: base, pins: undefined, tables: [], ...quiet })).toBe(false)
    expect(seesNoData({ summary: base, pins: [], tables: undefined, ...quiet })).toBe(false)
  })
  it('keeps Home when something still waits on the person', () => {
    const tables = [{ source_type: 'internal' }]
    expect(seesNoData({ summary: base, pins: [], tables, needs: 1, updates: 0 })).toBe(false)
    expect(seesNoData({ summary: base, pins: [], tables, needs: 0, updates: 2 })).toBe(false)
    expect(seesNoData({ summary: base, pins: [], tables, needs: undefined, updates: 0 })).toBe(
      false,
    )
  })
})

describe('agentDayRows for a lost sign-in', () => {
  it('offers Reconnect to the connection that failed, in plain words', () => {
    const sched = schedule({
      attention_count: 1,
      attention_summary: {
        last_at: '2026-10-21T07:00:00Z',
        last_status: 'failed',
        last_error_code: 'mcp_auth_failed',
        last_message:
          'notion: 401 Unauthorized. No Notion sign-in for this user, so the pages were not written.',
      } as ScheduleRow['attention_summary'],
      connection_issues: [
        {
          id: 'notion',
          name: 'Notion',
          kind: 'not_connected',
          href: '/library?view=connections&sel=mcp_source:notion',
        },
      ],
    })
    const [row] = agentDayRows(summary({ agents: [agent({ failed: true })], schedules: [sched] }))
    expect(row?.sub).toBe('Notion sign-in expired, so the pages were not written.')
    expect(row?.action).toEqual({
      label: 'Reconnect',
      href: '/library?view=connections&sel=mcp_source:notion',
    })
  })
})

describe('agentDayRows when a connection has expired', () => {
  it('offers Reconnect like the agent page does, even without a sign-in error code', () => {
    const sched = schedule({
      attention_count: 1,
      attention_summary: {
        last_at: '2026-10-21T07:00:00Z',
        last_status: 'needs_attention',
        last_error_code: null,
        last_message: 'Notion sign-in expired, so the heads-up pages were not written.',
        fix: {
          kind: 'section',
          label: 'Allow the tool it needed',
          href: '/agents?open=a1&section=approvals',
        },
      } as ScheduleRow['attention_summary'],
      connection_issues: [
        { id: 'notion', name: 'Notion', kind: 'expired', href: '/plugins?sel=mcp_source%3Anotion' },
      ],
    })
    const [row] = agentDayRows(summary({ agents: [agent({ failed: true })], schedules: [sched] }))
    expect(row?.action).toEqual({ label: 'Reconnect', href: '/plugins?sel=mcp_source%3Anotion' })
  })
})

describe('humanRunMessage', () => {
  const plain =
    'The model stayed busy for 10 minutes, so the run gave up before ranking the renewals.'
  it.each([
    {
      id: 'lost sign-in keeps what it cost',
      code: 'mcp_auth_failed',
      message:
        'notion: 401 Unauthorized. No Notion sign-in for this user, so the CSM heads-up pages were not written.',
      expected: 'Notion sign-in expired, so the CSM heads-up pages were not written.',
    },
    {
      id: 'timeout',
      code: 'source_timeout',
      message: 'Keboola Storage API: 504 Gateway Timeout while listing table sync times.',
      expected: 'Keboola Storage API didn’t answer in time.',
    },
    { id: 'already plain is left alone', code: 'rate_limit', message: plain, expected: plain },
  ])('says what went wrong in plain words: $id', ({ code, message, expected }) => {
    expect(humanRunMessage(code, message)).toBe(expected)
  })
})

describe('report headline and key figure', () => {
  it('keeps the first sentence whole and pulls out its most telling number', () => {
    const summary =
      'Revenue is 2.1% ahead of plan for the week. Enterprise renewals carried it; self-serve is 4% below plan.'
    expect(reportHeadline(summary)).toBe('Revenue is 2.1% ahead of plan for the week.')
    expect(keyFigure(reportHeadline(summary))).toBe('2.1%')
    expect(keyFigure('4 invoices became overdue (31,200 EUR in total).')).toBe('31,200 EUR')
    expect(keyFigure('4 new tables landed this week.')).toBe('4')
    expect(keyFigure('Nothing changed.')).toBeNull()
    expect(reportHeadline(null)).toBeNull()
  })
})

describe('personalSuggestions', () => {
  const pin = (over: Partial<HomePin>) =>
    ({
      id: 'p1',
      artifact_id: 'a1',
      artifact_title: 'Support & usage',
      query_name: 'open_tickets',
      query_description: 'Open tickets',
      position: 0,
      available: true,
      ...over,
    }) as HomePin

  it('asks about the latest report and a moving number in plain words, skips a change from a base under 5, and never repeats a chat', () => {
    const moving = pin({
      last_value: {
        name: 'open_tickets',
        mode: 'viewer',
        columns: ['value', 'previous', 'good'],
        rows: [[29, 23, 'down']],
        row_count: 1,
        truncated: false,
      } as HomePin['last_value'],
    })
    const tiny = pin({
      id: 'p2',
      query_name: 'escalations',
      query_description: 'Escalations',
      last_value: {
        name: 'escalations',
        mode: 'viewer',
        columns: ['value', 'previous', 'good'],
        rows: [[3, 1, 'down']],
        row_count: 1,
        truncated: false,
      } as HomePin['last_value'],
    })
    const [report] = agentResults([reported('r1', '2026-10-21T06:00:00Z')], NOW)
    const out = personalSuggestions({
      pins: [tiny, moving],
      results: report ? [report] : [],
      chats: [
        { id: 'junk', title: 'helllo', message_count: 2, last_message_at: '2026-10-21T08:00:00Z' },
        {
          id: 's1',
          title: 'Price check: Northwind partner discounts',
          message_count: 4,
          last_message_at: '2026-10-20T08:00:00Z',
          answered: true,
        },
      ],
      now: NOW,
    })
    expect(out.map((s) => [s.label, s.reason, s.tone])).toEqual([
      ['Why did open tickets go up 26%?', 'Your number · Open tickets', 'bad'],
      [
        'What did the latest Morning variance scan report find?',
        'From Morning variance scan',
        'good',
      ],
    ])
    expect(out.some((s) => 'prompt' in s || s.label.startsWith('Pick up'))).toBe(false)
  })

  it('asks first about what changed today: an overdue task, a meeting soon, a failed agent', () => {
    const now = new Date('2026-10-22T09:10:00')
    const day = {
      tasks: [
        { id: 't2', title: 'Write the Q4 forecast commentary', due: '2026-10-23T17:00:00' },
        { id: 't1', title: 'Approve Tailspin credit note', due: '2026-10-21T17:00:00' },
      ],
      meetings: [
        {
          id: 'm1',
          title: 'Northwind renewal pricing',
          start: '2026-10-22T10:30:00',
          end: '2026-10-22T11:30:00',
        },
      ],
      agents: [
        { id: 'a1', name: 'Pipeline digest', failed: true },
        { id: 'a2', name: 'Cash watch', failed: true },
      ] as AgentIndexRow[],
      needs: [{ title: 'Cash watch', action: { label: 'See why', href: '#' } }],
    }
    const out = personalSuggestions({ pins: [], results: [], day, now })
    expect(out.map((s) => s.label)).toEqual([
      'What’s blocking the Tailspin credit note?',
      'Brief me for the Northwind renewal pricing meeting',
      'Why did Pipeline digest fail?',
    ])
    expect(out[1]?.reason).toMatch(/^Meeting at /)
    const later = personalSuggestions({
      pins: [],
      results: [],
      day: {
        ...day,
        needs: [{ title: 'Pipeline digest', action: { label: 'See why', href: '#' } }],
      },
      now: new Date('2026-10-22T16:00:00'),
    })
    expect(later.map((s) => s.label)).toEqual([
      'What’s blocking the Tailspin credit note?',
      'Why did Cash watch fail?',
    ])
  })

  it('drops the report question once any recent chat already asked it', () => {
    const [report] = agentResults([reported('r1', '2026-10-21T06:00:00Z')], NOW)
    const out = personalSuggestions({
      pins: [],
      results: report ? [report] : [],
      chats: [
        {
          id: 's2',
          title: 'Unmatched ledger lines in October',
          message_count: 3,
          last_message_at: '2026-10-21T08:30:00Z',
          answered: true,
        },
        {
          id: 's1',
          title: 'What did the latest Morning variance scan report find?',
          message_count: 2,
          last_message_at: '2026-10-21T08:00:00Z',
        },
      ],
      now: NOW,
    })
    expect(out).toEqual([])
    expect(sameQuestion('Why did MRR dip?', 'Pick up: something else')).toBe(false)
  })

  it('words a number question the way a person would ask it', () => {
    expect(numberQuestion('Revenue this month', { size: { amount: 8, unit: '%' } }, 'up')).toBe(
      'Why did revenue this month go up 8%?',
    )
    expect(numberQuestion('Gross margin', { size: { amount: 0.7, unit: 'pt' } }, 'up')).toBe(
      'Why did gross margin go up 0.7 pt?',
    )
    expect(
      numberQuestion(
        'Invoices sent vs target',
        { against: 'target', size: { amount: 14, unit: '%' } },
        'down',
      ),
    ).toBe('Why did invoices sent come in 14% under target?')
    expect(numberQuestion('MRR', {}, 'down')).toBe('Why did MRR go down?')
    expect(numberQuestion('Your questions', { size: { amount: 210, unit: '%' } }, 'up')).toBe(
      'Why did your questions go up 210%?',
    )
  })

  it('keeps the same order for a whole day and shuffles it the next', () => {
    const items = ['a', 'b', 'c', 'd', 'e'].map((id) => ({ id }))
    const morning = dayOrder(items, new Date(2026, 9, 22, 8))
    expect(dayOrder(items, new Date(2026, 9, 22, 17))).toEqual(morning)
    expect(
      dayOrder(items, new Date(2026, 9, 23, 8))
        .map((i) => i.id)
        .sort(),
    ).toEqual(['a', 'b', 'c', 'd', 'e'])
  })

  it('stays empty without history, so the generic ones are used', () => {
    expect(personalSuggestions({ pins: [pin({})], results: [], chats: [] })).toEqual([])
  })
})

describe('withoutFigure', () => {
  it('drops a parenthetical that repeats the tile figure', () => {
    expect(withoutFigure('4 invoices became overdue (31,200 EUR).', '31,200 EUR')).toBe(
      '4 invoices became overdue.',
    )
    expect(withoutFigure('Checked 14 entities.', '14')).toBe('Checked 14 entities.')
  })
})

describe('newForYou', () => {
  const update = (id: string, at: string, over: Partial<InboxItem> = {}) =>
    ({
      id,
      kind: 'artifact_share',
      title: `Shared ${id}`,
      reason: 'Shared with you',
      created_at: at,
      needs_you: false,
      resolved_by_you: false,
      ...over,
    }) as InboxItem

  it('shows every unread update newest first, five at most, and counts the rest like the Inbox', () => {
    const items = ['1', '2', '3', '4', '5', '6', '7'].map((d) =>
      update(d, `2026-10-1${d}T08:00:00Z`),
    )
    items.push(update('r', '2026-10-19T08:00:00Z', { read_at: '2026-10-19T09:00:00Z' }))
    items.push(update('old', '2026-10-01T08:00:00Z'))
    const { shown, more, total } = newForYou(items)
    expect(shown.map((r) => r.key)).toEqual(['7', '6', '5', '4', '3'])
    expect(more).toBe(3)
    expect(total).toBe(8)
    expect(newForYou(items, 12).more).toBe(7)
    expect(shown[0]?.href).toBe('/inbox?tab=updates&item=7')
  })
})

describe('figureChange', () => {
  const fig = (headline: string) => ({ headline, figure: keyFigure(headline) })

  it('compares a report figure with the last report when both are the same kind of number', () => {
    expect(figureAmount('31,200 EUR')).toEqual({ amount: 31200, unit: 'EUR' })
    expect(figureAmount('€22.8k')).toEqual({ amount: 22800, unit: '€' })
    expect(figureAmount('12 MB')).toEqual({ amount: 12, unit: '' })
    expect(
      figureChange(
        fig('4 invoices became overdue (31,200 EUR).'),
        fig('3 invoices became overdue (22,800 EUR).'),
      ),
    ).toMatchObject({
      movement: 'up',
      tone: 'neutral',
      text: '37% vs last report',
      short: '+37%',
      size: { unit: '%' },
    })
    expect(figureChange(fig('Margin is 31,200 EUR.'), fig('Churn is 4%.'))).toBeUndefined()
    expect(figureChange(fig('14 open tickets.'), { headline: null, figure: null })).toBeUndefined()
  })

  it('keeps the sign, says points for percentages, and stays quiet when nothing moved', () => {
    expect(keyFigure('Revenue is −5% behind plan.')).toBe('−5%')
    expect(figureChange(fig('Revenue is 5% ahead.'), fig('Revenue is −5% behind.'))?.text).toBe(
      '+10.0 pt vs last report',
    )
    expect(figureChange(fig('Churn is 5%.'), fig('Churn is 4%.'))?.text).toBe(
      '+1.0 pt vs last report',
    )
    expect(figureChange(fig('14 open tickets.'), fig('14 open tickets.'))).toBeUndefined()
    expect(figureChange(fig('3 invoices overdue.'), fig('12 accounts at risk.'))).toBeUndefined()
  })
})

describe('staleSince', () => {
  const success = { id: 'ok', finished_at: '2026-10-15T06:00:00Z' } as ScheduleRun
  const withRun = (run: Partial<ScheduleRun>) =>
    schedule({ last_success: success, last_run: { id: 'later', ...run } as ScheduleRun })

  it('says whether a newer run failed or is still running past its grace time', () => {
    expect(
      staleReason(
        withRun({ status: 'running', started_at: '2026-10-20T06:00:00Z' }),
        success.finished_at!,
        NOW,
      ),
    ).toBe('running')
    expect(
      staleReason(
        withRun({ status: 'failed', finished_at: '2026-10-16T06:00:00Z' }),
        success.finished_at!,
        NOW,
      ),
    ).toBe('failed')
  })

  it('marks a report stale when a later run failed, expired, waits for input or runs too long', () => {
    expect(
      staleSince(
        withRun({ status: 'failed', finished_at: '2026-10-16T06:00:00Z' }),
        success.finished_at!,
        NOW,
      ),
    ).toBe(true)
    expect(
      staleSince(
        withRun({ status: 'expired', finished_at: '2026-10-16T06:00:00Z' }),
        success.finished_at!,
        NOW,
      ),
    ).toBe(true)
    expect(
      staleSince(
        withRun({ status: 'needs_attention', finished_at: '2026-10-16T06:00:00Z' }),
        success.finished_at!,
        NOW,
      ),
    ).toBe(true)
    expect(
      staleSince(
        withRun({ status: 'running', started_at: '2026-10-20T06:00:00Z' }),
        success.finished_at!,
        NOW,
      ),
    ).toBe(true)
    expect(
      staleSince(
        withRun({ status: 'running', started_at: '2026-10-21T08:30:00Z' }),
        success.finished_at!,
        NOW,
      ),
    ).toBe(false)
    expect(
      staleSince(schedule({ last_success: success, last_run: success }), success.finished_at!, NOW),
    ).toBe(false)
  })
})

describe('suggestedNumbers skips work counts', () => {
  it('does not offer “Checked 14 entities” as a number', () => {
    const row = schedule({
      last_success: {
        id: 'r',
        finished_at: '2026-10-21T06:00:00Z',
        summary: 'Checked 14 entities. Nothing unusual.',
      } as ScheduleRun,
    })
    expect(suggestedNumbers(agentResults([row], NOW), 2, NOW)).toEqual([])
  })
})

describe('meeting brief wording', () => {
  it('names the meeting naturally', () => {
    expect(briefLabel('Northwind renewal pricing')).toBe(
      'Brief me for the Northwind renewal pricing meeting',
    )
    expect(briefLabel('Weekly pipeline review')).toBe('Brief me for the Weekly pipeline review')
  })
})
