import { Avatar, Toggle, Tooltip, TooltipProvider } from '@keboola/design'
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
  locked?: boolean
  tone?: 'warn' | 'danger'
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

function reactedBy(reaction: CommentReaction): string {
  const shown = reaction.names.slice(0, NAMES_SHOWN).join(', ')
  const rest = reaction.names.length - NAMES_SHOWN
  return rest > 0 ? `${shown} and ${rest} more` : shown
}

function whoReacted(reaction: CommentReaction): string {
  return reaction.names.length === 0 ? reaction.label : `${reaction.label}: ${reactedBy(reaction)}`
}

function reactionName(reaction: CommentReaction): string {
  const counted = `${reaction.label}, ${reaction.count}`
  return reaction.names.length === 0 ? counted : `${counted}: ${reactedBy(reaction)}`
}

export function CommentReactionsBar({ reactions }: { reactions: CommentReactions }) {
  const { onToggle, readOnlyReason } = reactions
  const readOnly = (reaction: CommentReaction) => !onToggle || reaction.locked === true
  const items = reactions.items
  if (items.length === 0) return null
  return (
    <TooltipProvider>
      <div className="comment-reactions" role="group" aria-label="Reactions">
        <div className="comment-reactions__row">
          {items.map((reaction) => (
            <Tooltip
              key={reaction.key}
              tooltip={
                readOnly(reaction)
                  ? [whoReacted(reaction), readOnlyReason].filter(Boolean).join('. ')
                  : whoReacted(reaction)
              }
              placement="top"
              triggerAsChild
            >
              <Toggle
                variant="ghost"
                size="small"
                className="comment-reactions__item"
                pressed={reaction.mine}
                aria-label={reactionName(reaction)}
                aria-disabled={readOnly(reaction) ? true : undefined}
                onPressedChange={() => {
                  if (!readOnly(reaction)) onToggle?.(reaction.key)
                }}
                icon={
                  <span
                    className={`comment-reactions__icon comment-reactions__icon--${
                      reaction.count > 0 ? (reaction.tone ?? 'given') : 'none'
                    }`}
                  >
                    {reaction.icon}
                  </span>
                }
              >
                {reaction.count > 0 ? reaction.count : null}
              </Toggle>
            </Tooltip>
          ))}
        </div>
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
      {reactions && <CommentReactionsBar reactions={reactions} />}
      {status && <div className="comment-thread__status">{status}</div>}
      {replies.length > 0 && (
        <ol className="comment-thread__replies">
          {replies.map((r) => (
            <li key={r.id} className="comment-thread__reply">
              <Byline person={r.author} when={r.when} size={16} />
              <div className="comment-thread__body">{r.body}</div>
              {r.reactions && <CommentReactionsBar reactions={r.reactions} />}
            </li>
          ))}
        </ol>
      )}
      {composer && <div className="comment-thread__composer">{composer}</div>}
      {actions && <div className="comment-thread__actions">{actions}</div>}
    </article>
  )
}
