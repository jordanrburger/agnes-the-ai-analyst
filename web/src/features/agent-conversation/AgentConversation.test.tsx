import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { AgentConversation } from './AgentConversation'
import { CONVERSATION_EVENT } from './model'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const AGENT = {
  id: 'a1',
  name: 'Close checker',
  slug: 'close-checker',
  status: 'ready',
  mine: true,
  editable: true,
  deletable: true,
  attention: 0,
  asking: 0,
  running: false,
  failed: true,
  stuck: false,
  is_default: false,
  counts: { schedules: 0, knowledge: 0, tools: 0 },
  ownership: { kind: 'mine', owner_name: null, owner_active: true, via_groups: [] },
  ingredients: [],
  sharing: null,
}

const RECEIVED = {
  ...AGENT,
  mine: false,
  editable: false,
  deletable: false,
  ownership: {
    kind: 'shared',
    owner_name: 'Finn Okafor',
    owner_active: true,
    via_groups: ['Sales Ops'],
  },
}

let shown: typeof AGENT | typeof RECEIVED = AGENT
let started = true

beforeEach(() => {
  shown = AGENT
  started = true
  document.body.innerHTML = '<div id="agent-conv-header"></div>'
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const { pathname } = new URL(
      input instanceof Request ? input.url : String(input),
      'http://localhost',
    )
    if (pathname === '/api/v1/agents/index')
      return json({ agents: [shown], attention_total: 0, chat_enabled: true, can_chat: true })
    if (pathname === '/api/v1/agent-schedules') return json({ data: [] })
    if (pathname === '/api/chat/agents/a1/conversations' && !started)
      return json({ live_session_id: null, items: [] })
    if (pathname === '/api/chat/agents/a1/conversations')
      return json({
        live_session_id: 's2',
        items: [
          {
            id: 's2',
            title: null,
            started_at: null,
            last_message_at: null,
            message_count: 3,
            archived: false,
            live: true,
          },
          {
            id: 's1',
            title: 'Q3 close review',
            started_at: '2026-10-01T09:00:00Z',
            last_message_at: null,
            message_count: 9,
            archived: true,
            live: false,
          },
        ],
      })
    return json({}, 404)
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function mount() {
  if (window.parent !== window) document.documentElement.dataset.embedded = 'pane'
  else delete document.documentElement.dataset.embedded
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <AgentConversation api={createApiClient('', 'http://localhost')} />
    </QueryClientProvider>,
  )
}

const open = (detail: unknown) =>
  act(() => {
    window.dispatchEvent(new CustomEvent(CONVERSATION_EVENT, { detail }))
    ;(window as { __agnesPaintedChat?: string }).__agnesPaintedChat = (
      detail as { sessionId?: string } | null
    )?.sessionId
    if (window.parent !== window)
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-context', agent: shown, schedules: [] },
          origin: window.location.origin,
          source: window.parent as unknown as MessageEventSource,
        }),
      )
  })

describe('AgentConversation', () => {
  it('renders nothing until a conversation opens, and clears when it closes', async () => {
    mount()
    expect(document.getElementById('agent-conv-header')).toBeEmptyDOMElement()
    open({
      agentId: 'a1',
      agentSlug: 'close-checker',
      sessionId: 's2',
      readOnly: false,
      liveSessionId: 's2',
    })
    expect(await screen.findByRole('heading', { name: 'Close checker' })).toBeInTheDocument()
    open(null)
    expect(document.getElementById('agent-conv-header')).toBeEmptyDOMElement()
  })

  it('lists the main conversation and earlier conversations in the switcher', async () => {
    mount()
    open({
      agentId: 'a1',
      agentSlug: 'close-checker',
      sessionId: 's2',
      readOnly: false,
      liveSessionId: 's2',
    })
    await userEvent.click(await screen.findByRole('button', { name: /Main conversation/ }))
    expect(await screen.findByRole('menuitem', { name: /Main conversation/ })).toBeInTheDocument()
    expect(await screen.findByRole('menuitem', { name: /Q3 close review/ })).toBeInTheDocument()
  })

  it('names the open topic and offers to mark it done', async () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    mount()
    open({
      agentId: 'a1',
      agentSlug: 'close-checker',
      sessionId: 't1',
      readOnly: false,
      liveSessionId: 's2',
      topic: { title: 'Vendor invoices', closed: false },
    })
    await userEvent.click(await screen.findByRole('button', { name: /Vendor invoices/ }))
    expect(await screen.findByRole('menuitem', { name: 'Mark topic done' })).toBeInTheDocument()
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        { type: 'agnes:agent-conversation-session', agentId: 'a1', sessionId: 't1', pinned: true },
        window.location.origin,
      ),
    )
  })

  it('asks the page to toggle the agent panel, and shows it pressed once told it is open', async () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    mount()
    open({
      agentId: 'a1',
      agentSlug: 'close-checker',
      sessionId: 's2',
      readOnly: false,
      liveSessionId: 's2',
    })
    const button = await screen.findByRole('button', { name: 'Show agent panel' })
    await userEvent.click(button)
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:agent-panel', open: 'toggle' },
      window.location.origin,
    )
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-panel-state', open: true },
          origin: window.location.origin,
          source: window.parent as unknown as MessageEventSource,
        }),
      )
    })
    expect(await screen.findByRole('button', { name: 'Hide agent panel' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('names the agent with a second-level heading, under the Agents page title', async () => {
    mount()
    open({
      agentId: 'a1',
      agentSlug: 'close-checker',
      sessionId: 's2',
      readOnly: false,
      liveSessionId: 's2',
    })
    expect(
      await screen.findByRole('heading', { level: 2, name: 'Close checker' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull()
  })

  it('shows a draft as a draft: flat avatar and Draft in the status line', async () => {
    shown = { ...AGENT, status: 'draft', failed: false }
    mount()
    open({
      agentId: 'a1',
      agentSlug: 'close-checker',
      sessionId: 's2',
      readOnly: false,
      liveSessionId: 's2',
    })
    expect(await screen.findByText('Draft')).toHaveClass('agent-conv-header__line')
    expect(document.querySelector('.agent-conv-header .aura--outline')).not.toBeNull()
  })

  it('moves focus to the panel toggle when the page hands it back', async () => {
    vi.spyOn(window, 'parent', 'get').mockReturnValue({
      postMessage: vi.fn(),
    } as unknown as Window)
    mount()
    open({
      agentId: 'a1',
      agentSlug: 'close-checker',
      sessionId: 's2',
      readOnly: false,
      liveSessionId: 's2',
    })
    const toggle = await screen.findByRole('button', { name: 'Show agent panel' })
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-panel-focus' },
          origin: window.location.origin,
          source: window.parent as unknown as MessageEventSource,
        }),
      )
    })
    expect(document.activeElement).toBe(toggle)
  })

  it('tells the page which conversation is open', async () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    mount()
    open({
      agentId: 'a1',
      agentSlug: 'close-checker',
      sessionId: 's2',
      readOnly: false,
      liveSessionId: 's2',
    })
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        { type: 'agnes:agent-conversation-session', agentId: 'a1', sessionId: 's2', pinned: false },
        window.location.origin,
      ),
    )
  })

  const DETAIL = {
    agentId: 'a1',
    agentSlug: 'close-checker',
    sessionId: 's2',
    readOnly: false,
    liveSessionId: 's2',
  }
  const menuItems = async () => {
    await userEvent.click(await screen.findByRole('button', { name: 'More actions' }))
    await screen.findAllByRole('menuitem')
    return screen.getAllByRole('menuitem').map((item) => item.textContent)
  }

  it('gives the owner Share… beside one More actions menu, in the agreed order', async () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    mount()
    open(DETAIL)
    await userEvent.click(await screen.findByRole('button', { name: 'Share…' }))
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:agent-share', agentId: 'a1' },
      window.location.origin,
    )
    expect(await menuItems()).toEqual(['Edit agent', 'Save as template…', 'Duplicate', 'Delete…'])
    expect(screen.queryByRole('button', { name: 'More' })).toBeNull()
  })

  it('shows the header of a conversation not started yet, with no History', async () => {
    started = false
    mount()
    open({ ...DETAIL, sessionId: null, liveSessionId: null })
    expect(await screen.findByRole('heading', { name: 'Close checker' })).toBeInTheDocument()
    expect(await menuItems()).toEqual(['Edit agent', 'Save as template…', 'Duplicate', 'Delete…'])
    expect(screen.queryByRole('button', { name: 'History' })).toBeNull()
  })

  it.each([
    ['Save as template…', 'agnes:agent-save-template'],
    ['Duplicate', 'agnes:agent-duplicate'],
    ['Delete…', 'agnes:agent-delete'],
  ])('asks the page to handle %s', async (label, type) => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    mount()
    open(DETAIL)
    await menuItems()
    await userEvent.click(screen.getByRole('menuitem', { name: label }))
    expect(post).toHaveBeenCalledWith({ type, agentId: 'a1' }, window.location.origin)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('gives a recipient Duplicate only, and no Share, Edit or fresh start', async () => {
    shown = RECEIVED
    mount()
    open(DETAIL)
    expect(await menuItems()).toEqual(['Duplicate'])
    expect(screen.queryByRole('button', { name: 'Share…' })).toBeNull()
  })

  it('opens the save-as-template dialog itself when it is not inside the Agents page', async () => {
    mount()
    open(DETAIL)
    await menuItems()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Save as template…' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
  })

  it('asks before deleting when it is not inside the Agents page', async () => {
    mount()
    open(DETAIL)
    await menuItems()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Delete…' }))
    expect(
      await screen.findByRole('dialog', { name: 'Delete “Close checker”?' }),
    ).toBeInTheDocument()
  })
})
