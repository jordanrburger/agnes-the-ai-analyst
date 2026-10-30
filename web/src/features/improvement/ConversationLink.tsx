import { AppLink } from '../../patterns'

const SOURCE_LABELS: Record<string, string> = {
  chat: 'Chat',
  analyst: 'Analyst session',
  memory_check: 'Memory check',
  memory_item: 'Item report',
  keboola_kai_memory: 'Kai note',
}

const humanizeSource = (source: string): string => {
  const words = source.replace(/_/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const conversationLabel = (source: string | null, threadId: string | null): string => {
  if (!source) return threadId ? 'Conversation' : ''
  return SOURCE_LABELS[source] ?? humanizeSource(source)
}

interface ConversationLinkProps {
  source: string | null
  threadId: string | null
  url: string | null | undefined
}

export const ConversationLink = ({ source, threadId, url }: ConversationLinkProps) => {
  if (source === 'promotion') return null
  const text = conversationLabel(source, threadId)
  return url ? <AppLink href={url}>{`Open ${text.toLowerCase()}`}</AppLink> : text
}
