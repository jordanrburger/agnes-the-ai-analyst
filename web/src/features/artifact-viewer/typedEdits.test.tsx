import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { WorkingCopy } from '../agnes-panel/workingCopy'
import { toast } from '../../patterns/toast'
import { REPLACED, useTypedEdits, type TypedEditsOptions } from './typedEdits'

vi.mock('../../patterns/toast', () => ({
  toast: Object.assign(vi.fn(), { warning: vi.fn(), error: vi.fn(), info: vi.fn() }),
}))

const activation = { isActive: true }
Object.defineProperty(navigator, 'userActivation', { value: activation, configurable: true })

afterEach(() => {
  document.body.innerHTML = ''
  activation.isActive = true
  vi.unstubAllGlobals()
})

const copy = { id: 'wc1', kind: 'html', base_version: 4, revision: 2 } as WorkingCopy

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

function serve(reply: (path: string, body: unknown, call: number) => Response) {
  const calls: { path: string; search: string; body: unknown }[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const url = new URL(request.url)
    const body = request.method === 'POST' ? await request.json() : null
    calls.push({ path: url.pathname, search: url.search, body })
    return reply(url.pathname, body, calls.length)
  })
  return calls
}

function setup(overrides: Partial<TypedEditsOptions> = {}) {
  const frame = document.createElement('iframe')
  frame.tabIndex = 0
  document.body.append(frame)
  const post = vi.fn()
  const onChanged = vi.fn()
  const { result } = renderHook(() =>
    useTypedEdits({
      api: createApiClient('csrf', 'http://localhost'),
      artifactId: 'a1',
      enabled: true,
      kind: 'html',
      copy: () => copy,
      head: () => 4,
      frame: () => frame,
      post,
      onStale: vi.fn(),
      onOutdated: vi.fn(),
      onChanged,
      onUndone: vi.fn(),
      ...overrides,
    }),
  )
  const send = (data: unknown, source: Window | null = frame.contentWindow) =>
    act(() => result.current.handle(new MessageEvent('message', { data, source, origin: 'null' })))
  return { frame, post, onChanged, send, result }
}

const edit = {
  type: 'pub-edit',
  id: 'e1abc',
  old: 'EMEA grew 8%',
  new: 'EMEA grew 9%',
  prefix: '',
  suffix: '',
  occurrence: 2,
  count: 2,
}

const open = { type: 'pub-edit-open', id: 'e1abc', old: 'EMEA grew 8%' }

const outline = (data: { id: string; text: string }[]) =>
  json({ kind: 'html', has_more: false, data: data.map((s) => ({ ...s, truncated: false })) })

it('posts a typed change to the exact span on the working copy and tells the frame it saved', async () => {
  const calls = serve((path) =>
    path.endsWith('/outline')
      ? outline([
          { id: 's1_a', text: 'EMEA grew 8%' },
          { id: 's2_b', text: 'EMEA grew 8% in Q3' },
          { id: 's3_c', text: 'EMEA grew 8%' },
        ])
      : json({ working_copy_revision: 3, receipt: { text_changes: 1 } }),
  )
  const { post, onChanged, send } = setup()
  send(open)
  send(edit)
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(3))
  expect(calls[0]).toMatchObject({
    path: '/api/artifacts/a1/versions/4/outline',
    search: expect.stringContaining('working_copy=true'),
  })
  expect(calls[1]).toEqual({
    path: '/api/artifacts/a1/edits',
    search: '',
    body: {
      base_version: 4,
      to: 'working_copy',
      ops: [{ op: 'replace_text', span: 's3_c', new: 'EMEA grew 9%' }],
      idempotency_key: expect.any(String),
    },
  })
  expect(post).toHaveBeenCalledWith({ type: 'pub-edit-result', id: 'e1abc', ok: true })
})

it('sends the whole text of a long passage so the server checks every character before replacing it', async () => {
  const long = '📊 ' + 'x'.repeat(400) + ' East'
  const calls = serve((path) =>
    path.endsWith('/outline')
      ? json({
          kind: 'html',
          has_more: false,
          data: [
            {
              id: 's1_a',
              text: [...long].slice(0, 300).join(''),
              chars: [...long].length,
              truncated: true,
            },
          ],
        })
      : json({ working_copy_revision: 3, receipt: { text_changes: 1 } }),
  )
  const { onChanged, send } = setup()
  send({ ...open, old: long })
  send({ ...edit, old: long, new: long.replace('East', 'North'), occurrence: 1, count: 1 })
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(3))
  expect(calls[1]!.body).toMatchObject({
    ops: [{ op: 'replace_text', old: long, new: long.replace('East', 'North') }],
  })
})

it('refuses text the page source only holds inside longer text', async () => {
  const calls = serve(() => outline([{ id: 's1_a', text: 'EMEA grew 8% in Q3' }]))
  const { post, send } = setup()
  send(open)
  send({ ...edit, occurrence: 1, count: 1 })
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(expect.objectContaining({ id: 'e1abc', ok: false })),
  )
  expect(calls.map((c) => c.path)).toEqual(['/api/artifacts/a1/versions/4/outline'])
})

it('ignores a change without a user gesture, with an unannounced id, or from another window', async () => {
  const calls = serve(() => json({ working_copy_revision: 3 }))
  const { send } = setup()
  send(edit)
  send(open, window)
  send(edit)
  activation.isActive = false
  send(open)
  send(edit)
  activation.isActive = true
  send(open)
  activation.isActive = false
  send(edit)
  await Promise.resolve()
  expect(calls).toEqual([])
})

const undoOpen = { type: 'pub-undo-open', id: 'u1abc', old: 'EMEA grew 9%' }
const undoChange = {
  type: 'pub-undo-change',
  id: 'u1abc',
  old: 'EMEA grew 8%',
  new: 'EMEA grew 9%',
  prefix: '',
  suffix: '',
  occurrence: 2,
  count: 2,
}

it('undoes one change by writing the old text back into the exact span that shows it now', async () => {
  const calls = serve((path) =>
    path.endsWith('/outline')
      ? outline([
          { id: 's1_a', text: 'EMEA grew 9%' },
          { id: 's2_b', text: 'EMEA grew 8%' },
          { id: 's3_c', text: 'EMEA grew 9%' },
        ])
      : json({ working_copy_revision: 5, receipt: { text_changes: 1 } }),
  )
  const onUndone = vi.fn()
  const { post, send } = setup({ undoEnabled: true, onUndone })
  send(undoOpen)
  send(undoChange)
  await waitFor(() => expect(onUndone).toHaveBeenCalledWith(5))
  expect(calls[1]?.body).toMatchObject({
    to: 'working_copy',
    ops: [{ op: 'replace_text', span: 's3_c', new: 'EMEA grew 8%' }],
  })
  expect(post).toHaveBeenCalledWith({ type: 'pub-undo-result', id: 'u1abc', ok: true })
})

it('ignores an undo-one-change request without a user gesture', async () => {
  const calls = serve(() => json({ working_copy_revision: 5 }))
  const { send } = setup({ undoEnabled: true })
  send(undoOpen)
  activation.isActive = false
  send(undoChange)
  activation.isActive = true
  send(undoChange)
  await Promise.resolve()
  expect(calls).toEqual([])
})

it('reverts the change its toast names, not the newest one, by its revision', async () => {
  const page = new Map([
    ['s1_a', 'EMEA grew 8%'],
    ['s2_b', 'APAC grew 3%'],
  ])
  const history: [string, string][][] = [[], [], [...page]]
  let revision = 2
  const calls = serve((path, body) => {
    if (path.endsWith('/outline')) return outline([...page].map(([id, text]) => ({ id, text })))
    if (path.endsWith('/working-copy')) return json({ ...copy, revision, revisions: [] })
    if (path.endsWith('/working-copy/restore')) {
      const {
        revision: to,
        expected_revision,
        only,
      } = body as {
        revision: number
        expected_revision: number
        only?: number
      }
      if (expected_revision !== revision)
        return json(
          { detail: { error: 'working_copy_revision_mismatch', message: 'moved on' } },
          409,
        )
      if (only) {
        const before = new Map(history[to])
        const after = new Map(history[only])
        for (const [id, text] of after) if (before.get(id) !== text) page.set(id, before.get(id)!)
      } else for (const [id, text] of history[to]!) page.set(id, text)
      history[++revision] = [...page]
      return json({ working_copy_revision: revision, receipt: { text_changes: 1 } })
    }
    const op = (body as { ops: { span: string; new: string }[] }).ops[0]!
    page.set(op.span, op.new)
    history[++revision] = [...page]
    return json({ working_copy_revision: revision, receipt: { text_changes: 1 } })
  })
  const onUndone = vi.fn()
  const { onChanged, send } = setup({ onUndone })
  send(open)
  send({ ...edit, occurrence: 1, count: 1 })
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(3))
  send({ type: 'pub-edit-open', id: 'e2abc', old: 'APAC grew 3%' })
  send({ ...edit, id: 'e2abc', old: 'APAC grew 3%', new: 'APAC grew 4%', occurrence: 1, count: 1 })
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(4))
  const first = vi
    .mocked(toast)
    .mock.calls.find(([title]) => title === 'Changed \u201cEMEA grew 9%\u201d')
  act(() => first?.[2]?.action?.onClick())
  await waitFor(() => expect(onUndone).toHaveBeenCalledWith(5))
  expect(calls.at(-1)?.body).toEqual({
    revision: 2,
    expected_revision: 4,
    only: 3,
    working_copy_id: 'wc1',
  })
  expect(page.get('s1_a')).toBe('EMEA grew 8%')
  expect(page.get('s2_b')).toBe('APAC grew 4%')
})

it('undoes a typed change that made a duplicate on the edited paragraph, not the first match', async () => {
  const page = new Map([
    ['s1_a', 'Approved'],
    ['s2_b', 'Pending'],
    ['s3_c', 'Pending'],
  ])
  const history: [string, string][][] = [[], [], [...page]]
  let revision = 2
  const calls = serve((path, body) => {
    if (path.endsWith('/outline')) return outline([...page].map(([id, text]) => ({ id, text })))
    if (path.endsWith('/working-copy/restore')) {
      const { revision: to } = body as { revision: number }
      for (const [id, text] of history[to]!) page.set(id, text)
      history[++revision] = [...page]
      return json({ working_copy_revision: revision, receipt: { text_changes: 1 } })
    }
    const op = (body as { ops: { span: string; new: string }[] }).ops[0]!
    page.set(op.span, op.new)
    history[++revision] = [...page]
    return json({ working_copy_revision: revision, receipt: { text_changes: 1 } })
  })
  const { onChanged, send } = setup()
  send({ type: 'pub-edit-open', id: 'e3abc', old: 'Pending' })
  send({ ...edit, id: 'e3abc', old: 'Pending', new: 'Approved', occurrence: 1, count: 2 })
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(3))
  const changed = vi
    .mocked(toast)
    .mock.calls.filter(([title]) => title === 'Changed \u201cApproved\u201d')
    .at(-1)
  act(() => changed?.[2]?.action?.onClick())
  await waitFor(() => expect(calls.at(-1)?.path).toMatch(/working-copy\/restore$/))
  await waitFor(() => expect(page.get('s2_b')).toBe('Pending'))
  expect(page.get('s1_a')).toBe('Approved')
  expect(page.get('s3_c')).toBe('Pending')
})

it('refuses an Undo whose unpublished changes were discarded and replaced meanwhile', async () => {
  const page = new Map([['s1_a', 'EMEA grew 8%']])
  let current = 'wc1'
  const restores: unknown[] = []
  serve((path, body) => {
    if (path.endsWith('/outline')) return outline([...page].map(([id, text]) => ({ id, text })))
    if (path.endsWith('/working-copy/restore')) {
      restores.push(body)
      return (body as { working_copy_id?: string }).working_copy_id === current
        ? json({ working_copy_id: current, working_copy_revision: 4, receipt: {} })
        : json(
            {
              detail: {
                error: 'working_copy_not_found',
                message: 'That working copy no longer exists',
              },
            },
            404,
          )
    }
    const op = (body as { ops: { span: string; new: string }[] }).ops[0]!
    page.set(op.span, op.new)
    return json({
      working_copy_id: current,
      working_copy_revision: 3,
      receipt: { text_changes: 1 },
    })
  })
  const onUndone = vi.fn()
  const { onChanged, send } = setup({ onUndone })
  send(open)
  send({ ...edit, occurrence: 1, count: 1 })
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(3))
  current = 'wc2'
  const changed = vi
    .mocked(toast)
    .mock.calls.filter(([title]) => title === 'Changed \u201cEMEA grew 9%\u201d')
    .at(-1)
  act(() => changed?.[2]?.action?.onClick())
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith(REPLACED, expect.anything()))
  expect(restores).toEqual([{ revision: 2, expected_revision: 3, working_copy_id: 'wc1' }])
  expect(onUndone).not.toHaveBeenCalled()
})

it('saves a second typed change made while the first is still saving, in order', async () => {
  const page = new Map([
    ['s1_a', 'Next steps follow.'],
    ['s2_b', 'Revenue was up.'],
  ])
  let revision = 2
  let release: () => void = () => undefined
  const first = new Promise<void>((resolve) => {
    release = resolve
  })
  const calls = serve((path, body) => {
    if (path.endsWith('/outline')) return outline([...page].map(([id, text]) => ({ id, text })))
    const op = (body as { ops: { span: string; new: string }[] }).ops[0]!
    page.set(op.span, op.new)
    return json({ working_copy_revision: ++revision, receipt: { text_changes: 1 } })
  })
  const served = globalThis.fetch
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = init?.method ?? (input instanceof Request ? input.method : 'GET')
    if (method === 'POST' && revision === 2) await first
    return served(input, init)
  })
  const { post, onChanged, send } = setup()
  send({ type: 'pub-edit-open', id: 'e1abc', old: 'Next steps follow.' })
  send({
    ...edit,
    old: 'Next steps follow.',
    new: 'Next steps follow. Thanks all.',
    occurrence: 1,
    count: 1,
  })
  send({ type: 'pub-edit-open', id: 'e2abc', old: 'Revenue was up.' })
  send({
    ...edit,
    id: 'e2abc',
    old: 'Revenue was up.',
    new: 'Revenue was up. Solid quarter.',
    occurrence: 1,
    count: 1,
  })
  release()
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(4))
  expect(post).toHaveBeenCalledWith({ type: 'pub-edit-result', id: 'e1abc', ok: true })
  expect(post).toHaveBeenCalledWith({ type: 'pub-edit-result', id: 'e2abc', ok: true })
  expect(post).not.toHaveBeenCalledWith(expect.objectContaining({ ok: false }))
  expect(onChanged.mock.calls).toEqual([[3], [4]])
  expect(page.get('s1_a')).toBe('Next steps follow. Thanks all.')
  expect(page.get('s2_b')).toBe('Revenue was up. Solid quarter.')
  expect(calls.filter((c) => c.path.endsWith('/edits'))).toHaveLength(2)
})
