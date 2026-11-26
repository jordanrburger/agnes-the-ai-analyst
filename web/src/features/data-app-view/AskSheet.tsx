import { Button, ButtonInline } from '@keboola/design'
import { Archive, Plus, X } from 'lucide-react'
import { AppLink } from '../../patterns/AppLink'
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
  historyFailed?: boolean
  hasOlder?: boolean
  onRetryHistory?: () => void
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
  historyFailed = false,
  hasOlder = false,
  onRetryHistory,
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
              className="tw:inline-flex tw:h-7 tw:shrink-0 tw:items-center tw:rounded-md tw:bg-primary/10 tw:px-2.5 tw:text-xs tw:font-medium tw:text-primary"
            >
              New conversation
            </span>
          )}
          {chats.map((chat) => (
            <span
              key={chat.id}
              className="tw:inline-flex tw:shrink-0 tw:items-center tw:gap-0.5"
              onMouseEnter={() => setNear(chat.id)}
              onMouseLeave={() => setNear((current) => (current === chat.id ? null : current))}
              onFocus={() => setNear(chat.id)}
              onBlur={() => setNear((current) => (current === chat.id ? null : current))}
            >
              <Button
                type="button"
                role="tab"
                aria-selected={chat.id === chatId}
                title={chat.title}
                variant={chat.id === chatId ? 'secondary' : 'invisible'}
                size="small"
                onClick={() => onSelect(chat.id, chat.agentId)}
              >
                <span className="tw:block tw:truncate" title={chat.title} style={{ maxWidth: 180 }}>
                  {chat.title}
                </span>
              </Button>
              {(near === chat.id || chat.id === chatId) && (
                <IconButton
                  label={`Archive ${chat.title}`}
                  tooltip="Archive conversation"
                  variant="invisible"
                  size="icon-sm"
                  onClick={() => onForget(chat.id)}
                >
                  <Archive aria-hidden size={14} />
                </IconButton>
              )}
            </span>
          ))}
          {hasOlder && (
            <span className="tw:inline-flex tw:shrink-0 tw:items-center tw:gap-1 tw:text-xs tw:text-muted-foreground">
              Older conversations are in <AppLink href="/chats">All chats</AppLink>
            </span>
          )}
          {historyFailed && (
            <span
              role="status"
              className="tw:inline-flex tw:shrink-0 tw:items-center tw:gap-1.5 tw:text-xs tw:text-muted-foreground"
            >
              Earlier conversations couldn’t be loaded.
              {onRetryHistory && <ButtonInline onClick={onRetryHistory}>Try again</ButtonInline>}
            </span>
          )}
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
