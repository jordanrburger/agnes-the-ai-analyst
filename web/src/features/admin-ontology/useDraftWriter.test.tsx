import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { Draft, DraftUpdate, OntologyClient, OntologyData } from './api'
import { useDraftWriter } from './useDraftWriter'

const KEY = ['draft'] as const

function mountWriter(initial: Draft, client: OntologyClient) {
  const queryClient = new QueryClient()
  queryClient.setQueryData<OntologyData>(KEY, { draft: initial, collections: [], typeMap: null })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return renderHook(() => useDraftWriter(client, KEY), { wrapper })
}

it('builds each save on the answer of the one before it', async () => {
  let stored = { id: 'd1', questions: [] } as unknown as Draft
  const client = {
    update: async (_id: string, body: DraftUpdate) => {
      await Promise.resolve()
      stored = { ...stored, ...body } as Draft
      return stored
    },
  } as unknown as OntologyClient
  const { result } = mountWriter(stored, client)
  const add = (question: string) =>
    result.current.write((draft) => ({ questions: [...(draft.questions ?? []), question] }))

  await act(() => Promise.all([add('one'), add('two')]))

  expect(stored.questions).toEqual(['one', 'two'])
})

it('refreshes after a stale type edit so a retry includes restored types', async () => {
  const before = {
    id: 'd1',
    name: 'Testing',
    updated_at: '2026-01-01T10:00:00Z',
    node_types: { team: {} },
  } satisfies Draft
  const latest = {
    ...before,
    updated_at: '2026-01-01T10:01:00Z',
    node_types: { team: {}, platform: {} },
  }
  const update = vi
    .fn()
    .mockRejectedValueOnce(new ApiError('The draft changed.', 409))
    .mockResolvedValueOnce(latest)
  const client = {
    getDraft: vi.fn().mockResolvedValue(latest),
    update,
  } as unknown as OntologyClient
  const { result } = mountWriter(before, client)
  const edit = (draft: Draft) => ({
    node_types: { ...draft.node_types, team: { description: 'Edited' } },
  })

  await act(async () => {
    await expect(result.current.write(edit)).rejects.toThrow('The draft changed.')
  })
  await act(() => result.current.write(edit))

  expect(update.mock.calls[0]?.[1]).toEqual({
    ...edit(before),
    expected_updated_at: before.updated_at,
  })
  expect(update.mock.calls[1]?.[1]).toEqual({
    ...edit(latest),
    expected_updated_at: latest.updated_at,
  })
})
