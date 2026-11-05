import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { ReportOrAskDialog, menuWithReport } from './ReportOrAsk'
import { intentChoices, joinNames, reportErrorText, type ReportTarget } from './report'

vi.mock('../../patterns/toast', () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}))

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

interface Seen {
  method: string
  path: string
  query: URLSearchParams
  body: unknown
}

let seen: Seen[]
let routes: Record<string, (seen: Seen) => Response>

beforeEach(() => {
  seen = []
  routes = {}
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const entry: Seen = {
      method: req.method,
      path: url.pathname,
      query: url.searchParams,
      body: req.method === 'POST' ? await req.json() : null,
    }
    seen.push(entry)
    const handler = routes[`${req.method} ${url.pathname}`]
    return handler ? handler(entry) : json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

const route = (over: Record<string, unknown> = {}) => ({
  recipients: [{ user_id: 'u1', name: 'Olga Petrova', role: 'owner' }],
  no_owner: false,
  needs_area: false,
  intents: ['wrong', 'undecided', 'define'],
  ...over,
})

function mount(target: ReportTarget, onClose = vi.fn()) {
  const api = createApiClient('csrf', 'http://localhost')
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ReportOrAskDialog api={api} target={target} onClose={onClose} />
    </QueryClientProvider>,
  )
  return onClose
}

const METRIC: ReportTarget = { type: 'metric', id: 'finance/arr', name: 'ARR' }

describe('Report or ask', () => {
  it('shows who it goes to before anything is sent, and sends the note', async () => {
    routes['GET /api/knowledge/reports/route'] = () => json(route())
    routes['POST /api/knowledge/reports'] = () =>
      json({ sent_to: ['Olga Petrova'], stored_as: { type: 'semantic_feedback', id: 's1' } }, 201)
    const onClose = mount(METRIC)
    expect(await screen.findByText('Goes to Olga Petrova, owner')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /This is wrong/ })).toBeChecked()
    await userEvent.type(screen.getByLabelText(/What’s wrong\?/), 'It counts test accounts.')
    const send = screen.getByRole('button', { name: 'Send to Olga Petrova' })
    expect(send).not.toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(send)
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Sent to Olga Petrova'))
    const post = seen.find((s) => s.method === 'POST')!
    expect(post.body).toEqual({
      target_type: 'metric',
      target_id: 'finance/arr',
      intent: 'wrong',
      note: 'It counts test accounts.',
    })
    expect(onClose).toHaveBeenCalled()
  })

  it('says so when nobody owns the item', async () => {
    routes['GET /api/knowledge/reports/route'] = () =>
      json(
        route({
          no_owner: true,
          recipients: [{ user_id: 'a1', name: 'Admin', role: 'nobody owns it yet' }],
        }),
      )
    mount({ type: 'glossary_term', id: 'g/arr', name: 'ARR' })
    expect(await screen.findByText('Goes to Admin. Nobody owns it yet.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send to Admin' })).toBeInTheDocument()
  })

  it('tells the person who looks after the item that it goes to the admins', async () => {
    routes['GET /api/knowledge/reports/route'] = () =>
      json(route({ no_owner: true, recipients: [] }))
    mount({ type: 'metric', id: 'm', name: 'ARR' })
    expect(
      await screen.findByText('You look after this. It will be filed for the admins.'),
    ).toBeInTheDocument()
    routes['GET /api/knowledge/reports/route'] = () =>
      json(
        route({
          no_owner: true,
          recipients: [{ user_id: 'a1', name: 'Admin', role: 'nobody else owns it' }],
        }),
      )
  })

  it('offers only “This is wrong” on decisions and decision requests', async () => {
    routes['GET /api/knowledge/reports/route'] = () => json(route())
    mount({ type: 'decision', id: 'd1', name: 'Fiscal year' })
    await screen.findByText(/Goes to/)
    expect(screen.getAllByRole('radio')).toHaveLength(1)
    expect(screen.getByRole('radio', { name: /This is wrong/ })).toBeInTheDocument()
  })

  it('hides the asks that make no sense for an agreed item', async () => {
    routes['GET /api/knowledge/reports/route'] = () => json(route())
    mount({ ...METRIC, hide: ['define'] })
    await screen.findByText(/Goes to/)
    expect(screen.queryByRole('radio', { name: /We need this defined/ })).toBeNull()
    expect(screen.getByRole('radio', { name: /Nobody has decided this/ })).toBeInTheDocument()
  })

  it('offers only the intents the item allows', async () => {
    routes['GET /api/knowledge/reports/route'] = () => json(route({ intents: ['wrong'] }))
    mount({ type: 'decision_request', id: 'r1', name: 'Do we hedge?' })
    await screen.findByText(/Goes to/)
    expect(screen.getAllByRole('radio')).toHaveLength(1)
    expect(screen.queryByRole('radio', { name: /Nobody has decided this/ })).toBeNull()
  })

  it('asks for a subject when the item has none and waits for it before it shows who gets it', async () => {
    routes['GET /api/knowledge/reports/route'] = (s) =>
      s.query.get('intent') === 'undecided' && !s.query.get('area_id')
        ? json(route({ needs_area: true, recipients: [] }))
        : s.query.get('intent') === 'undecided'
          ? json(
              route({
                recipients: [{ user_id: 'u2', name: 'Head of Finance', role: 'Finance deciders' }],
              }),
            )
          : json(route())
    routes['GET /api/memory/domains'] = () =>
      json({ domains: [{ id: 'd-fin', slug: 'finance', name: 'Finance' }] })
    routes['POST /api/knowledge/reports'] = () =>
      json({ sent_to: ['Head of Finance'], stored_as: { type: 'decision_request', id: 'r1' } }, 201)
    mount(METRIC)
    await screen.findByText(/Goes to Olga Petrova/)
    expect(screen.queryByText('Subject')).toBeNull()
    await userEvent.click(screen.getByRole('radio', { name: /Nobody has decided this/ }))
    expect(await screen.findByText('Choose a subject to see who it goes to.')).toBeInTheDocument()
    expect(screen.getByLabelText(/What should be decided\?/)).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText(/What should be decided\?/), 'Is ARR gross or net?')
    expect(screen.getByRole('button', { name: 'Send' })).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(screen.getByRole('combobox', { name: 'Subject' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
    expect(await screen.findByText('Goes to Head of Finance, Finance deciders')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Send to Head of Finance' }))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Sent to Head of Finance'))
    expect(seen.find((s) => s.method === 'POST')!.body).toMatchObject({
      intent: 'undecided',
      area_id: 'd-fin',
    })
  })

  it('keeps the dialog open and says what went wrong when sending fails', async () => {
    routes['GET /api/knowledge/reports/route'] = () => json(route())
    routes['POST /api/knowledge/reports'] = () => json({ detail: { error: 'report_limit' } }, 429)
    const onClose = mount({ type: 'memory_item', id: 'i1', name: 'Payroll' })
    await screen.findByText(/Goes to/)
    await userEvent.type(screen.getByLabelText(/What’s wrong\?/), 'Closes on the 27th.')
    await userEvent.click(screen.getByRole('button', { name: /Send to/ }))
    await waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(onClose).not.toHaveBeenCalled()
  })
})

describe('Report or ask note', () => {
  it('needs a note for “This is wrong”, with no “optional” on its label', async () => {
    routes['GET /api/knowledge/reports/route'] = () => json(route())
    mount(METRIC)
    const send = await screen.findByRole('button', { name: 'Send to Olga Petrova' })
    expect(send).toHaveAttribute('aria-disabled', 'true')
    expect(screen.queryByText('optional')).toBeNull()
    await userEvent.type(screen.getByLabelText(/What’s wrong\?/), 'Off by one.')
    expect(screen.getByRole('button', { name: 'Send to Olga Petrova' })).not.toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('sends with an empty note for the other two choices', async () => {
    routes['GET /api/knowledge/reports/route'] = () => json(route())
    routes['POST /api/knowledge/reports'] = () =>
      json({ sent_to: ['Olga Petrova'], stored_as: { type: 'decision_request', id: 'r1' } }, 201)
    mount(METRIC)
    await userEvent.click(await screen.findByRole('radio', { name: /Nobody has decided this/ }))
    expect(screen.getByText(/optional/)).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Send to Olga Petrova' }))
    await waitFor(() => expect(seen.some((s) => s.method === 'POST')).toBe(true))
    expect(seen.find((s) => s.method === 'POST')!.body).toMatchObject({
      intent: 'undecided',
      note: '',
    })
  })
})

describe('menuWithReport', () => {
  const open = vi.fn()
  const target = { type: 'decision', id: 'd1', name: 'Travel' } as const

  it('adds Report or ask after the existing items when Knowledge is on', () => {
    const menu = menuWithReport([{ label: 'Retire', onSelect: vi.fn() }], true, open, target)
    expect(menu?.map((item) => item.label)).toEqual(['Retire', 'Report or ask'])
    menu![1]!.onSelect?.()
    expect(open).toHaveBeenCalledWith(target)
  })

  it('leaves the menu alone, even empty, when Knowledge is off', () => {
    expect(menuWithReport(undefined, false, open, target)).toBeUndefined()
    expect(
      menuWithReport([{ label: 'Retire', onSelect: vi.fn() }], false, open, target),
    ).toHaveLength(1)
  })
})

describe('report helpers', () => {
  it('words the memory choice for memory and the certify choice for ready answers', () => {
    expect(intentChoices('memory_item')[0]!.description).toMatch(/Agnes remembers/)
    expect(intentChoices('certified_query')[2]!.description).toMatch(/certified/)
    expect(intentChoices('metric')[2]!.description).toMatch(/approved/)
  })

  it('joins names the way a sentence does', () => {
    expect(joinNames(['A'])).toBe('A')
    expect(joinNames(['A', 'B'])).toBe('A and B')
    expect(joinNames(['A', 'B', 'C'])).toBe('A, B and 1 other')
    expect(joinNames(['A', 'B', 'C', 'D'])).toBe('A, B and 2 others')
  })

  it('turns a refusal code into a sentence', () => {
    expect(reportErrorText({ detail: { error: 'report_limit' } })).toMatch(/today/)
    expect(reportErrorText({ detail: { code: 'needs_area' } })).toMatch(/subject/)
    expect(reportErrorText(new Error('x'))).toMatch(/could not be sent/)
  })
})
