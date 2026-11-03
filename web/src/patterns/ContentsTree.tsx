import { ChevronRightIcon, Link2Icon, LockIcon } from '@keboola/design/icons'
import { useId, useState, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import './ContentsTree.css'

export interface ContentsItem {
  id: string
  label: string
  href?: string
  /** Opens outside the app, in a new tab (the reader's full map). */
  external?: boolean
  icon?: ReactNode
  meta?: string
  /** Undefined: listed first, above any group (an artifact's Pages). Null: no group, listed last. */
  group?: string | null
  current?: boolean
  onPath?: boolean
  /** Another place the current item sits in this structure: shown as a quiet reference, never expanded. */
  alias?: boolean
  locked?: { action?: { label: string; href: string; external?: boolean } }
  children?: ContentsItem[]
}

export interface ContentsTreeProps {
  label: string
  items: ContentsItem[]
  choices?: { heading: string; items: { id: string; label: string; href: string }[] }
  notice?: string
  link?: { label: string; href: string; external?: boolean }
}

function groupsOf(items: ContentsItem[]): { label: string | null; items: ContentsItem[] }[] {
  const lead = items.filter((item) => item.group === undefined)
  const named = new Map<string, ContentsItem[]>()
  for (const item of items)
    if (item.group) named.set(item.group, [...(named.get(item.group) ?? []), item])
  const loose = items.filter((item) => item.group === null || item.group === '')
  return [
    ...(lead.length ? [{ label: null, items: lead }] : []),
    ...[...named].map(([label, grouped]) => ({ label, items: grouped })),
    ...(loose.length ? [{ label: named.size ? 'Other documents' : null, items: loose }] : []),
  ]
}

function Row({ item, depth }: { item: ContentsItem; depth: number }) {
  const kids = item.alias ? [] : (item.children ?? [])
  const [open, setOpen] = useState(item.onPath || item.current || depth === 0)
  const branch = kids.length > 0
  const name = item.locked ? (
    <span className="contents-tree__name contents-tree__name--locked">
      <LockIcon aria-hidden size={12} />
      <span className="contents-tree__text">{item.label}</span>
      <span className="tw:sr-only">, you can’t open it</span>
    </span>
  ) : item.current || !item.href ? (
    <span className="contents-tree__name" aria-current={item.current ? 'page' : undefined}>
      {item.icon}
      <span className="contents-tree__text">{item.label}</span>
      {item.current && <span className="tw:sr-only">, you are here</span>}
    </span>
  ) : (
    <AppLink
      className="contents-tree__name"
      href={item.href}
      title={item.meta}
      {...(item.external ? { target: '_blank', rel: 'noopener' } : {})}
    >
      {item.alias ? <Link2Icon aria-hidden size={14} /> : item.icon}
      <span className="contents-tree__text">{item.label}</span>
      {item.alias && <span className="tw:sr-only">, also here</span>}
    </AppLink>
  )
  return (
    <li className="contents-tree__item">
      <div
        className="contents-tree__row"
        data-current={item.current || undefined}
        data-alias={item.alias || undefined}
        data-locked={item.locked ? true : undefined}
        style={{ paddingInlineStart: `calc(${depth} * var(--space-4))` }}
      >
        {branch ? (
          <button
            type="button"
            className="contents-tree__toggle"
            aria-expanded={open}
            aria-label={open ? `Collapse ${item.label}` : `Expand ${item.label}`}
            onClick={() => setOpen(!open)}
          >
            <ChevronRightIcon aria-hidden size={14} />
          </button>
        ) : (
          <span className="contents-tree__toggle" aria-hidden />
        )}
        {name}
        {item.locked?.action && (
          <AppLink
            className="contents-tree__action"
            href={item.locked.action.href}
            {...(item.locked.action.external ? { target: '_blank', rel: 'noopener' } : {})}
          >
            {item.locked.action.label}
          </AppLink>
        )}
      </div>
      {branch && open && <List items={kids} depth={depth + 1} />}
    </li>
  )
}

function Group({
  label,
  items,
  depth,
}: {
  label: string | null
  items: ContentsItem[]
  depth: number
}) {
  const id = useId()
  return (
    <li className="contents-tree__group">
      {label && (
        <div
          id={id}
          className="contents-tree__group-label"
          style={{ paddingInlineStart: `calc(${depth} * var(--space-4) + 28px)` }}
        >
          {label}
        </div>
      )}
      <ul className="contents-tree__list" aria-labelledby={label ? id : undefined}>
        {items.map((item) => (
          <Row key={item.id} item={item} depth={depth} />
        ))}
      </ul>
    </li>
  )
}

function List({ items, depth }: { items: ContentsItem[]; depth: number }) {
  return (
    <ul className="contents-tree__list">
      {groupsOf(items).map((group, index) => (
        <Group
          key={`${group.label ?? ''}-${index}`}
          label={group.label}
          items={group.items}
          depth={depth}
        />
      ))}
    </ul>
  )
}

export function ContentsTree({ label, items, choices, notice, link }: ContentsTreeProps) {
  return (
    <nav className="contents-tree" aria-label={label}>
      {choices && choices.items.length > 0 && (
        <section className="contents-tree__choices">
          <h3 className="contents-tree__heading">{choices.heading}</h3>
          <ul className="contents-tree__list">
            {choices.items.map((choice) => (
              <li key={choice.id}>
                <AppLink className="contents-tree__choice" href={choice.href}>
                  {choice.label}
                </AppLink>
              </li>
            ))}
          </ul>
        </section>
      )}
      {items.length > 0 && <List items={items} depth={0} />}
      {notice && <p className="contents-tree__notice">{notice}</p>}
      {link && (
        <AppLink
          className="contents-tree__link"
          href={link.href}
          {...(link.external ? { target: '_blank', rel: 'noopener' } : {})}
        >
          {link.label}
          {link.external ? ' ↗' : ''}
        </AppLink>
      )}
    </nav>
  )
}
