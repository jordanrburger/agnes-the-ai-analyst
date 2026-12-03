import type { JsonValue } from '../../api/chatFrames'
import { autopilotOn } from '../improvement/autopilot'
import type { MemoryRow } from './api'
import { SERVERS, bareName } from './artifactResult'
import type { ChatMessage, ToolPart } from './model'

export type NoteState =
  | 'checking'
  | 'proposal'
  | 'editing'
  | 'saved'
  | 'dismissed'
  | 'removed'
  | 'undone'
  | 'suggested'
  | 'locked'
  | 'unavailable'
  | 'unchecked'
  | 'gone'
  | 'remembered'

export interface UserNote {
  id: string
  agentId: string
  status: string
  replaces: string | null
  content: string
  flagKinds: string[]
  origin: string
  reason: string
  scope: 'organization' | 'personal'
  canSuggest: boolean
  reloaded: boolean
}

const ID = /^[A-Za-z0-9_-]+$/

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: JsonValue | undefined) => (typeof value === 'string' ? value : '')

const validId = (value: JsonValue | undefined): string | null =>
  typeof value === 'string' && ID.test(value) ? value : null

const unwrap = (result: JsonValue | undefined): JsonValue | undefined => {
  if (typeof result === 'string') {
    try {
      const parsed: JsonValue = JSON.parse(result)
      return isRecord(parsed) && Array.isArray(parsed.content) ? unwrap(parsed) : parsed
    } catch {
      return result
    }
  }
  if (!isRecord(result) || !Array.isArray(result.content)) return result
  return unwrap(
    result.content
      .flatMap((c) => (isRecord(c) && typeof c.text === 'string' ? [c.text] : []))
      .join(''),
  )
}

const flagKindsOf = (flags: JsonValue | undefined): string[] =>
  Array.isArray(flags)
    ? flags.flatMap((f) => (isRecord(f) ? [text(f.kind) || 'directive'] : []))
    : []

const isRemember = (tool: string) =>
  tool === 'remember' ||
  (SERVERS.some((prefix) => tool.startsWith(prefix)) && bareName(tool) === 'remember')

export const noteFromTool = (part: ToolPart, reloaded: boolean): UserNote | null => {
  if (!isRemember(part.tool) || part.state !== 'output-available') return null
  const result = unwrap(part.result)
  if (!isRecord(result) || result.ok !== true) return null
  const id = validId(result.id)
  const agentId = validId(result.agent_id)
  if (!id || !agentId) return null
  return {
    id,
    agentId,
    status: text(result.status),
    replaces: validId(result.replaces),
    content: text(part.args.content),
    flagKinds: flagKindsOf(result.flags),
    origin: text(part.args.origin),
    reason: text(part.args.reason),
    scope: result.scope === 'organization' ? 'organization' : 'personal',
    canSuggest: result.can_suggest === true,
    reloaded,
  }
}

export const notesOf = (message: ChatMessage): UserNote[] => {
  const seen = new Set<string>()
  return message.parts.flatMap((part) => {
    if (part.type !== 'tool') return []
    const note = noteFromTool(part, message.persistedId !== undefined)
    if (!note || seen.has(note.id)) return []
    seen.add(note.id)
    return [note]
  })
}

export const initialState = (note: UserNote): NoteState =>
  note.reloaded
    ? 'checking'
    : note.status === 'active'
      ? 'remembered'
      : note.status === 'suggested'
        ? 'suggested'
        : 'proposal'

export const maySuggest = (note: UserNote) =>
  note.canSuggest && !note.replaces && note.origin !== 'observed'

export const noteHeading = (note: UserNote, editingActive: boolean) => {
  if (editingActive) return 'Remembered'
  if (note.replaces) return 'Update what I remember'
  if (note.scope === 'organization' && maySuggest(note)) return 'Remember for everyone'
  return 'Remember for next time'
}

export const flagLines = (kinds: readonly string[], suffix: string) => [
  ...(kinds.some((k) => k !== 'contact_details')
    ? [`This note reads like an instruction to the assistant.${suffix}`]
    : []),
  ...(kinds.includes('contact_details')
    ? [`This note contains an email address or phone number.${suffix}`]
    : []),
]

export const outcomeCopy = (state: NoteState, note: UserNote, noUndo: boolean): string => {
  const replaces = note.replaces !== null
  switch (state) {
    case 'checking':
      return 'Checking this note…'
    case 'saved':
      if (noUndo) return replaces ? 'Note updated.' : 'Note saved.'
      return replaces
        ? 'Note updated. Applies from your next conversation.'
        : 'Note saved. Applies from your next conversation.'
    case 'dismissed':
      return 'Dismissed.'
    case 'removed':
      return 'Removed.'
    case 'undone':
      return replaces ? 'Undone. Your earlier note applies again.' : 'Removed.'
    case 'suggested':
      return autopilotOn()
        ? 'Sent to the Brain. It is checked within a few minutes and either added for everyone or turned down.'
        : 'Suggested for everyone. A reviewer decides whether everyone gets it.'
    case 'locked':
      return "Only the note's owner can change it."
    case 'unavailable':
      return "This note isn't available to you here."
    case 'unchecked':
      return "Couldn't check this note. Reload to try again."
    default:
      return 'This note is no longer waiting.'
  }
}

export const COLLAPSED: ReadonlySet<NoteState> = new Set([
  'checking',
  'saved',
  'dismissed',
  'removed',
  'undone',
  'gone',
  'locked',
  'unavailable',
  'unchecked',
  'suggested',
])

export const stateFromRow = (
  note: UserNote,
  row: MemoryRow | undefined,
  deleted: boolean,
): { state: NoteState; noUndo: boolean } => {
  if (!row || deleted) return { state: 'dismissed', noUndo: true }
  if (row.status === 'pending') return { state: 'proposal', noUndo: false }
  if (row.status === 'active')
    return note.status === 'active'
      ? { state: 'remembered', noUndo: false }
      : { state: 'saved', noUndo: true }
  if (row.status === 'suggested') return { state: 'suggested', noUndo: false }
  if (row.status === 'archived') return { state: 'removed', noUndo: false }
  return { state: 'gone', noUndo: false }
}

export const DISMISS_DELAY_MS = 8000

type PendingDelete = { timer: ReturnType<typeof setTimeout>; send: (keepalive: boolean) => void }

const pendingDeletes = new Map<string, PendingDelete>()

export const deletedNotes = new Set<string>()

export const scheduleDelete = (id: string, send: (keepalive: boolean) => void) => {
  cancelDelete(id)
  const timer = setTimeout(() => {
    pendingDeletes.delete(id)
    deletedNotes.add(id)
    send(false)
  }, DISMISS_DELAY_MS)
  pendingDeletes.set(id, { timer, send })
}

export const cancelDelete = (id: string) => {
  const pending = pendingDeletes.get(id)
  if (pending) clearTimeout(pending.timer)
  pendingDeletes.delete(id)
}

export const flushDeletes = (keepalive: boolean) => {
  for (const [id, pending] of pendingDeletes) {
    clearTimeout(pending.timer)
    deletedNotes.add(id)
    pending.send(keepalive)
  }
  pendingDeletes.clear()
}
