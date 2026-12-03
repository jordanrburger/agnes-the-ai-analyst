import { Avatar, Button, Tooltip, TooltipProvider } from '@keboola/design'
import type { MouseEvent, ReactNode } from 'react'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import './CommentThread.css'

export interface CommentPerson {
  name: string
  email?: string
}

export interface CommentReaction {
  key: string
  label: string
  icon: ReactNode
  count: number
  names: string[]
  mine: boolean
}

export interface CommentReactions {
  items: CommentReaction[]
  onToggle?: (key: string) => void
  readOnlyReason?: string
}

export interface CommentReplyItem {
  id: string
  author: CommentPerson
  when?: string
  body: ReactNode
  reactions?: CommentReactions
}

export interface CommentThreadProps {
  id?: string
  author: CommentPerson
  when?: string
  meta?: string
  quote?: string
  onShowQuote?: () => void
  body: ReactNode
  reactions?: CommentReactions
  replies?: CommentReplyItem[]
  status?: string
  active?: boolean
  muted?: boolean
  onActivate?: () => void
  menu?: OverflowMenuItem[]
  menuLabel?: string
  actions?: ReactNode
  composer?: ReactNode
}

function fromControl(event: MouseEvent<HTMLElement>): boolean {
  return !!(event.target as HTMLElement).closest(
    'button, a, input, textarea, select, [role="menuitem"], [role="menu"]',
  )
}

function Byline({
  person,
  when,
  meta,
  size,
}: {
  person: CommentPerson
  when?: string
  meta?: string
  size: 16 | 20
}) {
  return (
    <div className="comment-thread__byline">
      <Avatar aria-hidden user={{ name: person.name, email: person.email }} size={size} />
      <span className="comment-thread__author">{person.name}</span>
      {(when || meta) && (
        <span className="comment-thread__when">{[when, meta].filter(Boolean).join(' · ')}</span>
      )}
    </div>
  )
}

const NAMES_SHOWN = 10

function whoReacted(reaction: CommentReaction): string {
  if (reaction.names.length === 0) return reaction.label
  const shown = reaction.names.slice(0, NAMES_SHOWN).join(', ')
  const rest = reaction.names.length - NAMES_SHOWN
  return `${reaction.label}: ${rest > 0 ? `${shown} and ${rest} more` : shown}`
}

function Reactions({ reactions }: { reactions: CommentReactions }) {
  const { onToggle, readOnlyReason } = reactions
  const items = onToggle ? reactions.items : reactions.items.filter((r) => r.count > 0)
  if (items.length === 0) return null
  return (
    <TooltipProvider>
      <div className="comment-thread__reactions" role="group" aria-label="Reactions">
        {items.map((reaction) => {
          const content = (
            <>
              <span className="comment-thread__reaction-icon" aria-hidden>
                {reaction.icon}
              </span>
              {reaction.count > 0 && <span>{reaction.count}</span>}
            </>
          )
          if (!onToggle)
            return (
              <Button
                key={reaction.key}
                type="button"
                variant="invisible"
                size="small"
                className="comment-thread__reaction"
                aria-label={whoReacted(reaction)}
                disabledReason={[whoReacted(reaction), readOnlyReason].filter(Boolean).join('. ')}
              >
                {content}
              </Button>
            )
          return (
            <Tooltip
              key={reaction.key}
              tooltip={whoReacted(reaction)}
              placement="top"
              triggerAsChild
            >
              <Button
                type="button"
                variant="invisible"
                size="small"
                className="comment-thread__reaction"
                aria-pressed={reaction.mine}
                aria-label={whoReacted(reaction)}
                onClick={() => onToggle(reaction.key)}
              >
                {content}
              </Button>
            </Tooltip>
          )
        })}
      </div>
    </TooltipProvider>
  )
}

export function CommentThread({
  id,
  author,
  when,
  meta,
  quote,
  onShowQuote,
  body,
  reactions,
  replies = [],
  status,
  active = false,
  muted = false,
  onActivate,
  menu,
  menuLabel = 'More actions for this comment',
  actions,
  composer,
}: CommentThreadProps) {
  return (
    <article
      id={id}
      className="comment-thread"
      data-active={active || undefined}
      data-muted={muted || undefined}
      aria-current={active || undefined}
      onClick={(event) => {
        if (onActivate && !fromControl(event)) onActivate()
      }}
    >
      <header className="comment-thread__head">
        <Byline person={author} when={when} meta={meta} size={20} />
        {menu && menu.length > 0 && (
          <OverflowMenu label={menuLabel} items={menu} variant="invisible" />
        )}
      </header>
      {quote &&
        (onShowQuote ? (
          <button
            type="button"
            className="comment-thread__quote comment-thread__quote--link"
            aria-label={`Show “${quote}” in the page`}
            onClick={onShowQuote}
          >
            {quote}
          </button>
        ) : (
          <div className="comment-thread__quote">{quote}</div>
        ))}
      <div className="comment-thread__body">{body}</div>
      {reactions && <Reactions reactions={reactions} />}
      {status && <div className="comment-thread__status">{status}</div>}
      {replies.length > 0 && (
        <ol className="comment-thread__replies">
          {replies.map((r) => (
            <li key={r.id} className="comment-thread__reply">
              <Byline person={r.author} when={r.when} size={16} />
              <div className="comment-thread__body">{r.body}</div>
              {r.reactions && <Reactions reactions={r.reactions} />}
            </li>
          ))}
        </ol>
      )}
      {composer && <div className="comment-thread__composer">{composer}</div>}
      {actions && <div className="comment-thread__actions">{actions}</div>}
    </article>
  )
}
