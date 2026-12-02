import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ServerFrame } from '../../api/chatFrames'
import type { TranscriptItem } from './model'
import {
  useDesignerAsks,
  useWorkflowBridge,
  withoutPendingClear,
  withPrefill,
} from './useWorkflowBridge'
import { WORKING_COPY_WAIT_MS, WorkingCopyMissing } from './workflowPropose'

const call = (id: string, artifact: string, tool = 'mcp__agnes__workflow_update') =>
  ({ type: 'tool_call', tool, tool_use_id: id, args: { artifact_id: artifact } }) as ServerFrame
const result = (id: string, isError = false, version?: number) =>
  ({
    type: 'tool_result',
    tool_use_id: id,
    is_error: isError,
    result: version === undefined ? {} : { artifact_id: 'wf-1', version_number: version },
  }) as ServerFrame

const OPS = [{ op: 'set', step: 'read', field: 'title', value: 'Fetch issues' }]
const preview = (id: string, artifact: string, ops: unknown = OPS) =>
  ({
    type: 'tool_call',
    tool: 'mcp__agnes-foundation__workflow_edit_preview',
    tool_use_id: id,
    args: { artifact_id: artifact, yaml: 'workflow: watch\n', ops },
  }) as ServerFrame

const fromParent = () => {
  const post = vi.fn()
  const parent = { postMessage: post } as unknown as Window
  vi.spyOn(window, 'parent', 'get').mockReturnValue(parent)
  const send = (data: unknown, source: unknown = parent, origin = window.location.origin) =>
    act(() => {
      window.dispatchEvent(new MessageEvent('message', { data, origin, source: source as Window }))
    })
  return { post, parent, send }
}

const copy = (baseVersion: number, artifactId = 'wf-1') => ({
  type: 'agnes:workflow-working-copy',
  artifactId,
  baseVersion,
  yaml: 'workflow: watch\n',
})

describe('useWorkflowBridge', () => {
  afterEach(() => vi.restoreAllMocks())

  it('tells the page only about a successful save of its own workflow, matched by call id', () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1'))
    hook.current.onFrame(call('a', 'wf-1'))
    hook.current.onFrame(call('b', 'wf-2'))
    hook.current.onFrame(call('c', 'wf-1'))
    hook.current.onFrame(call('d', 'wf-1', 'mcp__agnes__workflow_create'))
    hook.current.onFrame(result('b'))
    hook.current.onFrame(result('c', true))
    hook.current.onFrame(result('d'))
    hook.current.onFrame(result('unknown'))
    expect(post).not.toHaveBeenCalled()
    hook.current.onFrame(result('a', false, 3))
    hook.current.onFrame(result('a', false, 3))
    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:workflow-saved', artifactId: 'wf-1', version: 3 },
      window.location.origin,
    )
  })

  it('names no version when the save result does not carry one', () => {
    const post = vi.fn()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1'))
    hook.current.onFrame(call('a', 'wf-1'))
    hook.current.onFrame(result('a'))
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:workflow-saved', artifactId: 'wf-1' },
      window.location.origin,
    )
  })

  it('sends with each message the latest working copy its own page posted', async () => {
    const { post, send } = fromParent()
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1', true))
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:workflow-frame-ready', artifactId: 'wf-1' },
      window.location.origin,
    )
    const first = hook.current.workingCopy()
    send(copy(4), window)
    send(copy(4), undefined, 'https://elsewhere.example.com')
    send(copy(4, 'wf-2'))
    send(copy(0))
    send({ ...copy(4), yaml: 'x'.repeat(256 * 1024 + 1) })
    send(copy(4))
    await expect(first).resolves.toEqual({
      artifact_id: 'wf-1',
      base_version: 4,
      yaml: 'workflow: watch\n',
    })
    send(copy(5))
    await expect(hook.current.workingCopy()).resolves.toMatchObject({ base_version: 5 })
  })

  it('hands a successful preview of its own workflow to the page as a proposal, once', async () => {
    const { post, send } = fromParent()
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1', true))
    send(copy(4))
    await hook.current.workingCopy()
    post.mockClear()
    hook.current.onFrame(preview('p1', 'wf-1'))
    hook.current.onFrame(preview('p2', 'wf-1'))
    hook.current.onFrame(preview('p3', 'wf-2'))
    hook.current.onFrame(preview('p4', 'wf-1', 'rename it'))
    hook.current.onFrame(result('p2', true))
    hook.current.onFrame(result('p3'))
    hook.current.onFrame(result('p4'))
    expect(post).not.toHaveBeenCalled()
    hook.current.onFrame(result('p1'))
    hook.current.onFrame(result('p1'))
    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith(
      {
        type: 'agnes:workflow-proposed',
        artifactId: 'wf-1',
        ops: OPS,
        proposalId: 'p1',
        baseVersion: 4,
      },
      window.location.origin,
    )
  })

  it('after a reload hands a replayed preview over on the version its call names', () => {
    const { post } = fromParent()
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1', true))
    post.mockClear()
    hook.current.onFrame({
      ...preview('p1', 'wf-1'),
      args: { artifact_id: 'wf-1', base_version: 6, working_copy: true, ops: OPS },
      turn_id: 'turn-1',
    } as ServerFrame)
    hook.current.onFrame(result('p1'))
    expect(post).toHaveBeenCalledWith(
      {
        type: 'agnes:workflow-proposed',
        artifactId: 'wf-1',
        ops: OPS,
        proposalId: 'p1',
        turnId: 'turn-1',
        baseVersion: 6,
      },
      window.location.origin,
    )
  })

  it('refuses to send when its page never hands over the working copy', async () => {
    vi.useFakeTimers()
    try {
      fromParent()
      const { result: hook } = renderHook(() => useWorkflowBridge('wf-1', true))
      const asked = hook.current.workingCopy().catch((error: unknown) => error)
      await vi.advanceTimersByTimeAsync(WORKING_COPY_WAIT_MS)
      expect(await asked).toBeInstanceOf(WorkingCopyMissing)
    } finally {
      vi.useRealTimers()
    }
  })

  it('outside the diagram editor sends no working copy and proposes nothing', async () => {
    const { post, send } = fromParent()
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1'))
    send(copy(4))
    await expect(hook.current.workingCopy()).resolves.toBeNull()
    hook.current.onFrame(preview('p1', 'wf-1'))
    hook.current.onFrame(result('p1'))
    expect(post).not.toHaveBeenCalled()
  })

  it('takes each ask from the page once, in order, whatever the conversation holds', () => {
    const { send } = fromParent()
    const { result: hook } = renderHook(() => useWorkflowBridge('wf-1', true))
    const ask = (id: unknown, text: unknown, extra: Record<string, unknown> = {}) =>
      send({ type: 'agnes:workflow-ask', artifactId: 'wf-1', id, text, ...extra })
    send({ type: 'agnes:workflow-ask', artifactId: 'wf-2', id: 'a', text: 'Hi' })
    ask('b', 42)
    ask('c', 'x'.repeat(4001))
    ask('bad id!', 'Hi')
    send({ type: 'agnes:workflow-ask', artifactId: 'wf-1', id: 'd', text: 'Hi' }, window)
    expect(hook.current.asks).toEqual([])
    ask('send-1', 'Fix the budget', { send: true })
    ask('ask-2', 'Change the step: ')
    ask('send-1', 'Fix the budget', { send: true })
    expect(hook.current.asks).toEqual([
      { id: 'send-1', text: 'Fix the budget', send: true },
      { id: 'ask-2', text: 'Change the step: ', send: false },
    ])
    act(() => hook.current.takeAsk('send-1'))
    expect(hook.current.asks).toEqual([{ id: 'ask-2', text: 'Change the step: ', send: false }])
  })
})

describe('useDesignerAsks', () => {
  it('waits for the conversation, then sends or fills the box for each ask once', () => {
    const take = vi.fn()
    const prefill = vi.fn()
    const send = vi.fn()
    const asks = [
      { id: 'send-1', text: 'Fix the budget', send: true },
      { id: 'ask-2', text: 'Change the step: ', send: false },
    ]
    const { rerender } = renderHook(
      ({ ready }) => useDesignerAsks({ asks, ready, take, prefill, send }),
      { initialProps: { ready: false } },
    )
    expect(take).not.toHaveBeenCalled()
    rerender({ ready: true })
    expect(send).toHaveBeenCalledWith('Fix the budget')
    expect(prefill).toHaveBeenCalledWith('Change the step: ')
    expect(take.mock.calls).toEqual([['send-1'], ['ask-2']])
  })
})

describe('withoutPendingClear', () => {
  const said = (id: string, text: string, status?: 'sending' | 'failed'): TranscriptItem => ({
    kind: 'message',
    message: { id, role: 'user', parts: [{ type: 'text', text }], ...(status ? { status } : {}) },
  })

  it('keeps the clear command of Start over out of the transcript unless sending it failed', () => {
    const question = said('m1', 'Add a step that posts to Slack')
    const sending = [question, said('m2', '/clear', 'sending')]
    expect(withoutPendingClear(sending)).toEqual([question])
    const failed = [question, said('m3', '/clear', 'failed')]
    expect(withoutPendingClear(failed)).toBe(failed)
    const plain = [question]
    expect(withoutPendingClear(plain)).toBe(plain)
  })
})

describe('withPrefill', () => {
  it('fills an empty box with the ask', () => {
    expect(withPrefill('', 'Add an approval step')).toBe('Add an approval step')
    expect(withPrefill('  ', 'h')).toBe('h')
  })
  it('keeps an unsent draft: a typed letter carries it on, a longer ask goes after it', () => {
    expect(withPrefill('Rename the second', ' ')).toBe('Rename the second ')
    expect(withPrefill('Rename the second', 's')).toBe('Rename the seconds')
    expect(withPrefill('Rename the second', 'Add a step')).toBe('Rename the second\n\nAdd a step')
  })
})
