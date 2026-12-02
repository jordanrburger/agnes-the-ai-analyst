import { Archive, Check, MessagesSquare, Plus, RotateCw } from 'lucide-react'
import { useRef, type ReactNode } from 'react'
import { DockHeader, dockEscape, type DockPlacements } from '../../patterns/AgnesDock'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { formatTimestamp } from '../../patterns/timeFormat'
import { AppAskThread } from './AppAskThread'
import type { AskChat } from './askHistory'
import type { Waiting } from './askModel'
import type { ChatApi } from '../chat/api'
import type { ChatSession } from '../chat/useChatSession'

export interface AskSheetProps {
  brand: string
  title: string
  responder: string
  viewer: { name: string | undefined; email: string | undefined }
  session: ChatSession
  client: ChatApi
  chatId: string | null
  agentId: string | null
  chats: AskChat[]
  moreInChats: boolean
  historyFailed?: boolean
  onRetryHistory?: () => void
  onSelect: (id: string, agentId: string | null) => void
  onArchive: (chat: AskChat) => void
  onNew: () => void
  onClose: () => void
  placements?: DockPlacements | null
  backTo?: string | null
  onPick: (text: string) => void
  onSend: (text: string) => void
  onCardSend: (text: string) => void
  onAskAgain: (() => void) | null
  onSetupEngine?: (() => void) | null
  unavailable: string | null
  empty: { about: string; starters: string[] }
  share?: number
  footer: ReactNode
}

export function AskSheet({
  brand,
  title,
  responder,
  viewer,
  session,
  client,
  chatId,
  agentId,
  chats,
  moreInChats,
  historyFailed = false,
  onRetryHistory,
  onSelect,
  onArchive,
  onNew,
  onClose,
  placements = null,
  backTo = null,
  onPick,
  onSend,
  onCardSend,
  onAskAgain,
  onSetupEngine = null,
  unavailable,
  empty,
  share,
  footer,
}: AskSheetProps) {
  const region = useRef<HTMLElement | null>(null)
  const menu = conversationMenu({
    chats,
    chatId,
    moreInChats,
    onSelect,
    onNew,
    historyFailed,
    onRetryHistory,
  })
  const current = chatId ? (chats.find((chat) => chat.id === chatId) ?? null) : null
  const more: OverflowMenuItem[] = [
    ...(chatId
      ? [
          {
            label: 'Open in full chat',
            icon: <MessagesSquare aria-hidden size={14} />,
            href: `/chat?session=${encodeURIComponent(chatId)}`,
          },
        ]
      : []),
    ...(current
      ? [
          {
            label: 'Archive this conversation',
            icon: <Archive aria-hidden size={14} />,
            onSelect: () => onArchive(current),
          },
        ]
      : []),
  ]
  return (
    <section
      ref={region}
      tabIndex={-1}
      aria-label={`${brand} conversation`}
      className={`tw:flex tw:min-h-0 tw:min-w-0 tw:flex-col tw:bg-background tw:outline-none ${share === undefined ? 'tw:flex-1' : 'tw:border-t tw:border-border'}`}
      style={share === undefined ? undefined : { flex: `${share} 1 0%` }}
      onKeyDown={(event) => dockEscape(event, onClose, () => region.current)}
    >
      <DockHeader
        title={title}
        switcher={{ label: 'Conversations about this app', items: menu }}
        onNew={chatId ? onNew : null}
        placements={placements}
        more={more}
        onHide={onClose}
        backTo={backTo}
        wide={share !== undefined}
      />
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-hidden">
        <AppAskThread
          session={session}
          client={client}
          chatId={chatId}
          brand={brand}
          responder={responder}
          agentId={agentId}
          viewer={viewer}
          onPick={onPick}
          onSend={onSend}
          onCardSend={onCardSend}
          onAskAgain={onAskAgain}
          onSetupEngine={onSetupEngine}
          unavailable={unavailable}
          empty={empty}
        />
      </div>
      {footer}
    </section>
  )
}

export const NEEDS: Record<Exclude<Waiting, null>, string> = {
  question: 'Needs your answer',
  approval: 'Needs your OK',
}

export const MENU_CHATS = 10

export function conversationMenu({
  chats,
  chatId,
  moreInChats,
  onSelect,
  onNew,
  historyFailed = false,
  onRetryHistory,
  now = new Date(),
}: {
  chats: AskChat[]
  chatId: string | null
  moreInChats: boolean
  onSelect: (id: string, agentId: string | null) => void
  onNew: () => void
  historyFailed?: boolean
  onRetryHistory?: () => void
  now?: Date
}): OverflowMenuItem[] {
  const recent: OverflowMenuItem[] = chats.slice(0, MENU_CHATS).map((chat, index) => ({
    label: chat.title,
    description: chat.when ? formatTimestamp(chat.when, { now }) : undefined,
    heading: index === 0 ? 'Recent in this app' : undefined,
    icon: chat.id === chatId ? <Check aria-hidden size={14} /> : <span aria-hidden />,
    onSelect: () => onSelect(chat.id, chat.agentId ?? null),
  }))
  const fresh: OverflowMenuItem[] = [
    {
      label: 'New conversation',
      icon: <Plus aria-hidden size={14} />,
      separator: recent.length > 0 || historyFailed,
      onSelect: onNew,
    },
  ]
  const more: OverflowMenuItem[] =
    chats.length > MENU_CHATS || moreInChats
      ? [{ label: 'Older conversations are in Chats', disabled: true }]
      : []
  const failed: OverflowMenuItem[] =
    historyFailed && recent.length === 0
      ? [
          {
            label: 'Try again',
            description: "Couldn't load earlier conversations",
            heading: 'Recent in this app',
            icon: <RotateCw aria-hidden size={14} />,
            onSelect: () => onRetryHistory?.(),
          },
        ]
      : []
  return [...failed, ...recent, ...fresh, ...more]
}
