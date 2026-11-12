import { useEffect, useRef } from 'react'
import { mainUnread, type ConversationActivity } from './activity'

interface Seen {
  agentId: string
  seq: number
}

export function useReadOnOpen(
  openId: string | undefined,
  conversation: ConversationActivity | undefined,
  markRead: (agentId: string) => Promise<void>,
) {
  const seen = useRef<Seen | null>(null)
  const seq = conversation?.agent_post_seq ?? 0
  const unread = mainUnread(conversation)
  const known = conversation !== undefined
  useEffect(() => {
    if (!openId || !known) {
      if (!openId) seen.current = null
      return
    }
    const prev = seen.current
    if (prev?.agentId === openId && seq <= prev.seq) return
    seen.current = { agentId: openId, seq }
    if (unread) markRead(openId).catch(() => undefined)
  }, [openId, known, seq, unread, markRead])
}
