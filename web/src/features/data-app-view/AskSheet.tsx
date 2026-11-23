import { ExternalLink, Plus, X } from 'lucide-react'
import { AppLink } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { AppAskThread } from './AppAskThread'
import type { AskChat } from './askHistory'
import type { ChatSession } from '../chat/useChatSession'

export interface AskSheetProps {
  brand: string
  session: ChatSession
  chatId: string | null
  chats: AskChat[]
  onSelect: (id: string | null) => void
  onClose: () => void
}

export function AskSheet({ brand, session, chatId, chats, onSelect, onClose }: AskSheetProps) {
  return (
    <section
      aria-label={`${brand} conversation`}
      className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col tw:border-t tw:bg-background tw:px-4"
    >
      <header className="tw:flex tw:shrink-0 tw:items-center tw:gap-2 tw:border-b tw:py-2">
        <select
          aria-label="Conversations about this app"
          value={chatId ?? ''}
          onChange={(event) => onSelect(event.target.value === '' ? null : event.target.value)}
          className="tw:min-w-0 tw:flex-1 tw:truncate tw:rounded-md tw:border tw:bg-background tw:px-2 tw:py-1 tw:text-sm"
        >
          {chatId === null && <option value="">New conversation</option>}
          {chats.map((chat) => (
            <option key={chat.id} value={chat.id}>
              {chat.title}
            </option>
          ))}
        </select>
        <IconButton label="New conversation" variant="invisible" size="icon-sm" onClick={() => onSelect(null)}>
          <Plus aria-hidden size={16} />
        </IconButton>
        {chatId && (
          <IconButton asChild label="Open in the full chat" variant="invisible" size="icon-sm">
            <AppLink href={`/chat?session=${encodeURIComponent(chatId)}`}>
              <ExternalLink aria-hidden size={16} />
            </AppLink>
          </IconButton>
        )}
        <IconButton label={`Close ${brand}`} variant="invisible" size="icon-sm" onClick={onClose}>
          <X aria-hidden size={16} />
        </IconButton>
      </header>
      <AppAskThread session={session} chatId={chatId} brand={brand} fullChatLink={false} />
    </section>
  )
}
