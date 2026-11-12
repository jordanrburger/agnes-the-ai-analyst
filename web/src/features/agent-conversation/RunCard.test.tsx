import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { FINISHED_WORD } from '../../patterns/statusWords'
import { stopOffText } from '../agents-list/runStop'
import { RunCard } from './RunCard'
import type { RunCardData, RunCardHandlers, RunCardItem } from './runCardModel'

const now = new Date('2026-10-15T12:00:00Z').getTime()

const item = (over: Partial<RunCardItem> = {}): RunCardItem => ({
  run_id: 'r1',
  schedule_id: 's1',
  schedule_name: 'Weekly close',
  headline: 'Two accounts moved',
  body: 'Revenue **grew** 4%.',
  moment: '2026-10-15T09:00:00Z',
  files: [{ name: 'close.csv', url: '/files/close.csv', kind: 'table' }],
  ...over,
})

const card = (over: Partial<RunCardData>): RunCardData => ({
  type: 'findings',
  items: [item()],
  expanded: false,
  working: false,
  live: true,
  now,
  ...over,
})

function handlers(): RunCardHandlers {
  return {
    onAsk: vi.fn(),
    onDetails: vi.fn(),
    onRunAgain: vi.fn(),
    onStop: vi.fn(),
    onToggle: vi.fn(),
  }
}

describe('RunCard', () => {
  it('shows a queued run without claiming execution time or a stuck executor', () => {
    render(
      <RunCard
        card={card({
          type: 'live',
          items: [item({ status: 'queued', live: true, started_at: '2026-10-14T09:00:00Z' })],
        })}
        on={handlers()}
      />,
    )
    expect(screen.getByText('Queued · Weekly close')).toBeInTheDocument()
    expect(screen.queryByText(/Running|has not finished|25 hours/)).toBeNull()
  })
  it('keeps an unscheduled run identity and durable delivery receipts without offering Run again', async () => {
    const on = handlers()
    const run = item({
      schedule_id: null,
      schedule_name: null,
      error: { text: 'The run could not finish.' },
      background_updates: [
        { update_id: 'u1', run_id: 'r1', state: 'delivered', phase: 'running' },
        {
          update_id: 'u2',
          run_id: 'r1',
          state: 'unconfirmed',
          phase: 'running',
          reason: 'delivery_unconfirmed',
        },
      ],
    })
    render(<RunCard card={card({ type: 'failed', items: [run] })} on={on} />)
    expect(screen.queryByRole('button', { name: 'Run again' })).toBeNull()
    expect(screen.getByText('Update delivered to the run.')).toBeInTheDocument()
    expect(screen.getByText(/Update delivery is unconfirmed/)).toBeInTheDocument()
    expect(screen.queryByText(/Scheduled run/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /Run details/ }))
    expect(on.onDetails).toHaveBeenCalledWith('r1')
  })
  it('shows findings with their files and calls the handlers', async () => {
    const on = handlers()
    render(<RunCard card={card({})} on={on} />)
    expect(screen.getByText('Found something')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /close\.csv/ })).toHaveAttribute(
      'href',
      '/files/close.csv',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Ask about this' }))
    await userEvent.click(screen.getByRole('button', { name: 'Run details' }))
    expect(on.onAsk).toHaveBeenCalledWith(expect.objectContaining({ run_id: 'r1' }))
    expect(on.onDetails).toHaveBeenCalledWith('r1')
  })

  it('calls a run from before reports were recorded Finished, not a finding', () => {
    render(<RunCard card={card({ type: 'finished' })} on={handlers()} />)
    expect(screen.getByText(FINISHED_WORD)).toBeInTheDocument()
  })

  it('hides Ask about this in a read-only conversation', () => {
    render(<RunCard card={card({ live: false })} on={handlers()} />)
    expect(screen.queryByRole('button', { name: 'Ask about this' })).toBeNull()
  })

  it('shows a question with Answer', async () => {
    const on = handlers()
    render(
      <RunCard
        card={card({ type: 'question', items: [item({ headline: 'Which region?' })] })}
        on={on}
      />,
    )
    expect(screen.getByText(/^Needs you/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Answer' }))
    expect(on.onAsk).toHaveBeenCalledWith(expect.objectContaining({ run_id: 'r1' }))
    expect(on.onDetails).not.toHaveBeenCalled()
  })

  it('opens the run when Answer is pressed in a read-only conversation', async () => {
    const on = handlers()
    render(
      <RunCard
        card={card({ type: 'question', live: false, items: [item({ headline: 'Which region?' })] })}
        on={on}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Answer' }))
    expect(on.onDetails).toHaveBeenCalledWith('r1')
    expect(on.onAsk).not.toHaveBeenCalled()
  })

  it('leads a failure with its fix and leaves out Run again, which cannot help', () => {
    const on = handlers()
    const failed = item({
      error: {
        text: 'The connection expired.',
        fix: { label: 'Reconnect Sheets', href: '/connect' },
      },
    })
    render(<RunCard card={card({ type: 'failed', items: [failed] })} on={on} />)
    expect(screen.getByText('The connection expired.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Reconnect Sheets' })).toHaveAttribute(
      'href',
      '/connect',
    )
    expect(screen.queryByRole('button', { name: 'Run again' })).toBeNull()
  })

  it('offers Run again for a failure with no known fix', async () => {
    const on = handlers()
    render(
      <RunCard
        card={card({ type: 'failed', items: [item({ error: { text: 'It timed out.' } })] })}
        on={on}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Run again' }))
    expect(on.onRunAgain).toHaveBeenCalled()
  })

  it('shows Running instead of actions while a rerun is working', () => {
    render(
      <RunCard card={card({ type: 'failed', items: [item()], working: true })} on={handlers()} />,
    )
    expect(screen.getByText('Running')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Run again' })).toBeNull()
  })

  it('folds repeated failures and lists them when expanded', async () => {
    const on = handlers()
    const items = [item({ run_id: 'a' }), item({ run_id: 'b', moment: '2026-10-15T10:00:00Z' })]
    const { rerender } = render(<RunCard card={card({ type: 'failed', items })} on={on} />)
    expect(screen.getByText(/Failed 2 times in a row, since/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show the runs' }))
    expect(on.onToggle).toHaveBeenCalled()
    rerender(<RunCard card={card({ type: 'failed', items, expanded: true })} on={on} />)
    expect(screen.getAllByRole('button', { name: 'Run details' })).toHaveLength(2)
  })

  it('shows quiet checks as one muted expandable line', async () => {
    const on = handlers()
    const items = [item({ run_id: 'a' }), item({ run_id: 'b' })]
    render(<RunCard card={card({ type: 'quiet', items })} on={on} />)
    await userEvent.click(screen.getByRole('button', { name: /Nothing new · 2 checks/ }))
    expect(on.onToggle).toHaveBeenCalled()
  })

  it('offers Review and the fix for an approval it could not get', async () => {
    const on = handlers()
    const asked = item({
      status: 'needs_attention',
      headline: 'Wanted to email the 3 reminders',
      error: {
        text: 'Nobody was there to approve sending email.',
        fix: { label: 'Allow the tool it needed', href: '/agents?open=a1&section=approvals' },
      },
    })
    render(<RunCard card={card({ type: 'question', items: [asked] })} on={on} />)
    expect(screen.queryByRole('button', { name: 'Answer' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Review' }))
    expect(on.onDetails).toHaveBeenCalledWith('r1')
    expect(screen.getByRole('link', { name: 'Allow the tool it needed' })).toHaveAttribute(
      'href',
      '/agents?open=a1&section=approvals',
    )
  })

  it('leaves out Run again while a run of that schedule is still going', () => {
    render(
      <RunCard
        card={card({
          type: 'failed',
          items: [item({ error: { text: 'It timed out.' } })],
          busy: true,
        })}
        on={handlers()}
      />,
    )
    expect(screen.queryByRole('button', { name: 'Run again' })).toBeNull()
  })

  it('shows a run that is running too long with Stop behind a confirmation', async () => {
    const on = handlers()
    const hung = item({
      live: true,
      status: 'running',
      started_at: '2026-10-14T11:00:00Z',
      moment: '2026-10-14T11:00:00Z',
    })
    render(<RunCard card={card({ type: 'live', items: [hung] })} on={on} />)
    expect(screen.getByText(/^Running too long · 25/)).toBeInTheDocument()
    expect(screen.getByText('Weekly close has not finished')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stop run' }))
    expect(on.onStop).toHaveBeenCalledWith(expect.objectContaining({ run_id: 'r1' }))
  })

  it('tells an admin where stopping is turned off instead of asking an admin', () => {
    const hung = item({
      live: true,
      status: 'running',
      can_cancel: false,
      started_at: '2026-10-14T11:00:00Z',
      moment: '2026-10-14T11:00:00Z',
    })
    const { rerender } = render(
      <RunCard card={card({ type: 'live', items: [hung], admin: true })} on={handlers()} />,
    )
    expect(screen.getByText((text) => text.endsWith(stopOffText(true)))).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
    rerender(<RunCard card={card({ type: 'live', items: [hung] })} on={handlers()} />)
    expect(screen.getByText((text) => text.endsWith(stopOffText(false)))).toBeInTheDocument()
  })

  it('shows a run whose stop was already requested the same as one being stopped here', () => {
    const hung = item({
      live: true,
      status: 'running',
      can_cancel: false,
      started_at: '2026-10-14T11:00:00Z',
      moment: '2026-10-14T11:00:00Z',
    })
    const { container, rerender } = render(
      <RunCard
        card={card({ type: 'live', items: [hung], stopping: true, admin: true })}
        on={handlers()}
      />,
    )
    const stopping = container.textContent
    rerender(
      <RunCard
        card={card({ type: 'live', items: [{ ...hung, cancel_requested: true }], admin: true })}
        on={handlers()}
      />,
    )
    expect(container.textContent).toBe(stopping)
  })

  it('shows a run still within its time as a quiet running line', () => {
    const running = item({ live: true, status: 'running', started_at: '2026-10-15T11:50:00Z' })
    render(<RunCard card={card({ type: 'live', items: [running] })} on={handlers()} />)
    expect(screen.getByText(/^Running · Weekly close · 10/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()
  })

  it('shows fixed and stopped runs as single lines', () => {
    const { rerender } = render(<RunCard card={card({ type: 'fixed' })} on={handlers()} />)
    expect(screen.getByText(/fixed by the next run/)).toBeInTheDocument()
    rerender(<RunCard card={card({ type: 'stopped' })} on={handlers()} />)
    expect(screen.getByText(/^Stopped/)).toBeInTheDocument()
  })
})

describe('RunCard one-click fixes', () => {
  function fakeApi(routes: Record<string, unknown>) {
    const sent: { method: string; path: string; body: unknown }[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      const path = new URL(req.url).pathname
      const body = req.method === 'GET' ? null : await req.json().catch(() => null)
      sent.push({ method: req.method, path, body })
      const out = routes[`${req.method} ${path}`]
      return new Response(JSON.stringify(out ?? {}), {
        status: out === undefined ? 404 : 200,
        headers: { 'Content-Type': 'application/json' },
      })
    })
    return { api: createApiClient('', 'http://localhost'), sent }
  }

  afterEach(() => vi.unstubAllGlobals())

  it('allows the tool a waiting run needed without leaving the conversation', async () => {
    const { api, sent } = fakeApi({
      'GET /api/v1/agents/a1/tool-approvals': {
        approvals: [],
        available: [
          { key: 'agnes:post_note', label: 'post_note', source: 'agnes', mutating: true },
        ],
      },
      'PUT /api/v1/agents/a1/tool-approvals': { approvals: ['agnes:post_note'], available: [] },
      'POST /api/v1/agent-runs/attention/acknowledge': { acknowledged: 1, count: 0 },
    })
    const waiting = item({
      status: 'needs_attention',
      error: {
        text: 'It wanted to post a note',
        fix: {
          label: 'Allow the tool it needed',
          href: '/agents?open=a1&section=approvals&tool=mcp__agnes__post_note',
        },
      },
    })
    render(
      <RunCard card={card({ type: 'question', items: [waiting] })} on={handlers()} api={api} />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Allow tool' }))
    expect(
      await screen.findByText(
        /Allowed post_note for the agent\. Run it again when you are ready\./,
      ),
    ).toBeInTheDocument()
    expect(sent.find((call) => call.method === 'PUT')?.body).toEqual({
      approvals: ['agnes:post_note'],
    })
    expect(screen.queryByRole('button', { name: 'Allow tool' })).toBeNull()
  })

  it('keeps the plain link when no api is given', () => {
    const waiting = item({
      status: 'needs_attention',
      error: {
        text: 'It wanted to post a note',
        fix: {
          label: 'Allow the tool it needed',
          href: '/agents?open=a1&section=approvals&tool=x',
        },
      },
    })
    render(<RunCard card={card({ type: 'question', items: [waiting] })} on={handlers()} />)
    expect(screen.getByRole('link', { name: 'Allow the tool it needed' })).toBeInTheDocument()
  })
})

describe('RunCard · run reading switched on', () => {
  beforeEach(() => {
    const node = document.createElement('script')
    node.id = 'agnes-bootstrap'
    node.type = 'application/json'
    node.textContent = JSON.stringify({ switches: { agents_inbox_next: true } })
    document.body.appendChild(node)
  })
  afterEach(() => document.getElementById('agnes-bootstrap')?.remove())

  it('collapses a long report until it is opened', async () => {
    const long = 'Revenue grew. '.repeat(60)
    render(<RunCard card={card({ items: [item({ body: long })] })} on={handlers()} />)
    const toggle = screen.getByRole('button', { name: 'Show full report' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(toggle)
    expect(screen.getByRole('button', { name: 'Show less' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('opens a long report that the reader jumped to', () => {
    const long = 'Revenue grew. '.repeat(60)
    render(<RunCard card={card({ items: [item({ body: long })] })} on={handlers()} reveal />)
    expect(screen.getByRole('button', { name: 'Show less' })).toBeInTheDocument()
  })

  it('shows a short report whole, with nothing to open', () => {
    render(<RunCard card={card({})} on={handlers()} />)
    expect(screen.queryByRole('button', { name: 'Show full report' })).toBeNull()
  })

  it('leads a finished run with its schedule and time, not a status word', () => {
    render(<RunCard card={card({ type: 'finished' })} on={handlers()} />)
    expect(screen.queryByText(FINISHED_WORD)).toBeNull()
    expect(screen.getByRole('button', { name: /^Run details: Weekly close/ })).toBeInTheDocument()
  })
})
