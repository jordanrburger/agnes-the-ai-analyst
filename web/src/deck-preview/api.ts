import type { createApiClient } from '../api/client'
import type { components } from '../api/schema'
import { currentBrand } from '../brand'

export type DeckPreview = components['schemas']['DeckPreviewResponse']
/** Injected, as the pilot page does, so tests can give it an absolute base URL. */
export type DeckApi = ReturnType<typeof createApiClient>

/** The deck's file is gone: its slide URLs no longer resolve either. */
export class DeckGoneError extends Error {}

export async function fetchDeck(
  api: DeckApi,
  chatId: string,
  path: string,
  key?: string,
  retry = false,
): Promise<DeckPreview> {
  const query: { path: string; key?: string; retry?: boolean } = { path }
  if (key) query.key = key
  if (retry) query.retry = true
  const { data, error, response } = await api.GET('/api/chat/sessions/{chat_id}/files/deck', {
    params: { path: { chat_id: chatId }, query },
  })
  if (error !== undefined || !response.ok || data === undefined) {
    if (response.status === 404) throw new DeckGoneError('This file is no longer in the session.')
    throw new Error(`${currentBrand().full} couldn't load the preview.`)
  }
  return data
}
