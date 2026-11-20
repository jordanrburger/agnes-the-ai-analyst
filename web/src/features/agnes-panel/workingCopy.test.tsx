import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { AskAnswer } from '../ask-dock/useAskThread'
import {
  AnswerEdits,
  WorkingCopyTools,
  refetchForTurn,
  workingCopyApi,
  type WorkingCopy,
} from './workingCopy'

afterEach(() => vi.unstubAllGlobals())

const copy: WorkingCopy = {
  id: 'wc1',
  artifact_id: 'a1',
  kind: 'html',
  base_version: 4,
  head_version: 4,
  head_pinned: false,
  readers_see_version: 4,
  stale: false,
  has_changes: true,
  changes: { text: 1, formatting: 0, items: [] },
  revision: 2,
  revisions: [],
  turns: [
    { chat_session_id: 'c1', turn_id: 't1', before_revision: 1, after_revision: 2, clean: true },
  ],
}

const answer: AskAnswer = {
  question: 'Fix the typo',
  text: 'Fixed.',
  status: 'done',
  note: '',
  chatId: 'c1',
  turnId: 't1',
  error: null,
  approval: null,
}

function serve(replies: Record<string, (body: unknown) => Response>) {
  const calls: { path: string; body: unknown }[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const path = new URL(request.url).pathname
    const body = request.method === 'POST' ? await request.json() : null
    calls.push({ path, body })
    const reply = replies[path]
    if (!reply) throw new Error(`Unexpected request: ${path}`)
    return reply(body)
  })
  return calls
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const wrap = (ui: ReactNode) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}
    >
      {ui}
    </QueryClientProvider>,
  )

const client = () => workingCopyApi(createApiClient('csrf', 'http://localhost'), 'a1')

const t1 = {
  chat_session_id: 'c1',
  turn_id: 't1',
  before_revision: 0,
  after_revision: 1,
  clean: true,
}
const t2 = {
  chat_session_id: 'c1',
  turn_id: 't2',
  before_revision: 1,
  after_revision: 2,
  clean: true,
}
const rev = (revision: number, restored_from: number | null = null) => ({
  revision,
  restored_from,
  content_sha256: `h${revision}`,
})

it.each([
  { name: 'the only answer', copy, expected: { revision: 1, expected_revision: 2 } },
  {
    name: 'an earlier answer once the newer one is undone',
    copy: {
      ...copy,
      revision: 3,
      revisions: [rev(1), rev(2), rev(3, 1)],
      turns: [t1, t2],
    },
    expected: { revision: 0, expected_revision: 3 },
  },
])('undoes $name by restoring the revision before it', async ({ copy, expected }) => {
  const calls = serve({
    '/api/artifacts/a1/working-copy': () => json(copy),
    '/api/artifacts/a1/working-copy/restore': () => json({ working_copy_revision: 4 }),
  })
  const onRestored = vi.fn()
  wrap(
    <AnswerEdits
      answer={answer}
      copy={copy}
      client={client()}
      brand="Agnes"
      onRestored={onRestored}
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
  await waitFor(() => expect(onRestored).toHaveBeenCalled())
  expect(calls.filter((c) => c.body !== null)).toEqual([
    { path: '/api/artifacts/a1/working-copy/restore', body: expected },
  ])
})

it('refuses Undo when the page was typed in after the change, even if the copy shown is stale', async () => {
  const typed = { ...copy, revision: 5 }
  const calls = serve({ '/api/artifacts/a1/working-copy': () => json(typed) })
  const onRestored = vi.fn()
  wrap(
    <AnswerEdits
      answer={answer}
      copy={copy}
      client={client()}
      brand="Agnes"
      onRestored={onRestored}
      hold={(work) => work(5)}
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
  await screen.findByRole('alert')
  expect(calls.map((c) => c.path)).not.toContain('/api/artifacts/a1/working-copy/restore')
  expect(onRestored).toHaveBeenCalled()
})

it('publishes over a newer version only when asked to', async () => {
  const calls = serve({
    '/api/artifacts/a1/working-copy/publish': (body) =>
      (body as { overwrite: boolean }).overwrite
        ? json({ published_version: 6, replayed: false })
        : json({ detail: { error: 'working_copy_stale', head_version: 5, base_version: 4 } }, 409),
  })
  const onPublished = vi.fn()
  wrap(
    <WorkingCopyTools
      copy={copy}
      client={client()}
      brand="Agnes"
      onPublished={onPublished}
      onDiscarded={vi.fn()}
      onStale={vi.fn()}
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Publish v5' }))
  fireEvent.click(
    within(await screen.findByRole('dialog')).getByRole('button', { name: 'Publish v5' }),
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Publish anyway' }))
  await waitFor(() => expect(onPublished).toHaveBeenCalledWith(6))
  expect(calls.map((c) => (c.body as { overwrite: boolean }).overwrite)).toEqual([false, true])
})

it('holds Publish and Discard while a typed edit is still saving', () => {
  const calls = serve({})
  wrap(
    <WorkingCopyTools
      copy={copy}
      client={client()}
      brand="Agnes"
      onPublished={vi.fn()}
      onDiscarded={vi.fn()}
      onStale={vi.fn()}
      pending="Saving your edit…"
    />,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Publish v5' }))
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(calls).toEqual([])
})

it('finds the newest answer’s change when the working copy catches up after the turn ends', async () => {
  const replies = [{ ...copy, turns: [] }, { ...copy, turns: [] }, copy]
  const refetch = vi.fn(async () => ({ data: replies.shift() ?? copy }))
  const turn = await refetchForTurn(refetch, 't1', async () => undefined)
  expect(turn?.turn_id).toBe('t1')
  expect(refetch).toHaveBeenCalledTimes(3)
})
