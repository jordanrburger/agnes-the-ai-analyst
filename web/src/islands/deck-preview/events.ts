/** The host contract with the Jinja chat page (ADR-FE-7 rule 2). chat.js
 *  dispatches OPEN / CLOSE; the island answers with SHOWN and asks the page's
 *  file preview for a deck's text with FILE_PREVIEW; the rest are events the
 *  page already emits. The island never reaches into the page's globals or
 *  classes: what the page does about an event is the page's. */
export const OPEN = 'agnes:deck-preview-open'
export const CLOSE = 'agnes:deck-preview-close'
/** island → host: which deck the pane shows now (`{ chatId, path }`), or
 *  `null` once it closes, so the host can mark that deck's chip. */
export const SHOWN = 'agnes:deck-preview-shown'
/** host → island: the chat's decks changed (a turn wrote one), `{ chatId, decks }`. */
export const DECK_LIST = 'agnes:deck-list'
/** island → host: open this file in the page's file-preview modal
 *  (app/web/static/js/file_preview.js), detail = that modal's options. */
export const FILE_PREVIEW = 'agnes:file-preview-open'
export const TURN_END = 'agnes:turn-end'
export const SESSION_OPEN = 'agnes:session-open'
export const SIDE_PANEL_OPEN = 'chat:side-panel-open'
export const TENANT = 'deck-preview'

/** One deck the chat holds, as the host lists it for the pane's switcher. */
export type DeckRef = { path: string; name: string; version?: string }

export type DeckTarget = {
  chatId: string
  path: string
  name: string
  auto?: boolean
  /** The file's `modified_at` when the host knows it: a deck the user closed
   *  opens by itself again once the agent saves a new version of it. */
  version?: string
  /** Every deck in the chat, this one included, when the host knows them. */
  decks?: DeckRef[]
  /** Set by the island per OPEN event. Switching decks inside the pane keeps
   *  it, so a switch neither moves focus nor leaves the enlarged view. */
  openId?: number
}

function asDeckRefs(value: unknown): DeckRef[] | undefined {
  if (!Array.isArray(value)) return undefined
  return value
    .filter(
      (d): d is DeckRef =>
        typeof d === 'object' &&
        d !== null &&
        typeof (d as DeckRef).path === 'string' &&
        typeof (d as DeckRef).name === 'string',
    )
    .map((d) => ({
      path: d.path,
      name: d.name,
      version: typeof d.version === 'string' ? d.version : undefined,
    }))
}

export function asDeckList(detail: unknown): { chatId: string; decks: DeckRef[] } | null {
  if (typeof detail !== 'object' || detail === null) return null
  const d = detail as Record<string, unknown>
  const decks = asDeckRefs(d.decks)
  return typeof d.chatId === 'string' && decks ? { chatId: d.chatId, decks } : null
}

export function asDeckTarget(detail: unknown): DeckTarget | null {
  if (typeof detail !== 'object' || detail === null) return null
  const d = detail as Record<string, unknown>
  if (typeof d.chatId !== 'string' || typeof d.path !== 'string' || typeof d.name !== 'string')
    return null
  return {
    chatId: d.chatId,
    path: d.path,
    name: d.name,
    auto: d.auto === true,
    version: typeof d.version === 'string' ? d.version : undefined,
    decks: asDeckRefs(d.decks),
  }
}

/** What "the user closed this" remembers: one deck, at one version. Another
 *  deck, or a new save of this one, still opens by itself. */
export function dismissalKey(target: DeckTarget): string {
  return JSON.stringify([target.chatId, target.path, target.version ?? null])
}

export function filesUrl(target: DeckTarget, verb: 'preview' | 'download'): string {
  return `/api/chat/sessions/${encodeURIComponent(target.chatId)}/files/${verb}?path=${encodeURIComponent(target.path)}`
}
