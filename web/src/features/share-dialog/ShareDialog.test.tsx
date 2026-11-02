import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { ShareDialog } from './ShareDialog'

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

beforeEach(() => {
  calls = []
  readyResponse = () => json({ id: 'a3', status: 'ready' })
  sharedWith = []
  declined = []
  seenResponse = () => json({ acknowledged: 1 })
  shareResponse = () => json({ resource_type: 'agent', resource_id: 'a3', group_ids: ['g_fin'] })
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/sharing/groups') return json(GROUPS)
    if (req.method === 'GET' && pathname === '/api/sharing/agent/a3')
      return json({ resource_type: 'agent', resource_id: 'a3', group_ids: sharedWith, declined })
    if (req.method === 'GET' && pathname === '/api/sharing/artifact/x1')
      return json({
        resource_type: 'artifact',
        resource_id: 'x1',
        visibility: 'private',
        group_ids: [],
        users: [{ user_id: 'u1', email: 'ana@x.io', name: 'Ana', level: 'contribute' }],
      })
    if (req.method === 'PUT' && pathname === '/api/sharing/artifact/x1') {
      const body = await req.json()
      calls.push({ method: 'PUT', path: pathname, body })
      return json({ resource_type: 'artifact', resource_id: 'x1', visibility: 'private' })
    }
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

describe('ShareDialog on an artifact that edits its own people', () => {
  function mountArtifact() {
    const onSaved = vi.fn()
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ShareDialog
          api={createApiClient('', 'http://localhost')}
          request={{ resourceType: 'artifact', resourceId: 'x1', title: 'Q3', editPeople: true }}
          onClose={vi.fn()}
          onSaved={onSaved}
          onDeclinesSeen={vi.fn()}
          extra={(people) => (
            <div>
              {people.people.map((p) => (
                <span key={p.id}>{`${p.name} as ${p.level}`}</span>
              ))}
              <button
                type="button"
                onClick={() =>
                  people.add({ id: 'u2', email: 'bo@x.io', name: 'Bo', level: 'read' })
                }
              >
                Add Bo
              </button>
              <button type="button" onClick={() => people.setLevel('u2', 'contribute')}>
                Make Bo a commenter
              </button>
            </div>
          )}
        />
      </QueryClientProvider>,
    )
    return { onSaved }
  }

  it('lists each person once, editable, and not as a locked row', async () => {
    mountArtifact()
    expect(await screen.findByText('Ana as contribute')).toBeInTheDocument()
    expect(screen.queryByText(/Shared with them directly/)).toBeNull()
  })

  it('counts added people and role changes as changes and saves them in one request', async () => {
    const { onSaved } = mountArtifact()
    await screen.findByText('Ana as contribute')
    expect(screen.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(screen.getByRole('button', { name: 'Add Bo' }))
    await userEvent.click(screen.getByRole('button', { name: 'Make Bo a commenter' }))
    expect(screen.getByText('Saving adds 1 person.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls).toEqual([
      {
        method: 'PUT',
        path: '/api/sharing/artifact/x1',
        body: {
          confirm_broad_share: false,
          users: [
            { email: 'ana@x.io', level: 'contribute' },
            { email: 'bo@x.io', level: 'contribute' },
          ],
        },
      },
    ])
  })
})
