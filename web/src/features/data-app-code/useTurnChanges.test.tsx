import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { useTurnChanges } from './useTurnChanges'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })

const START = 'a'.repeat(40)
const END = 'b'.repeat(40)
const LATER = 'c'.repeat(40)

const change = (path: string) => ({
  path,
  status: 'M',
  added: 1,
  removed: 0,
  binary: false,
  old_path: null,
  authors: ['Agnes'],
  agent: true,
})

function stub(heads: string[], afterEnd: string[]) {
  const commits: FormData[] = []
  const queue = [...heads]
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const href = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    const url = new URL(href, 'http://localhost')
    if (url.pathname.endsWith('/code/tree'))
      return json({
        ref: 'draft',
        sha: queue.length > 1 ? queue.shift() : queue[0],
        base_sha: 'b1',
        truncated: false,
        limits: {},
        entries: [],
      })
    if (url.pathname.endsWith('/code/changes')) {
      const base = url.searchParams.get('base')
      const files = base === START ? ['src/a.js', 'src/b.js'] : afterEnd
      return json({
        base_sha: base,
        head_sha: url.searchParams.get('head'),
        files: files.map(change),
        commits: [],
        undeployed_main: [],
        behind: null,
      })
    }
    if (url.pathname.endsWith('/code/commit')) {
      commits.push(init?.body as FormData)
      return json({ sha: 'd'.repeat(40), reload: 'none' })
    }
    return json({}, 404)
  })
  return commits
}

function setup(turnInFlight: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return renderHook(
    ({ busy }) =>
      useTurnChanges({
        api: createApiClient('csrf', 'http://localhost'),
        slug: 'demo--zs',
        turnInFlight: busy,
      }),
    { wrapper, initialProps: { busy: turnInFlight } },
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useTurnChanges', () => {
  it('records the heads around a turn and lists the changed files', async () => {
    stub([START, END], [])
    const t = setup(false)
    t.rerender({ busy: true })
    t.rerender({ busy: false })
    await waitFor(() => expect(t.result.current.last).not.toBeNull())
    expect(t.result.current.last?.start).toBe(START)
    expect(t.result.current.last?.end).toBe(END)
    expect(t.result.current.last?.files.map((f) => f.path)).toEqual(['src/a.js', 'src/b.js'])
  })

  it('undo restores the files with one commit and skips one changed later', async () => {
    const commits = stub([START, END, LATER], ['src/b.js'])
    const t = setup(false)
    t.rerender({ busy: true })
    t.rerender({ busy: false })
    await waitFor(() => expect(t.result.current.last).not.toBeNull())
    let result: { restored: string[]; skipped: string[] } | undefined
    await act(async () => {
      result = await t.result.current.undo()
    })
    expect(result).toEqual({ restored: ['src/a.js'], skipped: ['src/b.js'] })
    expect(commits).toHaveLength(1)
    const manifest = JSON.parse(String(commits[0]?.get('manifest')))
    expect(manifest.base).toBe(LATER)
    expect(manifest.ops).toEqual([{ op: 'restore', path: 'src/a.js', from: START }])
    await waitFor(() => expect(t.result.current.kept).toEqual(['src/b.js']))
    expect(t.result.current.last).toBeNull()
  })
})
