import { momentText } from '../../../patterns/moment'
import type { ChannelMessage } from './channelApi'

export interface NewDivider {
  seqs: ReadonlySet<number>
  beforeSeq: number | null
  label: string
}

export const NEW_HIGHLIGHT_MS = 3000

export const newDividerOf = (
  messages: readonly ChannelMessage[],
  newFrom: number | null,
  viewerId: string | null,
  now: Date,
): NewDivider | null => {
  if (newFrom === null) return null
  const fresh = messages.filter(
    (m) =>
      m.seq > newFrom &&
      m.author_kind !== 'system' &&
      !(m.author_user_id && m.author_user_id === viewerId),
  )
  const first = fresh[0]
  if (!first) return null
  const loadedFrom = messages[0]?.seq ?? 0
  const boundaryLoaded = loadedFrom <= newFrom + 1
  const since = momentText(first.created_at, now, { withDay: true })
  const label = boundaryLoaded ? (since ? `New since ${since}` : 'New') : 'New · more unread above'
  return {
    seqs: new Set(fresh.map((m) => m.seq)),
    beforeSeq: boundaryLoaded ? first.seq : null,
    label,
  }
}
