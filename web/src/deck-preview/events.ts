export const FILE_PREVIEW = 'agnes:file-preview-open'

export type DeckRef = { path: string; name: string; version?: string }

export type DeckTarget = {
  chatId: string
  path: string
  name: string
  auto?: boolean
  version?: string
  decks?: DeckRef[]
  openId?: number
}

export function dismissalKey(target: DeckTarget): string {
  return JSON.stringify([target.chatId, target.path, target.version ?? null])
}

export function filesUrl(target: DeckTarget, verb: 'preview' | 'download'): string {
  return `/api/chat/sessions/${encodeURIComponent(target.chatId)}/files/${verb}?path=${encodeURIComponent(target.path)}`
}
