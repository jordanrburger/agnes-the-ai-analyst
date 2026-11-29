import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EditOp, EditOpResult, EditPreview, EditPreviewRequest } from '../types'
import { PREVIEW_DELAY_MS, useWorkflowEditor } from './useWorkflowEditor'

const DEFINITION = {
  workflow: 'support-watch',
  goal: 'Tell finance',
  do: [
    { draft: { agent: '$bindings.writer', task: 'Draft it', title: 'Draft summary' } },
    { notify: { call: 'slack.post_message', title: 'Notify finance' } },
  ],
}

function previewOf(results: EditOpResult[], base = 7, definition = DEFINITION): EditPreview {
  return {
    base_version: base,
    head_version: base,
    definition,
    valid: true,
    errors: [],
    warnings: [],
    yaml: 'workflow: support-watch\n',
    changes: { steps: [], other: [] },
    ops: results,
    scope: {},
  }
}

interface Call {
  body: EditPreviewRequest
  resolve: (preview: EditPreview) => void
  reject: (error: unknown) => void
}

function stubClient() {
  const calls: Call[] = []
  const client = {
    previewEdits: vi.fn(
      (_id: string, body: EditPreviewRequest) =>
        new Promise<EditPreview>((resolve, reject) => calls.push({ body, resolve, reject })),
    ),
  }
  return { client, calls }
}

const applied = (count: number): EditOpResult[] =>
  Array.from({ length: count }, (_, index) => ({ index, applied: true }))

const setTitle = (step: string, title: string): EditOp => ({
  op: 'set',
  step,
  field: 'title',
  value: title,
})

async function settle(call: Call | undefined, preview: EditPreview) {
  await act(async () => {
    call?.resolve(preview)
    await Promise.resolve()
  })
}

describe('useWorkflowEditor', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  function mount() {
    const stub = stubClient()
    const hook = renderHook(() =>
      useWorkflowEditor({ client: stub.client, id: 'wf-1', start: { head: 7, from: 7 } }),
    )
    return { ...stub, hook }
  }

  it('previews at once on start, then only after a pause in the changes', async () => {
    const { calls, hook } = mount()
    expect(calls).toHaveLength(1)
    expect(calls[0]!.body).toEqual({ base_version: 7, ops: [], scope_for: [] })
    await settle(calls[0], previewOf([]))
    expect(hook.result.current.preview?.definition).toEqual(DEFINITION)

    act(() => hook.result.current.apply(setTitle('draft', 'D')))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS - 1))
    act(() => hook.result.current.apply({ op: 'set', step: null, field: 'goal', value: 'G' }))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS - 1))
    expect(calls).toHaveLength(1)
    expect(hook.result.current.checking).toBe(true)
    act(() => vi.advanceTimersByTime(1))
    expect(calls).toHaveLength(2)
    expect(calls[1]!.body.ops).toEqual([
      setTitle('draft', 'D'),
      { op: 'set', step: null, field: 'goal', value: 'G' },
    ])
    await settle(calls[1], previewOf(applied(2)))
    expect(hook.result.current.checking).toBe(false)
  })

  it('keeps only the answer to the newest request', async () => {
    const { calls, hook } = mount()
    await settle(calls[0], previewOf([]))
    act(() => hook.result.current.apply(setTitle('draft', 'First')))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    act(() => hook.result.current.apply({ op: 'set', step: null, field: 'goal', value: 'G' }))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    expect(calls).toHaveLength(3)
    const newest = { ...DEFINITION, goal: 'G' }
    await settle(calls[2], previewOf(applied(2), 7, newest))
    await settle(calls[1], previewOf(applied(1), 7, { ...DEFINITION, goal: 'Old answer' }))
    expect(hook.result.current.preview?.definition).toEqual(newest)
  })

  it('drops an answer that arrives after the changes moved on', async () => {
    const { calls, hook } = mount()
    await settle(calls[0], previewOf([]))
    act(() => hook.result.current.apply(setTitle('draft', 'First')))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    act(() => hook.result.current.apply({ op: 'set', step: null, field: 'goal', value: 'G' }))
    await settle(calls[1], previewOf(applied(1), 7, { ...DEFINITION, goal: 'Stale' }))
    expect(hook.result.current.preview?.definition).toEqual(DEFINITION)
    expect(hook.result.current.checking).toBe(true)
  })

  it('undoes and redoes the last change, and merges typing in one field', async () => {
    const { calls, hook } = mount()
    await settle(calls[0], previewOf([]))
    act(() => hook.result.current.apply(setTitle('draft', 'D')))
    act(() => hook.result.current.apply(setTitle('draft', 'Dr')))
    act(() => hook.result.current.apply({ op: 'set', step: 'draft', field: 'task', value: 'T' }))
    expect(hook.result.current.ops).toEqual([
      setTitle('draft', 'Dr'),
      { op: 'set', step: 'draft', field: 'task', value: 'T' },
    ])
    const before = hook.result.current.revision
    act(() => hook.result.current.undo())
    expect(hook.result.current.ops).toEqual([setTitle('draft', 'Dr')])
    expect(hook.result.current.canRedo).toBe(true)
    expect(hook.result.current.revision).toBeGreaterThan(before)
    act(() => hook.result.current.redo())
    expect(hook.result.current.ops).toHaveLength(2)
    act(() => hook.result.current.undo())
    act(() => hook.result.current.undo())
    expect(hook.result.current.ops).toEqual([])
    expect(hook.result.current.dirty).toBe(false)
    act(() => hook.result.current.apply(setTitle('notify', 'N')))
    expect(hook.result.current.canRedo).toBe(false)
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    expect(calls.at(-1)!.body.ops).toEqual([setTitle('notify', 'N')])
  })

  it('applies a set of changes as one undoable change and replaces it in place', async () => {
    const { calls, hook } = mount()
    await settle(calls[0], previewOf([]))
    act(() => hook.result.current.apply(setTitle('draft', 'D')))
    const first = { key: 'first' }
    const proposal = [setTitle('draft', 'Dr'), { op: 'delete', step: 'notify' } as EditOp]
    act(() => hook.result.current.applyGroup(proposal, first))
    expect(calls).toHaveLength(2)
    expect(calls[1]!.body.ops).toEqual([setTitle('draft', 'D'), ...proposal])
    expect(hook.result.current.lastGroup).toBe(first)

    act(() => hook.result.current.apply(setTitle('notify', 'N')))
    const second = { key: 'second' }
    act(() => hook.result.current.applyGroup([setTitle('draft', 'Final')], second, first))
    expect(hook.result.current.ops).toEqual([
      setTitle('draft', 'D'),
      setTitle('notify', 'N'),
      setTitle('draft', 'Final'),
    ])
    act(() => hook.result.current.apply(setTitle('draft', 'Typed')))
    expect(hook.result.current.ops).toHaveLength(4)
    act(() => hook.result.current.undo())
    expect(hook.result.current.lastGroup).toBe(second)
    act(() => hook.result.current.undo())
    expect(hook.result.current.ops).toEqual([setTitle('draft', 'D'), setTitle('notify', 'N')])
    act(() => hook.result.current.redo())
    expect(hook.result.current.ops.at(-1)).toEqual(setTitle('draft', 'Final'))
    expect(hook.result.current.lastGroup).toBe(second)
  })

  it('writes the name the server picked back into an insert', async () => {
    const { calls, hook } = mount()
    await settle(calls[0], previewOf([]))
    const insert: EditOp = {
      op: 'insert',
      slot: { list: { owner: null, part: 'do' }, after: 'draft' },
      kind: 'agent',
      title: 'Check facts',
    }
    act(() => hook.result.current.apply(insert))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    await settle(calls[1], previewOf([{ index: 0, applied: true, name: 'check_facts' }]))
    expect(hook.result.current.ops).toEqual([{ ...insert, name: 'check_facts' }])
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS * 2))
    expect(calls).toHaveLength(2)
  })

  it('undoes an added step together with the fields set for it once it has its name', async () => {
    const { calls, hook } = mount()
    await settle(calls[0], previewOf([]))
    const added = {}
    const insert: EditOp = {
      op: 'insert',
      slot: { list: { owner: null, part: 'do' }, after: 'draft' },
      kind: 'call',
      title: 'Post a message',
    }
    act(() => hook.result.current.apply(insert, added))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    await settle(calls[1], previewOf([{ index: 0, applied: true, name: 'post_a_message' }]))
    act(() =>
      hook.result.current.apply(
        { op: 'set', step: 'post_a_message', field: 'call', value: 'slack.post_message' },
        added,
      ),
    )
    expect(hook.result.current.ops).toHaveLength(2)
    expect([...hook.result.current.ownInserts]).toEqual(['post_a_message'])
    expect(hook.result.current.laterOps).toEqual([])
    act(() => hook.result.current.undo())
    expect(hook.result.current.ops).toEqual([])
    expect(hook.result.current.canUndo).toBe(false)
  })

  it('replays the changes on a newer head and names what no longer applies', async () => {
    const { calls, hook } = mount()
    await settle(calls[0], previewOf([]))
    act(() => hook.result.current.apply(setTitle('draft', 'Draft it')))
    act(() => hook.result.current.apply({ op: 'delete', step: 'notify' }))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    await settle(calls[1], previewOf(applied(2)))
    expect(hook.result.current.previewBase).toBe(7)
    act(() => hook.result.current.rebase(9))
    expect(calls).toHaveLength(3)
    expect(calls[2]!.body).toMatchObject({ base_version: 9, made_on: { version: 7, count: 2 } })
    expect(calls[2]!.body.ops).toHaveLength(2)
    expect(hook.result.current.base).toBe(9)
    expect(hook.result.current.previewBase).toBe(7)
    await settle(
      calls[2],
      previewOf(
        [
          { index: 0, applied: true },
          { index: 1, applied: false, reason: 'there is no step named notify' },
        ],
        9,
      ),
    )
    const editor = hook.result.current
    expect(editor.base).toBe(9)
    expect(editor.replayed).toEqual({ from: 7, to: 9 })
    expect(editor.conflicts).toHaveLength(1)
    expect(editor.conflicts[0]!.title).toBe('Deleting “Notify finance” no longer applies')
    expect(editor.conflicts[0]!.detail).toBe('The step “Notify finance” was removed.')
    act(() => hook.result.current.drop(editor.conflicts[0]!))
    expect(hook.result.current.ops).toEqual([setTitle('draft', 'Draft it')])
  })

  it('moves to a newer head quietly when nothing was changed', async () => {
    const { calls, hook } = mount()
    await settle(calls[0], previewOf([]))
    act(() => hook.result.current.rebase(8))
    expect(calls[1]!.body).toMatchObject({ base_version: 8, ops: [] })
    await settle(calls[1], previewOf([], 8))
    expect(hook.result.current.base).toBe(8)
    expect(hook.result.current.from).toBe(8)
    expect(hook.result.current.replayed).toBeNull()
  })

  it('asks for no preview while it is off, and starts checking the moment it is on', async () => {
    const stub = stubClient()
    const hook = renderHook(
      ({ enabled }) =>
        useWorkflowEditor({
          client: stub.client,
          id: 'wf-1',
          start: { head: 7, from: 7 },
          enabled,
        }),
      { initialProps: { enabled: false } },
    )
    act(() => hook.result.current.rebase(8))
    act(() => vi.advanceTimersByTime(PREVIEW_DELAY_MS * 2))
    expect(stub.calls).toHaveLength(0)
    hook.rerender({ enabled: true })
    expect(stub.calls).toHaveLength(1)
    expect(stub.calls[0]!.body).toMatchObject({ base_version: 8, ops: [] })
    await settle(stub.calls[0], previewOf([], 8))
    act(() =>
      hook.result.current.restart({ head: 8, from: 8, definition: DEFINITION, edited: true }),
    )
    hook.rerender({ enabled: false })
    expect(stub.calls).toHaveLength(2)
    expect(hook.result.current.dirty).toBe(true)
  })

  it('counts a definition handed back from the YAML editor as unsaved changes on a head move', async () => {
    const stub = stubClient()
    const start = { head: 7, from: 7, definition: DEFINITION, edited: true }
    const hook = renderHook(() => useWorkflowEditor({ client: stub.client, id: 'wf-1', start }))
    expect(stub.calls[0]!.body).toMatchObject({ base_version: 7, ops: [], definition: DEFINITION })
    await settle(stub.calls[0], previewOf([]))
    expect(hook.result.current.dirty).toBe(true)
    act(() => hook.result.current.rebase(9))
    expect(stub.calls[1]!.body).toMatchObject({ base_version: 9, definition: DEFINITION })
    expect(hook.result.current.replayed).toEqual({ from: 7, to: 9 })
    expect(hook.result.current.from).toBe(7)
  })

  it('keeps an unsaved working copy across a reload, with the designer turn that made it, until it is saved', async () => {
    window.sessionStorage.clear()
    const usePersisted = () =>
      useWorkflowEditor({
        client: stubClient().client,
        id: 'wf-1',
        start: { head: 7, from: 7 },
        persist: 'wf-1',
      })
    const first = renderHook(usePersisted)
    act(() => first.result.current.apply(setTitle('draft', 'D')))
    act(() => first.result.current.applyGroup([setTitle('notify', 'N')], { turn: 'turn-1' }))
    expect(first.result.current.restored).toBe(false)

    const reloaded = renderHook(usePersisted)
    expect(reloaded.result.current.restored).toBe(true)
    expect(reloaded.result.current.ops).toEqual([setTitle('draft', 'D'), setTitle('notify', 'N')])
    expect(reloaded.result.current.groupFor('turn-1')).toBe(reloaded.result.current.lastGroup)
    act(() => reloaded.result.current.undo())
    expect(reloaded.result.current.ops).toEqual([setTitle('draft', 'D')])

    act(() => reloaded.result.current.restart({ head: 8, from: 8 }))
    expect(renderHook(usePersisted).result.current.restored).toBe(false)
    first.unmount()
    expect(window.sessionStorage.length).toBe(0)
  })

  it('replays a copy kept from an older version on the newer one instead of overwriting it', () => {
    window.sessionStorage.clear()
    const persistedOn = (head: number) => () =>
      useWorkflowEditor({
        client: stubClient().client,
        id: 'wf-1',
        start: { head, from: head },
        persist: 'wf-1',
      })
    const kept = renderHook(persistedOn(7))
    act(() => kept.result.current.apply(setTitle('draft', 'D')))

    expect(renderHook(persistedOn(6)).result.current.restored).toBe(false)
    const newer = renderHook(persistedOn(9))
    expect(newer.result.current.restored).toBe(true)
    expect(newer.result.current.base).toBe(7)
    act(() => newer.result.current.rebase(9))
    expect(newer.result.current.base).toBe(9)
    expect(newer.result.current.replayed).toEqual({ from: 7, to: 9 })
    expect(newer.result.current.ops).toEqual([setTitle('draft', 'D')])
  })

  it('keeps the version the changes were made on across a reload after a rebase', async () => {
    window.sessionStorage.clear()
    const persistedOn = (head: number, stub: ReturnType<typeof stubClient>) => () =>
      useWorkflowEditor({
        client: stub.client,
        id: 'wf-1',
        start: { head, from: head },
        persist: 'wf-1',
      })
    const before = stubClient()
    const first = renderHook(persistedOn(7, before))
    await settle(before.calls[0], previewOf([]))
    act(() => first.result.current.apply(setTitle('draft', 'D')))
    act(() => first.result.current.rebase(9))
    const after = stubClient()
    const reloaded = renderHook(persistedOn(9, after))
    expect(reloaded.result.current.restored).toBe(true)
    const last = after.calls[after.calls.length - 1]!
    expect(last.body).toMatchObject({ base_version: 9, made_on: { version: 7, count: 1 } })
  })

  it('keeps working when the browser refuses its storage', () => {
    const refuse = () => {
      throw new DOMException('denied', 'SecurityError')
    }
    const getItem = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(refuse)
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(refuse)
    try {
      const hook = renderHook(() =>
        useWorkflowEditor({
          client: stubClient().client,
          id: 'wf-1',
          start: { head: 7, from: 7 },
          persist: 'wf-1',
        }),
      )
      act(() => hook.result.current.apply(setTitle('draft', 'D')))
      expect(hook.result.current.ops).toEqual([setTitle('draft', 'D')])
      expect(hook.result.current.restored).toBe(false)
    } finally {
      getItem.mockRestore()
      setItem.mockRestore()
    }
  })
})
