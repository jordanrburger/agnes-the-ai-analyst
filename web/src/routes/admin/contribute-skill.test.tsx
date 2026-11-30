import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { skillFromFragment } from '../../features/contribute-skill/api'
import { ContributeSkillTestProviders } from '../../features/contribute-skill/testProviders'
import { createAppRouter } from '../../router'

const PAGE = '/admin/contribute-skill'
const GROUPS = '/api/admin/groups'
const SKILLS = '/api/admin/contributed-skills'
const SKILL_MD = '---\nname: weekly-report\ndescription: Builds the report\n---\n\n# Weekly report'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown; csrf: string | null }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function group(name: string) {
  return { id: name.toLowerCase(), name, description: null, is_system: true, member_count: 0 }
}

const published = {
  skill_name: 'weekly-report',
  plugin_name: 'weekly-report',
  description: 'Builds the report',
  marketplace_slug: 'agnes-contributed',
  granted_group: 'Everyone',
  detail_url: '/marketplace/contributed/weekly-report',
  skill_url: '/marketplace/contributed/weekly-report/skills/weekly-report',
  plugin_count: 1,
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  window.history.replaceState(null, '', '/')
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    calls.push({
      method: req.method,
      path: url.pathname,
      body: text ? JSON.parse(text) : null,
      csrf: req.headers.get('X-CSRF-Token'),
    })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set(`GET ${GROUPS}`, () => json([group('Admin'), group('Everyone')]))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <ContributeSkillTestProviders>
        <RouterProvider router={router} />
      </ContributeSkillTestProviders>
    </QueryClientProvider>,
  )
}

async function form() {
  return within(await screen.findByRole('form', { name: 'Skill source' }))
}

describe('ContributeSkillPage', () => {
  it('renders the form with Admin preselected and the pitch', async () => {
    mount()
    expect(await screen.findByRole('heading', { name: 'Contribute a skill' })).toBeInTheDocument()
    const source = await form()
    expect(source.getByRole('textbox', { name: /SKILL\.md/ })).toHaveValue('')
    expect(source.getByRole('button', { name: 'Publish to Acme' })).toBeInTheDocument()
    expect(screen.getByText(/What is this\?/)).toBeInTheDocument()
    expect(screen.queryByText(/Clipboard blocked/)).toBeNull()
  })

  it('publishes the pasted skill with the CSRF token and offers removal', async () => {
    const user = userEvent.setup()
    mount({
      [`POST ${SKILLS}`]: () => json(published, 201),
      [`DELETE ${SKILLS}/weekly-report`]: () => json({ deleted: true }),
    })
    const source = await form()
    await user.type(source.getByRole('textbox', { name: /SKILL\.md/ }), 'body')
    await user.click(source.getByRole('button', { name: 'Publish to Acme' }))
    expect(await screen.findByRole('link', { name: 'Open in Acme →' })).toHaveAttribute(
      'href',
      published.detail_url,
    )
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.body).toEqual({ skill_md: 'body', grant_group: 'Admin' })
    expect(post?.csrf).toBe('csrf-test')

    await user.click(screen.getByRole('button', { name: 'Remove this skill' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove “weekly-report”?' })
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === `${SKILLS}/weekly-report`)).toBe(
        true,
      ),
    )
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Open in Acme →' })).toBeNull())
    expect((await form()).getByRole('textbox', { name: /SKILL\.md/ })).toHaveValue('')
  })

  it('keeps a draft edited after publishing when the skill is removed', async () => {
    const user = userEvent.setup()
    mount({
      [`POST ${SKILLS}`]: () => json(published, 201),
      [`DELETE ${SKILLS}/weekly-report`]: () => json({ deleted: true }),
    })
    const source = await form()
    const textbox = source.getByRole('textbox', { name: /SKILL\.md/ })
    await user.type(textbox, 'body')
    await user.click(source.getByRole('button', { name: 'Publish to Acme' }))
    expect(await screen.findByRole('link', { name: 'Open in Acme →' })).toBeInTheDocument()
    expect(textbox).toHaveValue('body')
    await user.type(textbox, ' next')

    await user.click(screen.getByRole('button', { name: 'Remove this skill' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove “weekly-report”?' })
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Open in Acme →' })).toBeNull())
    expect((await form()).getByRole('textbox', { name: /SKILL\.md/ })).toHaveValue('body next')
  })

  it('shows the server error when publishing fails', async () => {
    const user = userEvent.setup()
    mount({ [`POST ${SKILLS}`]: () => json({ detail: 'SKILL.md has no name' }, 400) })
    const source = await form()
    await user.type(source.getByRole('textbox', { name: /SKILL\.md/ }), 'body')
    await user.click(source.getByRole('button', { name: 'Publish to Acme' }))
    expect(await screen.findByText(/SKILL\.md has no name/)).toBeInTheDocument()
  })

  it('prefills from the clipboard on ?prefill=1 and warns when it is blocked', async () => {
    window.history.replaceState(null, '', `${PAGE}?prefill=1`)
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { readText: () => Promise.reject(new Error('denied')) },
    })
    mount()
    expect(await screen.findByText(/Clipboard blocked/)).toBeInTheDocument()
  })

  it('prefills from the clipboard when it is readable', async () => {
    window.history.replaceState(null, '', `${PAGE}?prefill=1`)
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { readText: () => Promise.resolve(SKILL_MD) },
    })
    mount()
    const source = await form()
    await waitFor(() =>
      expect(source.getByRole('textbox', { name: /SKILL\.md/ })).toHaveValue(SKILL_MD),
    )
  })

  it('pastes the clipboard into SKILL.md on demand', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { readText: () => Promise.resolve(SKILL_MD) },
    })
    mount()
    const source = await form()
    await user.click(source.getByRole('button', { name: 'Paste from clipboard' }))
    await waitFor(() =>
      expect(source.getByRole('textbox', { name: /SKILL\.md/ })).toHaveValue(SKILL_MD),
    )
  })

  it('keeps the draft and says so when the clipboard is blocked on demand', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { readText: () => Promise.reject(new Error('denied')) },
    })
    mount()
    const source = await form()
    const textbox = source.getByRole('textbox', { name: /SKILL\.md/ })
    await user.type(textbox, 'draft')
    await user.click(source.getByRole('button', { name: 'Paste from clipboard' }))
    expect(await screen.findByText(/Clipboard blocked/)).toBeInTheDocument()
    expect(textbox).toHaveValue('draft')
  })

  it('keeps the draft when the clipboard is empty', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { readText: () => Promise.resolve('  ') },
    })
    mount()
    const source = await form()
    const textbox = source.getByRole('textbox', { name: /SKILL\.md/ })
    await user.type(textbox, 'draft')
    await user.click(source.getByRole('button', { name: 'Paste from clipboard' }))
    await waitFor(() =>
      expect(source.getByRole('button', { name: 'Paste from clipboard' })).toBeEnabled(),
    )
    expect(textbox).toHaveValue('draft')
  })

  it('shows the failed state when groups cannot be loaded', async () => {
    mount({ [`GET ${GROUPS}`]: () => json({ detail: 'nope' }, 500) })
    expect(await screen.findByText(/Couldn't load the groups\./)).toBeInTheDocument()
  })
})

describe('skillFromFragment', () => {
  it('decodes a UTF-8 skill from the fragment and strips it from the URL', () => {
    const text = 'name: café ✓'
    const b64 = btoa(String.fromCharCode(...new TextEncoder().encode(text)))
    window.history.replaceState(null, '', `${PAGE}?x=1#skill=${encodeURIComponent(b64)}`)
    expect(skillFromFragment(window.location, window.history)).toBe(text)
    expect(window.location.hash).toBe('')
    expect(window.location.search).toBe('?x=1')
  })

  it('ignores a malformed fragment', () => {
    window.history.replaceState(null, '', `${PAGE}#skill=%%%`)
    expect(skillFromFragment(window.location, window.history)).toBe('')
  })
})
