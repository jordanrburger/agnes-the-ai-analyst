import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { ChannelsSection } from './ChannelsSection'
import { GitAccessSection } from './GitAccessSection'
import { IdentitySection } from './IdentitySection'
import { newAgent } from '../agent-settings/model'
import { SectionLinkContext } from '../agent-settings/sectionLink'
import { InstructionHistorySection } from './InstructionHistorySection'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

beforeEach(() => {
  handlers.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    return handler ? handler(req) : json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(node: (api: ReturnType<typeof createApiClient>) => ReactNode) {
  const api = createApiClient('csrf-test', 'http://localhost')
  const router = createRouter({
    routeTree: createRootRoute({ component: () => node(api) }),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

const open = async (title: string) =>
  userEvent.click(await screen.findByRole('button', { name: new RegExp(title) }))

describe('IdentitySection', () => {
  it('keeps each field’s help as its accessible description', () => {
    render(
      <IdentitySection number={1} agent={newAgent()} readOnly={false} onEdit={() => undefined} />,
    )
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveAccessibleDescription(
      'Last, once you know what it is.',
    )
    expect(screen.getByRole('textbox', { name: 'Role' })).toHaveAccessibleDescription(
      'One line, for people choosing the agent; the agent never sees it.',
    )
    expect(screen.getByRole('textbox', { name: 'Instructions' })).toHaveAccessibleDescription(
      'What it should do, and what it should avoid.',
    )
    expect(screen.getByRole('textbox', { name: 'Greeting' })).toHaveAccessibleDescription(
      'Its first line; the agent knows it opened with it.',
    )
    expect(screen.getByRole('radiogroup', { name: 'Tone' })).toHaveAccessibleDescription(
      'How the agent speaks.',
    )
  })

  it('keeps a greeting that runs over more than one line', () => {
    const greeting = 'Hi, I am the pipeline watcher.\nAsk me about failed loads.'
    render(
      <IdentitySection
        number={1}
        agent={{ ...newAgent(), greeting }}
        readOnly={false}
        onEdit={() => undefined}
      />,
    )
    expect(screen.getByRole('textbox', { name: 'Greeting' })).toHaveValue(greeting)
  })
})

describe('section links', () => {
  it('a link to another section on the same page opens it and closes Identity', () => {
    const identity = (linked: string | null) => (
      <SectionLinkContext.Provider value={linked}>
        <IdentitySection number={1} agent={newAgent()} readOnly={false} onEdit={() => undefined} />
      </SectionLinkContext.Provider>
    )
    const { rerender } = render(identity(null))
    expect(screen.getByRole('textbox', { name: 'Name' })).toBeVisible()
    rerender(identity('schedules'))
    expect(screen.queryByRole('textbox', { name: 'Name' })).toBeNull()
  })
})

describe('ChannelsSection', () => {
  const allowance = {
    agent_id: 'a1',
    allowed: true,
    channel_count: 3,
    channels: [{ id: 'c1', name: '#finance-ops' }],
  }

  it('lists the channels, asks before turning off, and saves', async () => {
    const puts: unknown[] = []
    handlers.set('GET /api/v1/agents/a1/allow-in-channels', () => json(allowance))
    handlers.set('PUT /api/v1/agents/a1/allow-in-channels', async (req) => {
      puts.push(await req.json())
      return json({ ...allowance, allowed: false, channel_count: 0, channels: [] })
    })
    mount((api) => <ChannelsSection api={api} agentId="a1" number={4} />)
    expect(await screen.findByText('On · 3 channels')).toBeInTheDocument()
    await open('Team channels')
    expect(screen.getByRole('link', { name: '#finance-ops' })).toHaveAttribute(
      'href',
      '/chat?channel=c1',
    )
    expect(screen.getByText('And 2 more channels you are not a member of.')).toBeInTheDocument()
    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Allow this agent in team channels' }),
    )
    expect(await screen.findByText(/stops the agent in 3 channels at once/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Turn off' }))
    expect(await screen.findByText('Off')).toBeInTheDocument()
    expect(puts).toEqual([{ allowed: false }])
  })

  it('hides itself where the instance cannot hold channels', async () => {
    handlers.set('GET /api/v1/agents/a1/allow-in-channels', () => json({ detail: 'pg' }, 501))
    mount((api) => <ChannelsSection api={api} agentId="a1" number={4} />)
    await waitFor(() => expect(screen.queryByText('Team channels')).not.toBeInTheDocument())
  })
})

describe('InstructionHistorySection', () => {
  const revision = (id: string, fields: Record<string, unknown>) => ({
    id,
    source: 'manual',
    created_at: '2026-10-28T10:00:00Z',
    created_by: 'u1',
    created_by_name: 'Dana',
    current: false,
    chars: 12,
    preview: 'Old wording',
    previous_revision_id: null,
    proposal_id: null,
    restored_from_id: null,
    ...fields,
  })
  const list = {
    source: 'server',
    agent_id: 'a1',
    instructions_follow: 'inline',
    has_more: true,
    next_cursor: null,
    data: [
      revision('v2', { current: true, preview: 'New wording' }),
      revision('v1', { source: 'import', created_by: null, chars: 1 }),
    ],
  }

  it('shows versions, refuses to restore over unsaved edits, then restores', async () => {
    const restored = vi.fn()
    handlers.set('GET /api/v1/agents/a1/instruction-revisions', () => json(list))
    handlers.set('POST /api/v1/agents/a1/instruction-revisions/v1/restore', () =>
      json({ ...revision('v1', {}), text: 'Old wording' }),
    )
    const props = {
      agentId: 'a1',
      slug: 'ops',
      instructions: 'New wording',
      number: 5,
      onRestored: restored,
    }
    mount((api) => <InstructionHistorySection api={api} {...props} dirty />)
    expect(await screen.findByText('2+ versions')).toBeInTheDocument()
    await open('Instruction history')
    expect(screen.getByText('by Agnes · 1 character')).toBeInTheDocument()
    expect(screen.getByText(/agnes agent revisions list ops/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Restore' }))
    expect(
      screen.getByText('Save or discard your changes first, then restore.'),
    ).toBeInTheDocument()
    expect(restored).not.toHaveBeenCalled()
  })

  it('restores after confirming', async () => {
    const restored = vi.fn()
    handlers.set('GET /api/v1/agents/a1/instruction-revisions', () => json(list))
    handlers.set('POST /api/v1/agents/a1/instruction-revisions/v1/restore', () =>
      json({ ...revision('v1', {}), text: 'Old wording' }),
    )
    mount((api) => (
      <InstructionHistorySection
        api={api}
        agentId="a1"
        slug="ops"
        instructions="New wording"
        dirty={false}
        number={5}
        onRestored={restored}
      />
    ))
    await open('Instruction history')
    await userEvent.click(await screen.findByRole('button', { name: 'Restore' }))
    await userEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Restore' }),
    )
    await waitFor(() => expect(restored).toHaveBeenCalledWith('Old wording'))
  })
})

describe('GitAccessSection', () => {
  it('replaces a GitHub App credential’s key without turning it into a token', async () => {
    const putCredential = vi.fn().mockResolvedValue(undefined)
    const autonomy = {
      target: { id: 'a1', slug: 'coder' },
      facts: { data: { ownerUserId: 'u1' } },
      credentials: {
        data: [
          {
            kind: 'git',
            ref: 'github.com',
            label: 'github.com',
            config: {
              allowed_repos: ['acme/app'],
              github_app: { app_id: '123456', installation_id: 789 },
            },
            created_at: null,
            created_by: 'u1',
            updated_at: null,
            updated_by: 'u1',
          },
        ],
        error: null,
      },
      client: { putCredential, removeCredential: vi.fn() },
    }
    mount(() => (
      <GitAccessSection
        chrome={{ number: 1, id: 'git', open: true, onOpenChange: () => undefined }}
        autonomy={autonomy as never}
      />
    ))

    expect(await screen.findByText('App 123456 · installation 789')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Replace' }))
    await userEvent.upload(
      screen.getByLabelText('New private key file (.pem) — replaces the stored one'),
      new File(['PEM'], 'agent.pem', { type: 'application/x-pem-file' }),
    )
    await screen.findByText('agent.pem')
    await userEvent.click(screen.getByRole('button', { name: 'Replace key' }))

    await waitFor(() =>
      expect(putCredential).toHaveBeenCalledWith('a1', 'git', 'github.com', 'PEM', ['acme/app'], {
        app_id: '123456',
        installation_id: 789,
      }),
    )
  })
})
