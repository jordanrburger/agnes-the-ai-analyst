import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ChatApi, SessionRow } from './api'
import type { DesignerConversation } from './workflowPropose'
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

function open(client: DesignerClient, conversation: DesignerConversation = 'current') {
  return renderHook(() => useWorkflowSession(client, 'wf-1', conversation))
}

const ready = (hook: ReturnType<typeof open>) =>
  waitFor(() => expect(hook.result.current.state.status).toBe('ready'))

describe('useWorkflowSession', () => {
  it('continues the newest conversation and knows the earlier one', async () => {
    const client = fakeClient([row('current'), row('older')])
    const hook = open(client)
    await ready(hook)
    expect(hook.result.current.state).toMatchObject({
      chatId: 'current',
      earlier: 'older',
      viewing: 'current',
    })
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
    expect(hook.result.current.state).toMatchObject({ chatId: 'new-1', earlier: null })
  })

  it('starts a new conversation on request, keeping the one it replaces as the earlier one', async () => {
    const client = fakeClient([row('current'), row('older')])
    const hook = open(client, 'new')
    await ready(hook)
    expect(hook.result.current.state).toMatchObject({
      chatId: 'new-1',
      earlier: 'current',
      viewing: 'current',
    })
  })

  it('opens the earlier conversation to read', async () => {
    const hook = open(fakeClient([row('current'), row('older')]), 'earlier')
    await ready(hook)
    expect(hook.result.current.state).toMatchObject({ chatId: 'older', viewing: 'earlier' })
  })

  it('opens the current conversation when there is no earlier one to read', async () => {
    const hook = open(fakeClient([row('current')]), 'earlier')
    await ready(hook)
    expect(hook.result.current.state).toMatchObject({
      chatId: 'current',
      earlier: null,
      viewing: 'current',
    })
  })

  it('replaces a conversation that can no longer continue once, never its replacement', async () => {
    const client = fakeClient([row('stuck'), row('older')])
    const hook = open(client)
    await ready(hook)
    act(() => hook.result.current.startOver())
    await waitFor(() =>
      expect(hook.result.current.state).toMatchObject({ chatId: 'new-1', earlier: 'stuck' }),
    )
    act(() => hook.result.current.startOver())
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(hook.result.current.state).toMatchObject({ status: 'ready', chatId: 'new-1' })
    expect(client.createWorkflowDesigner).toHaveBeenCalledTimes(1)
  })

  it('never replaces the earlier conversation it shows to read', async () => {
    const client = fakeClient([row('current'), row('older')])
    const hook = open(client, 'earlier')
    await ready(hook)
    act(() => hook.result.current.startOver())
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(hook.result.current.state).toMatchObject({ chatId: 'older', viewing: 'earlier' })
    expect(client.createWorkflowDesigner).not.toHaveBeenCalled()
  })

  it.each([
    [{ readOnly: true, companionClosed: null }, true],
    [{ readOnly: false, companionClosed: 'workflow_trashed' }, true],
    [{ readOnly: false, companionClosed: null }, false],
  ])('treats %o as a conversation that cannot continue: %s', (state, expected) => {
    expect(cannotContinue(state)).toBe(expected)
  })
})
