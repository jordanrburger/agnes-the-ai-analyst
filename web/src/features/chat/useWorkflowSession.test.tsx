import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { ChatApi, SessionRow } from './api'
import { cannotContinue, useWorkflowSession, type DesignerClient } from './useWorkflowSession'

const row = (id: string, messages = 1) => ({ id, message_count: messages }) as SessionRow

function fakeClient(initial: SessionRow[]) {
  let rows = [...initial]
  let made = 0
  const client: DesignerClient = {
    workflowSessions: vi.fn(async () => rows),
    createWorkflowDesigner: vi.fn(async () => {
      made += 1
      const created = `new-${made}`
      const said = rows.filter((existing) => (existing.message_count ?? 0) > 0)
      rows = [row(created, 0), ...said.slice(0, 1)]
      return { id: created } as Awaited<ReturnType<ChatApi['createWorkflowDesigner']>>
    }),
  }
  return client
}

function open(client: DesignerClient) {
  return renderHook(() => useWorkflowSession(client, 'wf-1'))
}

const ready = (hook: ReturnType<typeof open>) =>
  waitFor(() => expect(hook.result.current.state.status).toBe('ready'))

describe('useWorkflowSession', () => {
  it('continues the newest conversation', async () => {
    const client = fakeClient([row('current'), row('older')])
    const hook = open(client)
    await ready(hook)
    expect(hook.result.current.state).toMatchObject({ chatId: 'current' })
    expect(client.createWorkflowDesigner).not.toHaveBeenCalled()
  })

  it('carries the conversation’s title so the header never falls back to Untitled chat', async () => {
    const titled = { ...row('current'), title: 'Draft step budget adjustment' } as SessionRow
    const hook = open(fakeClient([titled, row('older')]))
    await ready(hook)
    expect(hook.result.current.state).toMatchObject({ title: 'Draft step budget adjustment' })
  })

  it('starts a conversation when the workflow has none', async () => {
    const client = fakeClient([])
    const hook = open(client)
    await ready(hook)
    expect(hook.result.current.state).toMatchObject({ chatId: 'new-1' })
  })

  it('replaces a conversation that can no longer continue once, never its replacement', async () => {
    const client = fakeClient([row('stuck'), row('older')])
    const hook = open(client)
    await ready(hook)
    act(() => hook.result.current.replace())
    await waitFor(() => expect(hook.result.current.state).toMatchObject({ chatId: 'new-1' }))
    act(() => hook.result.current.replace())
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(hook.result.current.state).toMatchObject({ status: 'ready', chatId: 'new-1' })
    expect(client.createWorkflowDesigner).toHaveBeenCalledTimes(1)
  })

  it('says when the chat limit stops the designer from opening, and opens on Try again', async () => {
    const client = fakeClient([])
    vi.mocked(client.createWorkflowDesigner).mockRejectedValueOnce(
      new ApiError('busy', 429, [], { detail: { kind: 'concurrency_cap', open: 3, cap: 3 } }),
    )
    const hook = open(client)
    await waitFor(() => expect(hook.result.current.state.status).toBe('refused'))
    expect(hook.result.current.state).toMatchObject({
      message:
        "You've reached the limit of 3 chats running at once. Wait for one to finish, then try again.",
      retry: 'limit',
    })
    act(() => hook.result.current.retry())
    await ready(hook)
    expect(hook.result.current.state).toMatchObject({ chatId: 'new-1' })
  })

  it('offers no Try again when the person may not use the designer', async () => {
    const client = fakeClient([])
    vi.mocked(client.createWorkflowDesigner).mockRejectedValueOnce(new ApiError('no', 403))
    const hook = open(client)
    await waitFor(() => expect(hook.result.current.state).toMatchObject({ retry: null }))
  })

  it.each([
    [{ readOnly: true, companionClosed: null }, true],
    [{ readOnly: false, companionClosed: 'workflow_trashed' }, true],
    [{ readOnly: false, companionClosed: null }, false],
  ])('treats %o as a conversation that cannot continue: %s', (state, expected) => {
    expect(cannotContinue(state)).toBe(expected)
  })
})
