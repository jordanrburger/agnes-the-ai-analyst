import type { ReactNode } from 'react'
import { StatusMark } from './StatusMark'
import type { StatusTone } from './statusWords'
import './RunDigest.css'

export interface RunDigestCount {
  key: string
  count: number
  label: string
  tone?: StatusTone
}

export interface RunDigestItem {
  key: string
  mark?: ReactNode
  title: string
  detail?: string
  tone: StatusTone
  href?: string
  action?: ReactNode
}

export interface RunDigestProps {
  title: string
  counts: RunDigestCount[]
  items: RunDigestItem[]
  more?: ReactNode
  empty?: string
  link?: (href: string, children: ReactNode) => ReactNode
  variant?: 'card' | 'line'
}

const plainLink = (href: string, children: ReactNode) => <a href={href}>{children}</a>

function DigestItem({
  item,
  link,
}: {
  item: RunDigestItem
  link: (href: string, children: ReactNode) => ReactNode
}) {
  const text = (
    <span className="run-digest__text">
      <span className="run-digest__name">{item.title}</span>
      {item.detail ? <span className="run-digest__detail">{item.detail}</span> : null}
    </span>
  )
  return (
    <li className="run-digest__item" data-tone={item.tone}>
      {item.mark ? <span className="run-digest__mark">{item.mark}</span> : null}
      <span className="run-digest__status">
        <StatusMark tone={item.tone} bare />
      </span>
      {item.href ? <span className="run-digest__link">{link(item.href, text)}</span> : text}
      {item.action ? <span className="run-digest__action">{item.action}</span> : null}
    </li>
  )
}

export function RunDigest({
  title,
  counts,
  items,
  more,
  empty,
  link = plainLink,
  variant = 'card',
}: RunDigestProps) {
  const shown = counts.filter((count) => count.count > 0)
  const Title = variant === 'line' ? 'span' : 'h2'
  return (
    <section className="run-digest" data-variant={variant} aria-label={title}>
      <header className="run-digest__head">
        <Title className="run-digest__title">{title}</Title>
        {shown.length ? (
          <p className="run-digest__counts">
            {shown.map((count) => (
              <span key={count.key} className="run-digest__count" data-tone={count.tone}>
                <strong>{count.count}</strong> {count.label}
              </span>
            ))}
          </p>
        ) : empty ? (
          <p className="run-digest__counts">{empty}</p>
        ) : null}
      </header>
      {items.length ? (
        <ul className="run-digest__items">
          {items.map((item) => (
            <DigestItem key={item.key} item={item} link={link} />
          ))}
        </ul>
      ) : null}
      {more ? <div className="run-digest__more">{more}</div> : null}
    </section>
  )
}
