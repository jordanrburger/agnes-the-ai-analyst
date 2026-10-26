import type {
  ChannelMessage,
  ChannelThread,
  ChannelTurn,
  MessagePage,
  ThreadState,
} from './channelApi'

export const PAGE = 100
export const FETCH_LIMIT = 200

export interface Feed {
  messages: ChannelMessage[]
  fetchedTo: number
  readSeq: number
  closed: boolean
  turn: ChannelTurn | null
}

export const initialFeed = (thread: ChannelThread): Feed => ({
  messages: [],
  fetchedTo: Math.max(0, thread.message_count - PAGE),
  readSeq: thread.read_seq,
  closed: Boolean(thread.closed_at),
  turn: null,
})

export const mergeMessages = (
  existing: readonly ChannelMessage[],
  incoming: readonly ChannelMessage[],
): ChannelMessage[] => {
  const known = new Set(existing.map((m) => m.seq))
  const fresh = incoming.filter((m) => !known.has(m.seq))
  if (fresh.length === 0) return [...existing]
  return [...existing, ...fresh].sort((a, b) => a.seq - b.seq)
}

const advanced = (fetchedTo: number, page: MessagePage): number => {
  const top = page.data.reduce((acc, row) => Math.max(acc, row.seq), fetchedTo)
  return page.has_more ? top : Math.max(top, page.last_seq)
}

export const applyPage = (feed: Feed, page: MessagePage): Feed => ({
  messages: mergeMessages(feed.messages, page.data),
  fetchedTo: advanced(feed.fetchedTo, page),
  readSeq: Math.max(feed.readSeq, page.read_seq),
  closed: page.thread_closed,
  turn: page.turn && page.turn.status === 'running' ? page.turn : null,
})

export const prependEarlier = (feed: Feed, page: MessagePage): Feed => ({
  ...feed,
  messages: mergeMessages(feed.messages, page.data),
})

export const turnKey = (turn: { id: string; status: string } | null | undefined): string =>
  turn ? `${turn.id}:${turn.status}` : ''

export const stateMoved = (feed: Feed, state: ThreadState): boolean =>
  state.last_seq > feed.fetchedTo ||
  state.thread_closed !== feed.closed ||
  turnKey(state.turn) !== turnKey(feed.turn)

export const applyIdleState = (feed: Feed, state: ThreadState): Feed =>
  state.read_seq > feed.readSeq ? { ...feed, readSeq: state.read_seq } : feed

export const firstSeqOf = (feed: Feed): number => feed.messages[0]?.seq ?? 0

export const markTarget = (feed: Feed, seenTo: number): number => {
  const first = firstSeqOf(feed)
  if (feed.messages.length === 0 || first > feed.readSeq + 1) return 0
  const seqs = new Set(feed.messages.map((m) => m.seq))
  let contiguous = first
  while (seqs.has(contiguous + 1)) contiguous += 1
  return Math.min(contiguous, seenTo)
}

export const unreadAbove = (feed: Feed): number => {
  const first = firstSeqOf(feed)
  return feed.readSeq + 1 < first ? first - 1 - feed.readSeq : 0
}

export const earlierLabel = (feed: Feed): string | null => {
  if (feed.messages.length === 0 || firstSeqOf(feed) <= 1) return null
  const gap = unreadAbove(feed)
  return gap > 0 ? `Load earlier messages (${gap} unread above)` : 'Load earlier messages'
}
