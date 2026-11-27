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

it('resumes a first sync after two hours away and reports the result for its job', async () => {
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
  await advance(2 * 60 * 60_000)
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
    if (path === '/api/jobs/run')
      return Response.json({
        job: { id: 'run', status: 'done', finished_at: '2026-11-27T10:20:00.000400+00:00' },
      })
    return Response.json({
      config: {
        sync: {
          last_job_id: 'later',
          last_run_at: '2026-11-27T10:20:00.001100+00:00',
          last_result: { added: 99 },
        },
      },
    })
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
    unrecorded: false,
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

it.each(['2026-11-27T09:00:00+00:00', '2026-11-27T10:20:00.000300+00:00'])(
  'does not attribute the previous saved result to a locked sync (%s)',
  async (lastRunAt) => {
    const { result, unmount } = watch((path) => {
      if (path === '/api/jobs/run')
        return Response.json({
          job: {
            id: 'run',
            status: 'done',
            finished_at: '2026-11-27T10:20:00.000400+00:00',
            payload: {
              connection_id: 'source',
              result: {
                connections: 1,
                added: 0,
                updated: 0,
                unchanged: 0,
                deleted: 0,
                failed: 0,
                deferred: 0,
                errors: [{ slug: 'source', error: 'the connection is being synced or edited' }],
              },
            },
          },
        })
      return Response.json({
        config: {
          sync: { last_job_id: 'earlier', last_run_at: lastRunAt, last_result: { added: 99 } },
        },
      })
    })
    await advance(1)
    expect(result.current).toMatchObject({
      finished: false,
      pending: false,
      expired: false,
      unrecorded: true,
      superseded: false,
      sync: {},
    })
    unmount()
  },
)
