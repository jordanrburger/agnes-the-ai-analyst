import { REVEAL_HINTS_PREFIX, setRevealHintsOwner } from './revealHints'

const PREFIX = 'agnes.agentMainSessions:'

interface SessionRow {
  agent_id: string
  session_id?: string | null
}

const store = (): Storage | null => {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

export const readSessionHints = (owner: string): Record<string, string> => {
  try {
    const raw = store()?.getItem(PREFIX + owner)
    const parsed: unknown = raw ? JSON.parse(raw) : null
    if (!parsed || typeof parsed !== 'object') return {}
    return Object.fromEntries(
      Object.entries(parsed).filter(
        (entry): entry is [string, string] => typeof entry[1] === 'string',
      ),
    )
  } catch {
    return {}
  }
}

export const rememberSessionHints = (owner: string, rows: readonly SessionRow[]) => {
  const hints: Record<string, string> = {}
  for (const row of rows) if (row.session_id) hints[row.agent_id] = row.session_id
  try {
    store()?.setItem(PREFIX + owner, JSON.stringify(hints))
  } catch {
    return
  }
}

export const forgetSessionHints = (keepOwner?: string | null) => {
  setRevealHintsOwner(keepOwner)
  const storage = store()
  if (!storage) return
  try {
    const keys = Array.from({ length: storage.length }, (_, i) => storage.key(i))
    for (const prefix of [PREFIX, REVEAL_HINTS_PREFIX])
      for (const key of keys)
        if (key?.startsWith(prefix) && key !== prefix + (keepOwner ?? '')) storage.removeItem(key)
  } catch {
    return
  }
}
