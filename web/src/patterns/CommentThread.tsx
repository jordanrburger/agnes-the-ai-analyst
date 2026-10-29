import { Avatar, Button } from '@keboola/design'
import type { MouseEvent, ReactNode } from 'react'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import './CommentThread.css'

export interface CommentPerson {
  name: string
  email?: string
}

export interface CommentReplyItem {
  id: string
  author: CommentPerson
  when?: string
  body: ReactNode
}

export interface CommentThreadProps {
  author: CommentPerson
  when?: string
  meta?: string
  quote?: string
  onShowQuote?: () => void
  body: ReactNode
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

export function CommentThread({
  author,
  when,
  meta,
  quote,
  onShowQuote,
  body,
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
          <Button
            type="button"
            variant="invisible"
            size="small"
            className="comment-thread__quote comment-thread__quote--link"
            aria-label={`Show “${quote}” in the page`}
            onClick={onShowQuote}
          >
            {quote}
          </Button>
        ) : (
          <div className="comment-thread__quote">{quote}</div>
        ))}
      <div className="comment-thread__body">{body}</div>
      {status && <div className="comment-thread__status">{status}</div>}
      {replies.length > 0 && (
        <ol className="comment-thread__replies">
          {replies.map((r) => (
            <li key={r.id} className="comment-thread__reply">
              <Byline person={r.author} when={r.when} size={16} />
              <div className="comment-thread__body">{r.body}</div>
            </li>
          ))}
        </ol>
      )}
      {composer && <div className="comment-thread__composer">{composer}</div>}
      {actions && <div className="comment-thread__actions">{actions}</div>}
    </article>
  )
}
