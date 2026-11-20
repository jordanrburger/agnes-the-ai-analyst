import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { WorkingCopy } from '../agnes-panel/workingCopy'
import { useTypedEdits, type TypedEditsOptions } from './typedEdits'

afterEach(() => {
  document.body.innerHTML = ''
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

it('posts a typed change to the working copy and tells the frame it saved', async () => {
  const calls = serve(() => json({ working_copy_revision: 3 }))
  const { frame, post, onChanged, send } = setup()
  frame.focus()
  send(edit)
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(3))
  expect(calls).toEqual([
    {
      path: '/api/artifacts/a1/edits',
      search: '',
      body: {
        base_version: 4,
        to: 'working_copy',
        ops: [{ op: 'replace_text', old: 'EMEA grew 8%', new: 'EMEA grew 9%' }],
        idempotency_key: expect.any(String),
      },
    },
  ])
  expect(post).toHaveBeenCalledWith({ type: 'pub-edit-result', id: 'e1abc', ok: true })
})

it('ignores a change from a frame nobody is typing in, or from another window', async () => {
  const calls = serve(() => json({ working_copy_revision: 3 }))
  const { frame, post, send } = setup()
  send(edit)
  frame.focus()
  send(edit, window)
  send(edit, document.createElement('iframe').contentWindow)
  await Promise.resolve()
  expect(calls).toEqual([])
  expect(post).not.toHaveBeenCalled()
})

it('retries an ambiguous change on the span the frame pointed at', async () => {
  const calls = serve((path, _body, n) => {
    if (n === 1) return json({ detail: { error: 'text_ambiguous' } }, 409)
    if (path.endsWith('/outline'))
      return json({
        kind: 'html',
        has_more: false,
        data: [
          { id: 's1_a', text: 'EMEA grew 8%', truncated: false, occurrence: 1 },
          { id: 's2_b', text: 'EMEA grew 8% in Q3', truncated: false, occurrence: 1 },
          { id: 's3_c', text: 'EMEA grew 8%', truncated: false, occurrence: 2 },
        ],
      })
    return json({ working_copy_revision: 3 })
  })
  const { frame, onChanged, send } = setup()
  frame.focus()
  send(edit)
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith(3))
  expect(calls[1]).toMatchObject({
    path: '/api/artifacts/a1/versions/4/outline',
    search: expect.stringContaining('working_copy=true'),
  })
  expect(calls[2]?.body).toMatchObject({
    ops: [{ op: 'replace_text', span: 's3_c', new: 'EMEA grew 9%' }],
  })
})
