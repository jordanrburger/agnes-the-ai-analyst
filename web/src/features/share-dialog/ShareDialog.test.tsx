import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { ShareDialog } from './ShareDialog'
import { AccessSection } from '../artifact-detail/AccessSection'
import { artifactDetailApi } from '../artifact-detail/api'

vi.mock('../../patterns/toast', async (original) => ({
  ...(await original<typeof import('../../patterns/toast')>()),
  toast: vi.fn(),
}))

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const GROUPS = [
  { id: 'everyone', name: 'Everyone (workspace)', is_everyone: true },
  { id: 'g_fin', name: 'Finance', is_everyone: false },
]

let calls: { method: string; path: string; body: unknown }[]
let readyResponse: () => Response
let sharedWith: string[]
let declined: unknown[]
let seenResponse: () => Response
let shareResponse: () => Response
let groupsResponse: () => Response

beforeEach(() => {
  calls = []
  readyResponse = () => json({ id: 'a3', status: 'ready' })
  sharedWith = []
  declined = []
  seenResponse = () => json({ acknowledged: 1 })
  shareResponse = () => json({ resource_type: 'agent', resource_id: 'a3', group_ids: ['g_fin'] })
  groupsResponse = () => json(GROUPS)
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/sharing/groups') return groupsResponse()
    if (req.method === 'GET' && pathname === '/api/sharing/artifact/a3')
      return json({
        resource_type: 'artifact',
        resource_id: 'a3',
        group_ids: sharedWith,
        users: [{ user_id: 'u1', email: 'ann@example.test', name: 'Ann', level: 'read' }],
      })
    if (req.method === 'PUT' && pathname === '/api/sharing/artifact/a3') {
      calls.push({ method: 'PUT', path: pathname, body: await req.json() })
      return shareResponse()
    }
    if (req.method === 'GET' && pathname === '/api/sharing/agent/a3')
      return json({ resource_type: 'agent', resource_id: 'a3', group_ids: sharedWith, declined })
    if (req.method === 'PUT' && pathname === '/api/v1/agents/a3') {
      calls.push({ method: 'PUT', path: pathname, body: await req.json() })
      return readyResponse()
    }
    if (req.method === 'PUT' && pathname === '/api/sharing/agent/a3') {
      calls.push({ method: 'PUT', path: pathname, body: await req.json() })
      return shareResponse()
    }
    if (req.method === 'POST' && pathname === '/api/sharing/agent/a3/declines/seen') {
      calls.push({ method: 'POST', path: pathname, body: await req.json() })
      return seenResponse()
    }
    return json({ detail: 'not stubbed' }, 404)
  })
})

afterEach(() => vi.unstubAllGlobals())

function mount(draft: boolean) {
  const onClose = vi.fn()
  const onSaved = vi.fn()
  const onMarkedReady = vi.fn()
  const onDeclinesSeen = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ShareDialog
        api={createApiClient('', 'http://localhost')}
        request={{
          resourceType: 'agent',
          resourceId: 'a3',
          title: 'Scratch',
          approvalRequired: false,
          draft,
        }}
        onClose={onClose}
        onSaved={onSaved}
        onDeclinesSeen={onDeclinesSeen}
        onMarkedReady={onMarkedReady}
      />
    </QueryClientProvider>,
  )
  return { onClose, onSaved, onMarkedReady, onDeclinesSeen }
}

async function addFinance() {
  await userEvent.click(await screen.findByRole('combobox'))
  await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
}

function mountArtifact(canShare = true, showPeopleSummary = false) {
  const api = createApiClient('', 'http://localhost')
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AccessSection
        api={api}
        client={artifactDetailApi(api)}
        artifact={{
          id: 'a3',
          title: 'Report',
          visibility: 'instance',
          instance_audience: 'shared',
        }}
        groups={[]}
        ownerLabel="Owner"
        brand="Agnes"
        publicLinks
        canShare={canShare}
        canEditRules={canShare}
        showPeopleSummary={showPeopleSummary}
      />
    </QueryClientProvider>,
  )
}

describe('artifact sharing panels', () => {
  it('retains people, link and comment drafts after group save and guards closing them', async () => {
    shareResponse = () =>
      json({ resource_type: 'artifact', resource_id: 'a3', group_ids: ['g_fin'] })
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await userEvent.click(await dialog.findByRole('button', { name: 'Remove' }))
    await userEvent.click(
      dialog.getByRole('checkbox', { name: /Anyone who can open it may comment/ }),
    )
    await userEvent.click(dialog.getByRole('radio', { name: /^Everyone/ }))
    await userEvent.click(await dialog.findByRole('combobox', { name: 'Add a group' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
    await userEvent.click(dialog.getByRole('button', { name: /^Save( groups)?$/ }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(await screen.findByRole('button', { name: 'Save people' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save comment rules' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save link access' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /^Everyone/ })).toBeChecked()
    expect(
      screen.getByRole('checkbox', { name: /Anyone who can open it may comment/ }),
    ).toBeChecked()
    expect(screen.getByRole('button', { name: /^Save( groups)?$/ })).toBeDisabled()
    expect(calls[0]?.body).toEqual({ group_ids: ['g_fin'], confirm_broad_share: false, levels: {} })
    await userEvent.click(screen.getByRole('button', { name: /^(Cancel|Done)$/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Keep editing' }))
    expect(screen.getByRole('button', { name: 'Save people' })).toBeInTheDocument()
  })

  it.each(['empty', 'failed'])('keeps non-group controls when groups are %s', async (mode) => {
    groupsResponse = () => (mode === 'empty' ? json([]) : json({ detail: 'unavailable' }, 500))
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByRole('combobox', { name: 'Add a person' })).toBeInTheDocument()
    expect(
      dialog.getByRole('checkbox', { name: /Anyone who can open it may comment/ }),
    ).toBeInTheDocument()
    expect(dialog.getByRole('radiogroup', { name: 'Who can open the link' })).toBeInTheDocument()
  })

  it('retains the group draft after a failed save so it can be retried', async () => {
    shareResponse = () => json({ detail: 'unavailable' }, 500)
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await userEvent.click(await dialog.findByRole('combobox', { name: 'Add a group' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
    await userEvent.click(dialog.getByRole('button', { name: /^Save( groups)?$/ }))
    expect(await dialog.findByRole('alert')).toHaveTextContent("Sharing couldn't be saved")
    expect(dialog.getByRole('button', { name: /^Save( groups)?$/ })).toBeEnabled()
    shareResponse = () =>
      json({ resource_type: 'artifact', resource_id: 'a3', group_ids: ['g_fin'] })
    await userEvent.click(dialog.getByRole('button', { name: /^Save( groups)?$/ }))
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls[1]?.body).toEqual(calls[0]?.body)
  })

  it('shows the opted-in owner a direct-access count and opens people management', async () => {
    const owner = mountArtifact(true, true)
    expect(await screen.findByText('1 person has direct access.')).toBeInTheDocument()
    expect(screen.queryByText('Ann')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Manage people' }))
    expect(await screen.findByRole('combobox', { name: 'Add a person' })).toBeInTheDocument()
    owner.unmount()
    const disabled = mountArtifact(true, false)
    expect(screen.queryByText('People with access')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Manage people' })).not.toBeInTheDocument()
    disabled.unmount()
    mountArtifact(false, true)
    expect(screen.queryByText('People with access')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Manage people' })).not.toBeInTheDocument()
  })
})

describe('ShareDialog on a draft agent', () => {
  it('says saving marks it ready, and cancelling changes nothing', async () => {
    const { onClose } = mount(true)
    expect(await screen.findByText('Saving shares it and marks it ready.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onClose).toHaveBeenCalled()
    expect(calls).toEqual([])
  })

  it('does not say it for an agent that is already ready', async () => {
    mount(false)
    await screen.findByRole('combobox')
    expect(screen.queryByText('Saving shares it and marks it ready.')).toBeNull()
  })

  it('marks it ready, then saves the share, when a group is added', async () => {
    const { onSaved, onMarkedReady } = mount(true)
    await addFinance()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls.map((c) => c.path)).toEqual(['/api/v1/agents/a3', '/api/sharing/agent/a3'])
    expect(calls[0]?.body).toEqual({ status: 'ready' })
    expect(calls[1]?.body).toMatchObject({ group_ids: ['g_fin'] })
    expect(onMarkedReady).toHaveBeenCalledTimes(1)
  })

  it('puts the agent back to draft when the sharing save fails', async () => {
    shareResponse = () => json({ detail: 'nope' }, 500)
    const { onSaved } = mount(true)
    await addFinance()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(calls.map((c) => c.path)).toEqual([
      '/api/v1/agents/a3',
      '/api/sharing/agent/a3',
      '/api/v1/agents/a3',
    ])
    expect(calls[2]?.body).toEqual({ status: 'draft' })
    expect(onSaved).not.toHaveBeenCalled()
  })

  it('does not mark it ready when saving only removes a group', async () => {
    sharedWith = ['g_fin']
    const { onSaved, onMarkedReady } = mount(true)
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Finance' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls.map((c) => c.path)).toEqual(['/api/sharing/agent/a3'])
    expect(onMarkedReady).not.toHaveBeenCalled()
  })

  it('keeps the dialog open with the builder link when the agent has no role yet', async () => {
    readyResponse = () =>
      json(
        { detail: { code: 'agent_not_ready_to_publish', message: 'needs a name and a role' } },
        400,
      )
    const { onSaved, onMarkedReady } = mount(true)
    await addFinance()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(
      await screen.findByText('Give “Scratch” a role in the builder before you share it.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open builder' })).toBeInTheDocument()
    expect(calls.map((c) => c.path)).toEqual(['/api/v1/agents/a3'])
    expect(onSaved).not.toHaveBeenCalled()
    expect(onMarkedReady).not.toHaveBeenCalled()
  })

  it('shows any other mark-ready failure as the dialog error', async () => {
    readyResponse = () => json({ detail: 'Server hiccup' }, 500)
    mount(true)
    await addFinance()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not mark the agent ready')
    expect(calls.map((c) => c.path)).toEqual(['/api/v1/agents/a3'])
  })
})

describe('ShareDialog Got it on a declined group', () => {
  beforeEach(() => {
    declined = [{ group_id: 'g_fin', group_name: 'Finance', note: 'Not this quarter.' }]
  })

  const gotIt = async () =>
    userEvent.click(await screen.findByRole('button', { name: 'Got it, keep Finance declined' }))

  it('stages the clear until Save and can be undone', async () => {
    mount(false)
    await gotIt()
    expect(screen.getByText('Will be cleared')).toBeInTheDocument()
    expect(screen.getByText('Saving clears 1 decline.')).toBeInTheDocument()
    expect(calls).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: 'Undo Finance' }))
    expect(screen.getByRole('button', { name: 'Ask again Finance' })).toBeInTheDocument()
    expect(screen.getByText('No changes yet.')).toBeInTheDocument()
  })

  it('discards the clear on Cancel', async () => {
    const { onClose, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Discard' }))
    expect(onClose).toHaveBeenCalled()
    expect(calls).toEqual([])
    expect(onDeclinesSeen).not.toHaveBeenCalled()
  })

  it('clears it on Save without a sharing save when nothing else changed', async () => {
    const { onClose, onSaved, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(calls).toEqual([
      { method: 'POST', path: '/api/sharing/agent/a3/declines/seen', body: { group_id: 'g_fin' } },
    ])
    expect(onDeclinesSeen).toHaveBeenCalledTimes(1)
    expect(onSaved).not.toHaveBeenCalled()
  })

  it('clears it together with the sharing save', async () => {
    sharedWith = ['everyone']
    const { onSaved, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Remove Everyone' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      'PUT /api/sharing/agent/a3',
      'POST /api/sharing/agent/a3/declines/seen',
    ])
    expect(onDeclinesSeen).toHaveBeenCalledTimes(1)
  })

  it('reports a completed share when clearing the decline fails', async () => {
    sharedWith = ['everyone']
    seenResponse = () => json({ detail: 'nope' }, 500)
    const { onSaved } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Remove Everyone' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      'PUT /api/sharing/agent/a3',
      'POST /api/sharing/agent/a3/declines/seen',
    ])
  })

  it('keeps the decline when the sharing save fails', async () => {
    sharedWith = ['everyone']
    shareResponse = () => json({ detail: 'nope' }, 500)
    const { onSaved, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Remove Everyone' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(['PUT /api/sharing/agent/a3'])
    expect(onSaved).not.toHaveBeenCalled()
    expect(onDeclinesSeen).not.toHaveBeenCalled()
  })

  it('keeps the dialog open with an error when clearing fails', async () => {
    seenResponse = () => json({ detail: 'nope' }, 500)
    const { onClose, onSaved, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't clear the decline")
    expect(screen.getByText('Will be cleared')).toBeInTheDocument()
    expect(onClose).not.toHaveBeenCalled()
    expect(onSaved).not.toHaveBeenCalled()
    expect(onDeclinesSeen).not.toHaveBeenCalled()
  })
})
