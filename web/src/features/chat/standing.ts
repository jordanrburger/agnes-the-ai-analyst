import type { JsonValue } from '../../api/chatFrames'
import type { ChatMessage, TranscriptItem } from './model'

export type StandingAction = 'add' | 'update' | 'remove'

export interface StandingEvent {
  instructionId: string
  revisionId: string
  messageId: string
  action: StandingAction
  text: string
  undone: boolean
  undoable: boolean
}

export const STANDING_LABEL: Readonly<Record<StandingAction, string>> = {
  add: 'Remembered: ',
  update: 'Updated: ',
  remove: 'Removed: ',
}

const FAILURES: Readonly<Record<string, string>> = {
  instruction_empty: 'Write the instruction first.',
  instruction_too_long: 'That instruction is too long. Shorten it.',
  instructions_too_long:
    'Your instructions for this agent are as long as they can be. Shorten or remove one first.',
  instruction_not_found: 'That instruction no longer exists.',
  revision_not_found: 'That change could not be found.',
  undo_superseded: 'It changed again since, so it was left as it is.',
  revision_superseded: 'It changed again since, so it was left as it is.',
  invalid_source: 'That change could not be tied to this message.',
  already_undone: 'That change was already undone.',
  standing_instructions_disabled: 'Standing instructions are switched off.',
}

export const standingFailure = (code: string) =>
  FAILURES[code] ?? 'Something went wrong. Try again.'

const STANDING_TOOL = 'remember_standing_instruction'

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const asAction = (value: JsonValue | undefined): StandingAction | null =>
  value === 'add' || value === 'update' || value === 'remove' ? value : null

const unwrap = (result: JsonValue | undefined): JsonValue | undefined => {
  if (!isRecord(result) || !Array.isArray(result.content)) return result
  const text = result.content
    .flatMap((c) => (isRecord(c) && typeof c.text === 'string' ? [c.text] : []))
    .join('')
  try {
    const parsed: JsonValue = JSON.parse(text)
    return parsed
  } catch {
    return result
  }
}

const liveEvents = (message: ChatMessage): StandingEvent[] =>
  message.parts.flatMap((part) => {
    if (part.type !== 'tool' || part.state !== 'output-available') return []
    if ((part.tool.split('__').pop() ?? part.tool) !== STANDING_TOOL) return []
    const result = unwrap(part.result)
    const changes = isRecord(result) && Array.isArray(result.changes) ? result.changes : []
    return changes.flatMap((change) => {
      if (!isRecord(change) || change.status !== 'applied') return []
      const action = asAction(change.action)
      const {
        instruction_id: instructionId,
        revision_id: revisionId,
        message_id: messageId,
      } = change
      if (
        !action ||
        typeof instructionId !== 'string' ||
        typeof revisionId !== 'string' ||
        typeof messageId !== 'string'
      )
        return []
      return [
        {
          instructionId,
          revisionId,
          messageId,
          action,
          text: typeof change.text === 'string' ? change.text : '',
          undone: false,
          undoable: true,
        },
      ]
    })
  })

const storedEvents = (message: ChatMessage): StandingEvent[] =>
  (message.standing ?? []).map((e) => ({ ...e, messageId: message.persistedId ?? message.id }))

export const standingByMessage = (
  items: readonly TranscriptItem[],
  live: readonly StandingEvent[],
): ReadonlyMap<string, StandingEvent[]> => {
  const byMessage = new Map<string, StandingEvent[]>()
  const seen = new Set<string>()
  const latest = new Map<string, string>()
  const all = [
    ...items.flatMap((item) =>
      item.kind !== 'message'
        ? []
        : item.message.role === 'user'
          ? storedEvents(item.message)
          : liveEvents(item.message),
    ),
    ...live,
  ]
  {
    for (const event of all) {
      if (seen.has(event.revisionId)) continue
      seen.add(event.revisionId)
      latest.set(event.instructionId, event.revisionId)
      byMessage.set(event.messageId, [...(byMessage.get(event.messageId) ?? []), event])
    }
  }
  for (const [key, events] of byMessage) {
    byMessage.set(
      key,
      events.map((e) => ({
        ...e,
        undoable: e.undoable && latest.get(e.instructionId) === e.revisionId,
      })),
    )
  }
  return byMessage
}
