import { MessageSquare, Plus, Trash2, X } from 'lucide-react'
import { IconButton } from '../../patterns/IconButton'
import { AppAskThread } from './AppAskThread'
import type { AskChat } from './askHistory'
import type { ChatApi } from '../chat/api'
import type { ChatSession } from '../chat/useChatSession'
import { useState, type ReactNode } from 'react'

export interface AskSheetProps {
  brand: string
  session: ChatSession
  client: ChatApi
  chatId: string | null
  chats: AskChat[]
  onSelect: (id: string | null, agentId?: string | null) => void
  onForget: (id: string) => void
  onClose: () => void
  share: number
  footer: ReactNode
}

export function AskSheet({
  brand,
  session,
  client,
  chatId,
  chats,
  onSelect,
  onForget,
  onClose,
  share,
  footer,
}: AskSheetProps) {
  const [near, setNear] = useState<string | null>(null)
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
              className="tw:inline-flex tw:h-7 tw:w-7 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-md tw:bg-primary/10 tw:text-primary"
            >
              <MessageSquare aria-hidden size={14} />
            </span>
          )}
          {chats.map((chat) => (
            <span
              key={chat.id}
              className="tw:inline-flex tw:shrink-0 tw:items-center"
              onMouseEnter={() => setNear(chat.id)}
              onMouseLeave={() => setNear((current) => (current === chat.id ? null : current))}
              onFocus={() => setNear(chat.id)}
              onBlur={() => setNear((current) => (current === chat.id ? null : current))}
            >
              <IconButton
                role="tab"
                aria-selected={chat.id === chatId}
                label={chat.title}
                variant={chat.id === chatId ? 'secondary' : 'invisible'}
                size="icon-sm"
                onClick={() => onSelect(chat.id, chat.agentId)}
              >
                <MessageSquare aria-hidden size={14} />
              </IconButton>
              {near === chat.id && (
                <IconButton
                  label={`Delete ${chat.title}`}
                  tooltip="Delete conversation"
                  variant="danger"
                  size="icon-sm"
                  onClick={() => onForget(chat.id)}
                >
                  <Trash2 aria-hidden size={14} />
                </IconButton>
              )}
            </span>
          ))}
        </div>
        <IconButton
          label="New conversation"
          variant="invisible"
          size="icon-sm"
          onClick={() => onSelect(null)}
        >
          <Plus aria-hidden size={16} />
        </IconButton>
        <IconButton label={`Close ${brand}`} variant="invisible" size="icon-sm" onClick={onClose}>
          <X aria-hidden size={16} />
        </IconButton>
      </header>
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col">
        <AppAskThread
          session={session}
          client={client}
          chatId={chatId}
          brand={brand}
          fullChatLink={false}
        />
      </div>
      {footer}
    </section>
  )
}
