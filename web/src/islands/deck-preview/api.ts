import type { createApiClient } from '../../api/client'
import type { components } from '../../api/schema'

export type DeckPreview = components['schemas']['DeckPreviewResponse']
/** Injected, as the pilot page does, so tests can give it an absolute base URL. */
export type DeckApi = ReturnType<typeof createApiClient>

export async function fetchDeck(
  api: DeckApi,
  chatId: string,
  path: string,
  key?: string,
): Promise<DeckPreview> {
  const { data, error, response } = await api.GET('/api/chat/sessions/{chat_id}/files/deck', {
    params: { path: { chat_id: chatId }, query: key ? { path, key } : { path } },
  })
  if (error !== undefined || !response.ok || data === undefined) {
    throw new Error(
      response.status === 404
        ? 'This file is no longer in the session.'
        : `Deck preview failed (${response.status}).`,
    )
  }
  return data
}
