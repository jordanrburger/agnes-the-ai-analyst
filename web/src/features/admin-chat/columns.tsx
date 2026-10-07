import { RowActions, type Column } from '../../patterns'
import type { ChatSession } from './types'

export const CHAT_SESSION_COLUMNS: Column<ChatSession>[] = [
  { id: 'id', header: 'ID', cell: (s) => s.id },
  { id: 'user', header: 'User', cell: (s) => s.user_email },
  { id: 'state', header: 'State', cell: (s) => s.state },
  { id: 'started', header: 'Started', cell: (s) => s.started_at },
  { id: 'last-activity', header: 'Last activity', cell: (s) => s.last_activity },
  { id: 'crashes', header: 'Crashes', cell: (s) => s.crash_count },
]

export function chatSessionRowActions(
  s: ChatSession,
  onTail: (s: ChatSession) => void,
  onKill: (s: ChatSession) => void,
) {
  return (
    <RowActions
      actions={[
        { label: 'Tail', onClick: () => onTail(s) },
        { label: 'Kill', tone: 'danger', onClick: () => onKill(s) },
      ]}
    />
  )
}
