export interface AskChat {
  id: string
  title: string
  agentId?: string | null
  when?: string | null
}

const MAX_TITLE = 60
export const ASK_TABS = 20

interface SavedRow {
  id: string
  title?: string | null
  agent_id?: string | null
  last_message_at?: string | null
}

const CONTEXT_PREFIX =
  /^About the [a-z]+ “(.*?)”(?: \((?:[a-z_]+ id: [^)]*\)|[a-z_]*(?: i(?:d(?::[^)…]*)?)?)?(?:…|$))|…|$)\s*/
const CUT_CONTEXT = /^About the [a-z]+ “([^”]*)$/

function titleOf(text: string | null | undefined): string {
  const squeezed = (text ?? '').trim().replace(/\s+/g, ' ')
  const named = CONTEXT_PREFIX.exec(squeezed)?.[1] ?? CUT_CONTEXT.exec(squeezed)?.[1]
  const place = named?.split(' — ').pop()?.trim()
  const plain = CUT_CONTEXT.test(squeezed)
    ? ''
    : squeezed.replace(CONTEXT_PREFIX, '').replace(/^…\s*/, '')
  return (plain || (place ? `Question about ${place}` : '')).slice(0, MAX_TITLE) || 'Question'
}

export function askChatList(
  saved: SavedRow[] | undefined,
  seen: AskChat[],
  hidden: ReadonlySet<string>,
): AskChat[] {
  const rows: AskChat[] = (saved ?? []).slice(0, ASK_TABS).map((row) => ({
    id: row.id,
    title: titleOf(row.title),
    agentId: row.agent_id ?? null,
    ...(row.last_message_at ? { when: row.last_message_at } : {}),
  }))
  const unsaved = seen
    .filter((chat) => !rows.some((row) => row.id === chat.id))
    .map((chat) => ({ ...chat, title: titleOf(chat.title) }))
  return [...unsaved, ...rows].filter((row) => !hidden.has(row.id))
}

export function hasOlderAskChats(saved: SavedRow[] | undefined): boolean {
  return (saved?.length ?? 0) > ASK_TABS
}
