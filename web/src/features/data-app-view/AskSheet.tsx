import { MessageSquare, Plus, X } from 'lucide-react'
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
  onForget: (id: string) => void
  onClose: () => void
  share: number
  footer: ReactNode
}

export function AskSheet({ brand, session, chatId, chats, onSelect, onForget, onClose, share, footer }: AskSheetProps) {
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
          className="tw:flex tw:min-w-0 tw:flex-1 tw:gap-1.5 tw:overflow-x-auto tw:py-1.5 tw:pr-1"
        >
          {chatId === null && (
            <span
              role="tab"
              aria-selected
              aria-label="New conversation"
              title="New conversation"
              className="tw:inline-flex tw:size-7 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-md tw:bg-muted"
            >
              <MessageSquare aria-hidden size={14} />
            </span>
          )}
          {chats.map((chat) => (
            <span key={chat.id} className="tw:group tw:relative tw:inline-flex tw:shrink-0">
              <button
                type="button"
                role="tab"
                aria-selected={chat.id === chatId}
                aria-label={chat.title}
                title={chat.title}
                onClick={() => onSelect(chat.id, chat.agentId)}
                className={`tw:inline-flex tw:size-7 tw:items-center tw:justify-center tw:rounded-md tw:border-0 ${
                  chat.id === chatId
                    ? 'tw:bg-muted tw:text-foreground'
                    : 'tw:bg-transparent tw:text-muted-foreground hover:tw:bg-muted'
                }`}
              >
                <MessageSquare aria-hidden size={14} />
              </button>
              <button
                type="button"
                aria-label={`Forget ${chat.title}`}
                title="Forget conversation"
                onClick={() => onForget(chat.id)}
                className="tw:absolute tw:-right-1 tw:-top-1 tw:inline-flex tw:size-4 tw:items-center tw:justify-center tw:rounded-full tw:border-0 tw:bg-background tw:p-0 tw:text-muted-foreground tw:opacity-0 tw:shadow-sm focus-visible:tw:opacity-100 tw:group-hover:tw:opacity-100 tw:group-focus-within:tw:opacity-100"
              >
                <X aria-hidden size={10} />
              </button>
            </span>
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
