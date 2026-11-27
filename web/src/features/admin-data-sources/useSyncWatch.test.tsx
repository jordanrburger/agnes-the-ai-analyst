import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { adminDataSourcesApi } from './api'
import { useSyncWatch } from './useSyncWatch'

function watch(
  response: (path: string) => Response,
  cache = new QueryClient(),
  source = 'source',
  jobId: string | null = 'run',
) {
  vi.useFakeTimers()
  vi.stubGlobal('fetch', (request: Request) =>
    Promise.resolve(response(new URL(request.url).pathname)),
  )
  const client = adminDataSourcesApi(createApiClient('', 'http://localhost'))
  return renderHook(() => useSyncWatch(client, source, jobId), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={cache}>{children}</QueryClientProvider>
    ),
  })
}

function advance(ms: number) {
  return act(() => vi.advanceTimersByTimeAsync(ms))
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('keeps watching a 31-minute first sync and reports the result for its job', async () => {
  let done = false
  let polls = 0
  const cache = new QueryClient()
  const respond = (path: string) => {
    if (path === '/api/jobs/run') {
      polls++
      return Response.json({ job: { id: 'run', status: done ? 'done' : 'running' } })
    }
    expect(path).toBe('/api/admin/source-connections/source')
    return Response.json({ config: { sync: { last_job_id: 'run', last_result: { added: 241 } } } })
  }
  const wizard = watch(respond, cache)
  await advance(60_000)
  wizard.unmount()
  const atClose = polls
  await advance(20 * 60_000)
  expect(polls).toBe(atClose)
  document.cookie = 'agnes_ident=other-person'
  const otherPerson = watch(respond, cache, 'source', null)
  expect(otherPerson.result.current.pending).toBe(false)
  otherPerson.unmount()
  document.cookie = 'agnes_ident=; Max-Age=0'
  const otherSource = watch(respond, cache, 'other-source', null)
  expect(otherSource.result.current.pending).toBe(false)
  otherSource.unmount()
  const { result, unmount } = watch(respond, cache, 'source', null)
  await advance(10 * 60_000)
  expect(result.current).toMatchObject({ pending: true, running: true, expired: false })
  expect(polls).toBeLessThan(100)
  done = true
  await advance(30_001)
  expect(result.current).toMatchObject({
    pending: false,
    finished: true,
    sync: { last_job_id: 'run', last_result: { added: 241 } },
  })
  const atCompletion = polls
  await advance(60_000)
  expect(polls).toBe(atCompletion)
  unmount()
  const reopened = watch(respond, cache, 'source', null)
  expect(reopened.result.current.finished).toBe(false)
  expect(reopened.result.current.pending).toBe(false)
  reopened.unmount()
})

it('keeps the action pending through a temporary outage and releases a superseded result', async () => {
  let available = false
  const cache = new QueryClient()
  const { result, unmount } = watch((path) => {
    if (!available) return Response.json({ detail: 'unavailable' }, { status: 503 })
    if (path === '/api/jobs/run') return Response.json({ job: { id: 'run', status: 'done' } })
    return Response.json({ config: { sync: { last_job_id: 'later', last_result: { added: 99 } } } })
  }, cache)
  await advance(1)
  expect(result.current).toMatchObject({
    running: false,
    pending: true,
    expired: true,
    superseded: false,
  })
  available = true
  await advance(30_001)
  expect(result.current).toMatchObject({
    running: false,
    pending: false,
    finished: false,
    expired: false,
    superseded: true,
    sync: {},
  })
  expect(cache.getQueryData(['admin-source-connection', 'source'])).toMatchObject({
    config: { sync: { last_job_id: 'later', last_result: { added: 99 } } },
  })
  unmount()
  const reopened = watch(
    () => {
      throw new Error('The superseded job should be released')
    },
    cache,
    'source',
    null,
  )
  await advance(1)
  expect(reopened.result.current).toMatchObject({
    expired: false,
    pending: false,
    superseded: false,
  })
  reopened.unmount()
})
