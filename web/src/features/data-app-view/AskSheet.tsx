import { Plus, X } from 'lucide-react'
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
      className="tw:flex tw:min-h-0 tw:min-w-0 tw:flex-1 tw:flex-col tw:border-t tw:bg-background tw:px-4 tw:pb-0"
    >
      <header className="tw:flex tw:shrink-0 tw:items-center tw:gap-2 tw:border-b tw:py-2">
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
              className="tw:shrink-0 tw:rounded-full tw:border tw:bg-muted tw:px-3 tw:py-1 tw:text-sm"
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
              onClick={() => onSelect(chat.id)}
              className={`tw:max-w-48 tw:shrink-0 tw:truncate tw:rounded-full tw:border tw:px-3 tw:py-1 tw:text-sm ${
                chat.id === chatId ? 'tw:bg-muted tw:font-medium' : 'tw:text-muted-foreground'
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
      <AppAskThread session={session} chatId={chatId} brand={brand} fullChatLink={false} />
    </section>
  )
}
