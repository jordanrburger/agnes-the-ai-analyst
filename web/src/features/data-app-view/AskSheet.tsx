import { Button } from '@keboola/design'
import {
  Archive,
  Check,
  ChevronDown,
  ChevronUp,
  PanelBottom,
  PictureInPicture2,
  Plus,
  RotateCw,
  Sparkles,
  X,
} from 'lucide-react'
import { forwardRef, type ReactNode } from 'react'
import { chatColumn } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns/OverflowMenu'
import { formatTimestamp } from '../../patterns/timeFormat'
import { StatusMark } from '../../patterns/StatusMark'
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
  floating?: boolean
  backTo?: string | null
  onToggleMode?: (() => void) | null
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
  floating = false,
  backTo = null,
  onToggleMode = null,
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
            href: `/chat?session=${encodeURIComponent(chatId)}`,
          },
        ]
      : []),
    ...(onToggleMode
      ? [
          {
            label: floating ? 'Dock under the app' : 'Pop out as a window',
            icon: floating ? (
              <PanelBottom aria-hidden size={14} />
            ) : (
              <PictureInPicture2 aria-hidden size={14} />
            ),
            onSelect: onToggleMode,
          },
        ]
      : []),
    ...(current
      ? [
          {
            label: 'Archive this conversation',
            icon: <Archive aria-hidden size={14} />,
            separator: true,
            onSelect: () => onArchive(current),
          },
        ]
      : []),
  ]
  return (
    <section
      aria-label={`${brand} conversation`}
      className={`tw:flex tw:min-h-0 tw:min-w-0 tw:flex-col tw:bg-background ${share === undefined ? 'tw:flex-1' : ''}`}
      style={share === undefined ? undefined : { flex: `${share} 1 0%` }}
    >
      {backTo && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          className="tw:shrink-0 tw:justify-start tw:self-start"
          onClick={onClose}
        >
          <ChevronDown aria-hidden size={14} />
          {`Back to ${backTo}`}
        </Button>
      )}
      <header className="tw:flex tw:min-w-0 tw:shrink-0 tw:px-3 tw:py-1.5">
        <div
          className="tw:mx-auto tw:flex tw:w-full tw:min-w-0 tw:items-center tw:gap-1"
          style={chatColumn}
        >
          <span className="tw:flex tw:min-w-0 tw:flex-1">
            <OverflowMenu
              label="Conversations about this app"
              align="start"
              items={menu}
              trigger={
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  className="tw:min-w-0 tw:max-w-full"
                  aria-label={`${title}, switch conversation`}
                >
                  <span className="tw:min-w-0 tw:truncate" title={title}>
                    {title}
                  </span>
                  <ChevronDown aria-hidden size={14} className="tw:shrink-0" />
                </Button>
              }
            />
          </span>
          <IconButton label="New conversation" variant="invisible" size="icon-sm" onClick={onNew}>
            <Plus aria-hidden size={16} />
          </IconButton>
          <OverflowMenu label="Conversation options" variant="invisible" items={more} />
          <IconButton label={`Close ${brand}`} variant="invisible" size="icon-sm" onClick={onClose}>
            <X aria-hidden size={16} />
          </IconButton>
        </div>
      </header>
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

const NEEDS: Record<Exclude<Waiting, null>, string> = {
  question: 'Needs your answer',
  approval: 'Needs your OK',
}

export const ResumeBar = forwardRef<
  HTMLButtonElement,
  { title: string; waiting: Waiting; onOpen: () => void }
>(function ResumeBar({ title, waiting, onOpen }, ref) {
  return (
    <div className="tw:shrink-0 tw:bg-background tw:px-3 tw:pt-2">
      <div className="tw:mx-auto tw:flex tw:min-w-0 tw:items-center tw:gap-2" style={chatColumn}>
        <Button
          ref={ref}
          type="button"
          variant="invisible"
          size="small"
          className="tw:min-w-0"
          onClick={onOpen}
        >
          <ChevronUp aria-hidden size={14} />
          <span className="tw:truncate" title={`Continue: ${title}`}>{`Continue: ${title}`}</span>
        </Button>
        {waiting && <StatusMark tone="needs-you" label={NEEDS[waiting]} />}
      </div>
    </div>
  )
})

export const AskPill = forwardRef<
  HTMLButtonElement,
  { brand: string; title: string | null; waiting: Waiting; onOpen: () => void }
>(function AskPill({ brand, title, waiting, onOpen }, ref) {
  const label = title ? `Continue: ${title}` : `Ask ${brand} about this app`
  return (
    <Button
      ref={ref}
      type="button"
      variant="secondary"
      className="tw:max-w-80 tw:rounded-full"
      onClick={onOpen}
    >
      {waiting ? (
        <StatusMark tone="needs-you" label={NEEDS[waiting]} />
      ) : (
        <Sparkles aria-hidden size={14} className="tw:shrink-0" />
      )}
      <span className="tw:min-w-0 tw:truncate" title={label}>
        {label}
      </span>
    </Button>
  )
})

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
