import { Plus, X } from 'lucide-react'
import { IconButton } from '../../patterns/IconButton'
import { AppAskThread } from './AppAskThread'
import type { AskChat } from './askHistory'
import type { ChatSession } from '../chat/useChatSession'
import type { ReactNode } from 'react'

export interface AskSheetProps {
  brand: string
  session: ChatSession
  chatId: string | null
  chats: AskChat[]
  onSelect: (id: string | null, agentId?: string | null) => void
  onClose: () => void
  share: number
  footer: ReactNode
}

export function AskSheet({ brand, session, chatId, chats, onSelect, onClose, share, footer }: AskSheetProps) {
  return (
    <section
      aria-label={`${brand} conversation`}
      className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-col tw:bg-background tw:px-3"
      style={{ flex: `${share} 1 0%` }}
    >
      <header className="tw:flex tw:shrink-0 tw:items-center tw:gap-2 tw:py-2">
        <div
          role="tablist"
          aria-label="Conversations about this app"
          className="tw:flex tw:min-w-0 tw:flex-1 tw:gap-1 tw:overflow-x-auto"
        >
          {chatId === null && (
            <button
              type="button"
              role="tab"
              aria-selected
              className="tw:shrink-0 tw:rounded-md tw:border-0 tw:bg-muted tw:px-3 tw:py-1 tw:text-sm tw:font-medium"
            >
              New conversation
            </button>
          )}
          {chats.map((chat) => (
            <button
              key={chat.id}
              type="button"
              role="tab"
              aria-selected={chat.id === chatId}
              title={chat.title}
              onClick={() => onSelect(chat.id, chat.agentId)}
              className={`tw:max-w-48 tw:shrink-0 tw:truncate tw:rounded-md tw:border-0 tw:px-3 tw:py-1 tw:text-sm ${
                chat.id === chatId
                  ? 'tw:bg-muted tw:font-medium'
                  : 'tw:bg-transparent tw:text-muted-foreground hover:tw:bg-muted'
              }`}
            >
              {chat.title}
            </button>
          ))}
        </div>
        <IconButton label="New conversation" variant="invisible" size="icon-sm" onClick={() => onSelect(null)}>
          <Plus aria-hidden size={16} />
        </IconButton>
        <IconButton label={`Close ${brand}`} variant="invisible" size="icon-sm" onClick={onClose}>
          <X aria-hidden size={16} />
        </IconButton>
      </header>
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col">
        <AppAskThread session={session} chatId={chatId} brand={brand} fullChatLink={false} />
      </div>
      {footer}
    </section>
  )
}
