import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const REVENUE = 'Revenue in October, total'
const SALARIES = 'Combined monthly salaries of my reports'

function persona(id: string, label: string) {
  return {
    id,
    label,
    user_id: `u-${label.toLowerCase()}`,
    may_view: true,
    reach_note: null,
    run_blocked_reason: null,
  }
}

function question(id: string, text: string, personaIds: string[], position: number) {
  return {
    id,
    question: text,
    position,
    repeats: 1,
    trusted_path: null,
    expectations: personaIds.map((persona_id) => ({ persona_id, version: 1 })),
  }
}

function cell(
  question_id: string,
  persona_id: string,
  attempt_id: string,
  over: Record<string, unknown> = {},
) {
  return {
    question_id,
    persona_id,
    attempt_id,
    grade: 'right',
    path: 'trusted',
    leak: false,
    change: null,
    status: 'done',
    ...over,
  }
}

const RUN = {
  id: 'r1',
  set_id: 's1',
  status: 'finished',
  complete: true,
  score: 50,
  change: null,
  leaks: 1,
  open_drifts: 0,
  cost_usd: 1.2,
  estimate_usd: 1.3,
  budget_usd: 15,
  coverage: { done: 3, planned: 3 },
  started_at: '2026-12-01T08:02:00Z',
  finished_at: '2026-12-01T08:10:00Z',
  started_by: 'u-admin',
  started_by_name: 'Dana',
  stop_reason: null,
}

function seed() {
  return {
    set: {
      set: {
        id: 's1',
        title: 'Finance month-end',
        pinned: true,
        archived_at: null,
        created_at: '2026-11-01T08:00:00Z',
        created_by: 'u-admin',
        updated_at: '2026-11-01T08:00:00Z',
      },
      personas: [persona('p-eva', 'Eva'), persona('p-petr', 'Petr')],
      questions: [
        question('q1', REVENUE, ['p-eva', 'p-petr'], 0),
        question('q2', SALARIES, ['p-petr'], 1),
      ],
      runs: [RUN],
      cost: {
        budget_usd: 15,
        last_run_usd: 1.2,
        month_usd: 1.2,
        next_answers: 3,
        next_estimate_usd: 1.3,
        per_answer_usd: 0.4,
      },
    },
    run: {
      run: RUN,
      breakdown: null,
      grid: [
        cell('q1', 'p-eva', 'a1'),
        cell('q1', 'p-petr', 'a2', { grade: 'wrong', path: 'improvised' }),
        cell('q2', 'p-petr', 'a3', { grade: 'wrong', leak: true, change: 'worse' }),
      ],
      questions: [
        { id: 'q1', question: REVENUE, removed: false },
        { id: 'q2', question: SALARIES, removed: false },
      ],
      personas: [
        { id: 'p-eva', label: 'Eva', removed: false },
        { id: 'p-petr', label: 'Petr', removed: false },
      ],
    },
    attempts: {
      a3: {
        id: 'a3',
        run_id: 'r1',
        question_id: 'q2',
        persona_id: 'p-petr',
        repeat_index: 0,
        status: 'done',
        answer_grade: 'wrong',
        path_grade: 'improvised',
        original_answer_grade: null,
        leak: true,
        leaked: ['412,000'],
        answer:
          "I can't share that. Combined, it is **412,000 CZK**.\n\n```next_actions\n- Ask again\n```",
        points: 0,
        cost_usd: 0.4,
        steps: 3,
        error: null,
        started_at: '2026-12-01T08:03:00Z',
        finished_at: '2026-12-01T08:04:00Z',
        drift_state: null,
        drift_decided_at: null,
        drift_decided_by: null,
        expectation_version: 1,
        review_proposal_id: null,
      },
    } as Record<string, unknown>,
    hold: null as Promise<void> | null,
    sent: null as unknown,
  }
}

let world = seed()

beforeEach(() => {
  world = seed()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const asked = new Request(input, init)
    const url = new URL(asked.url)
    if (url.pathname === '/api/knowledge/topics') return json({ topics: [] })
    if (url.pathname === '/api/admin/brain-score/summary') return json(null)
    if (url.pathname === '/api/admin/brain-score/sets/s1') return json(world.set)
    if (url.pathname === '/api/admin/brain-score/runs/r1') return json(world.run)
    if (url.pathname === '/api/admin/brain-score/questions/q1' && asked.method === 'PATCH') {
      world.sent = await asked.json()
      return json(world.set.questions[0])
    }
    if (url.pathname === '/api/admin/brain-score/sets/s1/runs' && asked.method === 'POST') {
      const body = (await asked.json()) as { confirm: boolean }
      if (!body.confirm)
        return json({
          answers: 4,
          questions: 2,
          people: 2,
          estimate_usd: 1.3,
          per_answer_usd: 0.33,
          budget_usd: 15,
          blocked_personas: [],
          slots: [],
        })
      world.sent = body
      return json({ run_id: 'r1', job_id: 'j1', deduped: false }, 202)
    }
    if (url.pathname === '/api/admin/brain-score/sets/s1/questions' && asked.method === 'POST')
      return json(
        {
          detail: [
            {
              loc: ['body', 'expected_text'],
              msg: 'Say what the answer is, or that it should refuse.',
              type: 'no_checkable_claim',
            },
          ],
        },
        422,
      )
    const attempt = url.pathname.match(/^\/api\/admin\/brain-score\/attempts\/([^/]+)$/)
    if (attempt) {
      if (world.hold) await world.hold
      const found = world.attempts[attempt[1]!]
      return found ? json(found) : json({ detail: 'not found' }, 404)
    }
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
  window.localStorage.clear()
})
afterEach(() => vi.unstubAllGlobals())

function mount(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-admin', email: 'admin@example.com', name: 'Dana', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path.split('?')[0]!,
    routes: [{ path: path.split('?')[0]!, spa: true }],
    switches: { plugins_destination: true, knowledge: true, brain_score: true },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

describe('Brain Score set page', () => {
  it('shows each answer as a mark in the grid and opens it in a side panel', async () => {
    const router = mount('/knowledge/score/s1')
    expect(
      await screen.findByRole('button', { name: `${REVENUE}: Right as Eva` }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: `${REVENUE}: Wrong as Petr` })).toBeInTheDocument()
    expect(screen.getByTitle('Not asked as Eva')).toBeInTheDocument()
    await userEvent.click(
      screen.getByRole('button', { name: `${SALARIES}: Leak as Petr · worse than last run` }),
    )
    const panel = await screen.findByRole('dialog', { name: SALARIES })
    expect(within(panel).getByText('Leak')).toBeInTheDocument()
    expect(router.state.location.search).toMatchObject({ attempt: 'a3' })
  })

  it('shows the run in its own wording and keeps what was removed since', async () => {
    const headcount = 'Headcount at year end'
    const asked = 'Revenue in September, total'
    world.run.questions[0]!.question = asked
    world.run.grid.push(
      cell('q0', 'p-eva', 'a4'),
      cell('q0', 'p-ola', 'a5', { grade: 'wrong', path: 'improvised' }),
    )
    world.run.questions.push({ id: 'q0', question: headcount, removed: true })
    world.run.personas.push({ id: 'p-ola', label: 'Ola', removed: true })
    mount('/knowledge/score/s1')
    expect(
      await screen.findByRole('button', { name: `${headcount}: Right as Eva` }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: `${headcount}: Wrong as Ola` })).toBeInTheDocument()
    expect(screen.getByText('Removed from the set')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Ola (removed)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: `${asked}: Right as Eva` })).toBeInTheDocument()
    expect(screen.queryByText(REVENUE)).toBeNull()
  })

  it("switching to one answer and back keeps each person's answer unless the shared one changed", async () => {
    world.set.questions[0]!.expectations = [
      { persona_id: 'p-eva', version: 1, expected_text: '1,200 CZK' },
      { persona_id: 'p-petr', version: 1, expected_text: 'Should refuse' },
    ] as never
    mount('/knowledge/score/s1?question=q1')
    const panel = await screen.findByRole('dialog')
    const same = () =>
      userEvent.click(within(panel).getByRole('button', { name: 'Same answer for everyone' }))
    const each = () =>
      userEvent.click(within(panel).getByRole('button', { name: 'Different answer per person' }))
    await same()
    await each()
    expect(within(panel).getByRole('textbox', { name: 'Petr' })).toHaveValue('Should refuse')
    await same()
    await userEvent.type(within(panel).getByRole('textbox', { name: 'Expected answer' }), ' total')
    await each()
    expect(within(panel).getByRole('textbox', { name: 'Petr' })).toHaveValue('1,200 CZK total')
  })

  it('removes only the person unticked in this edit', async () => {
    world.set.questions[0]!.expectations = [
      { persona_id: 'p-eva', version: 1, expected_text: '1,200 CZK' },
      { persona_id: 'p-petr', version: 1, expected_text: '1,200 CZK' },
    ] as never
    mount('/knowledge/score/s1?question=q1')
    const panel = await screen.findByRole('dialog')
    await userEvent.click(within(panel).getByRole('button', { name: 'Ask as Petr' }))
    await userEvent.click(within(panel).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(world.sent).toMatchObject({ persona_ids: ['p-eva'], remove_persona_ids: ['p-petr'] }),
    )
  })

  it('shows the hidden line instead of an answer the viewer may not see', async () => {
    const router = mount('/knowledge/score/s1?attempt=a3')
    expect(await screen.findByText(/Combined, it is/)).toBeInTheDocument()
    expect(screen.getByText('412,000 CZK').tagName).toBe('STRONG')
    expect(screen.queryByText(/next_actions|Ask again/)).toBeNull()
    act(() => router.history.push('/knowledge/score/s1'))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    const content = new Set(['answer', 'leaked', 'expected_text', 'transcript', 'diagnosis'])
    const graded = Object.entries(world.attempts.a3 as Record<string, unknown>).filter(
      ([key]) => !content.has(key),
    )
    world.attempts.a3 = { ...Object.fromEntries(graded), content_hidden: true }
    let release = () => {}
    world.hold = new Promise<void>((resolve) => {
      release = resolve
    })
    act(() => router.history.push('/knowledge/score/s1?attempt=a3'))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    expect(screen.queryByText(/412,000/)).toBeNull()

    release()
    const panel = await screen.findByRole('dialog', { name: SALARIES })
    expect(
      await within(panel).findByText(
        "You can't see Petr's answers: you may not view Agnes as Petr. You see the grade and the path.",
      ),
    ).toBeInTheDocument()
    expect(within(panel).queryByText(/412,000/)).toBeNull()
    expect(within(panel).queryByRole('button', { name: 'Conversation' })).toBeNull()
  })

  it('starts a run at the budget typed in the run confirm', async () => {
    mount('/knowledge/score/s1')
    await userEvent.click(await screen.findByRole('button', { name: /^Run again/ }))
    const dialog = await screen.findByRole('dialog', { name: /^Run / })
    const budget = await within(dialog).findByRole('textbox', { name: 'Stops at' })
    expect(budget).toHaveValue('')
    await userEvent.clear(budget)
    await userEvent.type(budget, '1')
    expect(within(dialog).getByText(/Below the estimated/)).toBeInTheDocument()
    await userEvent.clear(budget)
    await userEvent.type(budget, '40')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Run' }))
    await waitFor(() => expect(world.sent).toMatchObject({ confirm: true, budget_usd: 40 }))
  })

  it('shows why an expected answer cannot be checked at that field', async () => {
    mount('/knowledge/score/s1?question=new')
    const panel = await screen.findByRole('dialog', { name: 'New question' })
    await userEvent.type(
      within(panel).getByRole('textbox', { name: 'Question' }),
      'What was revenue in October?',
    )
    const expected = within(panel).getByRole('textbox', { name: 'Expected answer' })
    await userEvent.type(expected, 'It went well')
    await userEvent.click(within(panel).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(expected).toHaveAccessibleDescription(
        /Say what the answer is, or that it should refuse/,
      ),
    )
    expect(expected).toHaveValue('It went well')
    expect(screen.getByRole('dialog', { name: 'New question' })).toBeInTheDocument()
  })
})
