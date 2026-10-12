import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ScheduleAttentionPanel, scheduleHeadline } from './ScheduleAttentionPanel'
import { Providers, currentApi, json, notification, stubApi } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

describe('scheduleHeadline', () => {
  it.each([
    ['Asking you a question', 'Pipeline digest is asking you'],
    ['Tool call refused', 'Pipeline digest needs you'],
    ['Run failed: timed out', 'Pipeline digest failed'],
    [null, 'Pipeline digest failed'],
  ])('%s', (body, headline) => {
    expect(scheduleHeadline('Pipeline digest', body)).toBe(headline)
  })
})

const ITEM = notification({
  kind: 'agent_schedule_attention',
  title: 'Pipeline digest',
  body: 'Asking you a question',
  url: '/agents/schedules?show=attention',
  target_type: 'agent_schedule',
  target_id: 's1',
  reason: 'You own this schedule',
})

const ROW = {
  id: 's1',
  name: 'Pipeline digest',
  agent_slug: 'digest',
  attention_run_ids: ['run1'],
}

function mountPanel(item = ITEM, rows: unknown[] = [ROW]) {
  stubApi({
    'GET /api/v1/agent-schedules': () => json({ data: rows, runs_available: true }),
    'GET /api/v1/agents/digest/runs/run1': () =>
      json({ id: 'run1', attention_reason: 'Which week should it cover?' }),
  })
  const onOpenPage = vi.fn()
  render(
    <Providers>
      <ScheduleAttentionPanel
        api={currentApi()}
        item={item}
        scheduleId="s1"
        onOpenPage={onOpenPage}
        onMarkRead={vi.fn()}
      />
    </Providers>,
  )
  return onOpenPage
}

describe('ScheduleAttentionPanel', () => {
  it('quotes the question from the run and links to that schedule', async () => {
    const onOpenPage = mountPanel()
    expect(
      screen.getByRole('heading', { name: 'Pipeline digest is asking you' }),
    ).toBeInTheDocument()
    expect(await screen.findByText('Which week should it cover?')).toBeInTheDocument()
    const link = await screen.findByRole('link', { name: 'Open schedule' })
    expect(link).toHaveAttribute('href', '/agents/schedules#schedule-s1')
    await userEvent.click(link)
    expect(onOpenPage).toHaveBeenCalledWith(expect.anything(), '/agents/schedules#schedule-s1')
  })

  it('does not quote a run when several are waiting and the notified one is unknown', async () => {
    mountPanel(ITEM, [{ ...ROW, attention_run_ids: ['run1', 'run2'] }])
    await screen.findByRole('link', { name: 'Open schedule' })
    expect(screen.queryByText('Which week should it cover?')).toBeNull()
  })

  it('quotes the body text when it carries one', async () => {
    mountPanel({ ...ITEM, body: 'Asking you something · Which quarter?' })
    expect(await screen.findByText('Which quarter?')).toBeInTheDocument()
  })

  it('never links to the empty list when the schedule is gone', async () => {
    mountPanel(ITEM, [])
    expect(await screen.findByText('This schedule doesn’t exist any more.')).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('quotes the failure reason from the body when the run fetch fails', async () => {
    stubApi({
      'GET /api/v1/agent-schedules': () => json({ data: [ROW], runs_available: true }),
      'GET /api/v1/agents/digest/runs/run1': () => json({ detail: 'nope' }, 500),
    })
    render(
      <Providers>
        <ScheduleAttentionPanel
          api={currentApi()}
          item={{ ...ITEM, body: 'Run failed: Connection timed out' }}
          scheduleId="s1"
          onOpenPage={vi.fn()}
          onMarkRead={vi.fn()}
        />
      </Providers>,
    )
    expect(await screen.findByText('Connection timed out')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open schedule' })).toBeInTheDocument()
  })

  it('without a schedule id shows the quote and a link to the attention list', async () => {
    stubApi({})
    render(
      <Providers>
        <ScheduleAttentionPanel
          api={currentApi()}
          item={{ ...ITEM, body: 'Asking you something · Which quarter?', target_id: null }}
          scheduleId={null}
          onOpenPage={vi.fn()}
          onMarkRead={vi.fn()}
        />
      </Providers>,
    )
    expect(screen.getByText('Which quarter?')).toBeInTheDocument()
    const link = screen.getByRole('link', { name: 'Open schedules' })
    expect(link).toHaveAttribute('href', '/agents/schedules?show=attention')
  })
})
