import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AGENT_GONE_TEXT, AgentSharedPanel, sharedWithYou } from './AgentSharedPanel'
import { NOW, Providers, currentApi, json, notification, stubApi } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const ITEM = notification({
  kind: 'agent_shared_with_you',
  title: 'Deal hygiene check',
  body: 'Shared with you via Sales Ops · Tomas Berg',
  url: '/agents?open=ag1',
  target_type: 'agent',
  target_id: 'ag1',
})

function agentRow(ownerActive: boolean) {
  return {
    id: 'ag1',
    name: 'Deal hygiene check',
    status: 'ready',
    counts: {},
    ownership: {
      kind: 'shared',
      owner_active: ownerActive,
      owner_name: 'Dana Novak',
      via_everyone: false,
      via_groups: ['Sales Ops'],
    },
  }
}

function index(agents: unknown[], isAdmin = false) {
  return () => json({ agents, is_admin: isAdmin, attention_total: 0 })
}

function renderPanel(onOpenPage = vi.fn()) {
  render(
    <Providers>
      <AgentSharedPanel
        api={currentApi()}
        item={ITEM}
        agentId="ag1"
        agentProfiles
        now={NOW}
        onOpenPage={onOpenPage}
        onMarkRead={vi.fn()}
      />
    </Providers>,
  )
  return onOpenPage
}

const HEADING = 'Tomas Berg shared Deal hygiene check with you'

describe('sharedWithYou', () => {
  it('reads the group and the person who shared it', () => {
    expect(sharedWithYou('Shared with you via Sales Ops · Tomas Berg')).toEqual({
      group: 'Sales Ops',
      actor: 'Tomas Berg',
    })
  })

  it('reads an admin who added the group', () => {
    expect(sharedWithYou('Shared with you via Finance · added by Admin')).toEqual({
      group: 'Finance',
      actor: 'Admin',
    })
  })
})

describe('AgentSharedPanel', () => {
  it('says who shared it and opens the agent to start a conversation', async () => {
    stubApi({ 'GET /api/v1/agents/index': index([agentRow(true)]) })
    const onOpenPage = renderPanel()
    expect(screen.getByRole('heading', { name: HEADING })).toBeInTheDocument()
    expect(screen.getByText(/You can use it as a member of Sales Ops/)).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('link', { name: 'Start a conversation' }))
    expect(onOpenPage).toHaveBeenCalledWith(ITEM, '/agents?open=ag1')
  })

  it('holds the button back until it knows the agent can run', () => {
    stubApi({ 'GET /api/v1/agents/index': () => new Promise<Response>(() => {}) })
    renderPanel()
    expect(screen.getByRole('heading', { name: HEADING })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start a conversation' })).not.toBeInTheDocument()
  })

  it('says the owner left and offers no conversation', async () => {
    stubApi({ 'GET /api/v1/agents/index': index([agentRow(false)]) })
    renderPanel()
    expect(
      await screen.findByText(
        "Dana Novak no longer has access, so it can't run or chat. Ask an admin to hand it over.",
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: HEADING })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start a conversation' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('sends an admin to hand an orphaned agent over', async () => {
    stubApi({ 'GET /api/v1/agents/index': index([agentRow(false)], true) })
    renderPanel()
    expect(await screen.findByRole('link', { name: 'Manage in Admin' })).toHaveAttribute(
      'href',
      '/admin/agents',
    )
    expect(screen.queryByRole('link', { name: 'Start a conversation' })).not.toBeInTheDocument()
  })

  it('says the agent is gone when the reader can no longer see it', async () => {
    stubApi({ 'GET /api/v1/agents/index': index([]) })
    renderPanel()
    expect(await screen.findByText(AGENT_GONE_TEXT)).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it.each([403, 404])('says the agent is gone on %i', async (status) => {
    stubApi({ 'GET /api/v1/agents/index': () => json({ detail: 'gone' }, status) })
    renderPanel()
    expect(await screen.findByText(AGENT_GONE_TEXT)).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })
})
