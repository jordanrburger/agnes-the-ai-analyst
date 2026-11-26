import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import type { Draft, DraftUpdate, OntologyClient, OntologyData } from './api'
import { useDraftWriter } from './useDraftWriter'

const KEY = ['draft'] as const

it('builds each save on the answer of the one before it', async () => {
  let stored = { id: 'd1', questions: [] } as unknown as Draft
  const client = {
    update: async (_id: string, body: DraftUpdate) => {
      await Promise.resolve()
      stored = { ...stored, ...body } as Draft
      return stored
    },
  } as unknown as OntologyClient
  const queryClient = new QueryClient()
  queryClient.setQueryData<OntologyData>(KEY, { draft: stored, collections: [], typeMap: null })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(() => useDraftWriter(client, KEY), { wrapper })
  const add = (question: string) =>
    result.current.write((draft) => ({ questions: [...(draft.questions ?? []), question] }))

  await act(() => Promise.all([add('one'), add('two')]))

  expect(stored.questions).toEqual(['one', 'two'])
})
