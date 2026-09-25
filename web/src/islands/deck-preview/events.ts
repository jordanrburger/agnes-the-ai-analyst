/** The host contract with the Jinja chat page (ADR-FE-7 rule 2). chat.js
 *  dispatches OPEN / CLOSE; the rest are events the page already emits. */
export const OPEN = 'agnes:deck-preview-open'
export const CLOSE = 'agnes:deck-preview-close'
export const TURN_END = 'agnes:turn-end'
export const SESSION_OPEN = 'agnes:session-open'
export const SIDE_PANEL_OPEN = 'chat:side-panel-open'
export const TENANT = 'deck-preview'

export type DeckTarget = { chatId: string; path: string; name: string; auto?: boolean }

export function asDeckTarget(detail: unknown): DeckTarget | null {
  if (typeof detail !== 'object' || detail === null) return null
  const d = detail as Record<string, unknown>
  if (typeof d.chatId !== 'string' || typeof d.path !== 'string' || typeof d.name !== 'string')
    return null
  return { chatId: d.chatId, path: d.path, name: d.name, auto: d.auto === true }
}

export function filesUrl(target: DeckTarget, verb: 'preview' | 'download'): string {
  return `/api/chat/sessions/${encodeURIComponent(target.chatId)}/files/${verb}?path=${encodeURIComponent(target.path)}`
}
