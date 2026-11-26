export interface AskChat {
  id: string
  title: string
  agentId?: string | null
}

const MAX_TITLE = 60

interface SavedRow {
  id: string
  title?: string | null
  agent_id?: string | null
}

const CONTEXT_PREFIX = /^About the [a-z]+ “(.*?)”(?: \([a-z_]*(?: id:?[^)]*)?\)?|…|$)\s*/

function titleOf(text: string | null | undefined): string {
  const squeezed = (text ?? '').trim().replace(/\s+/g, ' ')
  const place = CONTEXT_PREFIX.exec(squeezed)?.[1]?.split(' — ').pop()?.trim()
  const plain = squeezed.replace(CONTEXT_PREFIX, '').replace(/^…\s*/, '')
  return (plain || (place ? `Question about ${place}` : '')).slice(0, MAX_TITLE) || 'Question'
}

export function askChatList(
  saved: SavedRow[] | undefined,
  seen: AskChat[],
  hidden: ReadonlySet<string>,
): AskChat[] {
  const rows: AskChat[] = (saved ?? []).map((row) => ({
    id: row.id,
    title: titleOf(row.title),
    agentId: row.agent_id ?? null,
  }))
  const unsaved = seen
    .filter((chat) => !rows.some((row) => row.id === chat.id))
    .map((chat) => ({ ...chat, title: titleOf(chat.title) }))
  return [...unsaved, ...rows].filter((row) => !hidden.has(row.id))
}
