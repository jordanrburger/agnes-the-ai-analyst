import { formatRelative } from '../../patterns/timeFormat'
export type DraftKind = 'skill' | 'plugin'

export const DRAFT_KINDS: readonly DraftKind[] = ['skill', 'plugin']

export const DRAFT_LABELS: Record<DraftKind, string> = {
  skill: 'Skill',
  plugin: 'Plugin',
}

export interface Draft {
  kind: DraftKind
  name: string
  savedAt: string | null
}

const draftKey = (userId: string) => `agnes_builder_draft_v1_${userId}`
const legacyKey = (userId: string) => `agnes_skill_draft_v1_${userId}`

function browserStorage(): Storage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

function readJson(storage: Storage, key: string): unknown {
  try {
    const raw = storage.getItem(key)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

function readMap(userId: string, storage: Storage): Record<string, unknown> {
  const current = readJson(storage, draftKey(userId))
  if (isRecord(current) && Object.keys(current).length > 0) return current
  const legacy = readJson(storage, legacyKey(userId))
  return legacy ? { skill: legacy } : {}
}

export function readDrafts(userId: string, storage: Storage | null = browserStorage()): Draft[] {
  if (!userId || !storage) return []
  const map = readMap(userId, storage)
  return DRAFT_KINDS.flatMap((kind) => {
    const draft = map[kind]
    if (!draft) return []
    const fields = isRecord(draft) ? draft : {}
    return [
      {
        kind,
        name: typeof fields.name === 'string' ? fields.name.trim() : '',
        savedAt: typeof fields.saved_at === 'string' ? fields.saved_at : null,
      },
    ]
  })
}

export function discardDraft(
  userId: string,
  kind: DraftKind,
  storage: Storage | null = browserStorage(),
): void {
  if (!storage) return
  const map = readMap(userId, storage)
  delete map[kind]
  const empty = Object.keys(map).length === 0
  try {
    if (empty) storage.removeItem(draftKey(userId))
    else storage.setItem(draftKey(userId), JSON.stringify(map))
    if (kind === 'skill' || empty) storage.removeItem(legacyKey(userId))
  } catch {
    return
  }
}

export function savedWhen(iso: string | null, now: number = Date.now()): string {
  return (iso && formatRelative(iso, new Date(now))) || 'recently'
}
