import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type Learned = components['schemas']['BrainLearnedOut']
export type LearnedEvent = components['schemas']['BrainLearnedEventOut']
export type Contradiction = components['schemas']['BrainLearnedContradictionOut']
export type EventKind = LearnedEvent['kind']

export const LEARNED_QUERY_KEY = ['brain-learned'] as const

export const brainLearnedApi = (api: ApiClient) => ({
  learned: (days: number): Promise<Learned> =>
    unwrap(api.GET('/api/brain-pages/learned', { params: { query: { days } } })),
  undo: (itemId: string, revision: number | null | undefined) =>
    unwrap(
      api.POST('/api/memory/items/{item_id}/retire', {
        params: { path: { item_id: itemId } },
        body: { note: 'Undone on What the Brain learned', expected_revision: revision ?? null },
      }),
    ),
})
