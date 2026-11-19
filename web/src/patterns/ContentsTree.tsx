import { ChevronRightIcon, Link2Icon, LockIcon } from '@keboola/design/icons'
import { useId, useState, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import './ContentsTree.css'

export interface ContentsItem {
  id: string
  label: string
  href?: string
  external?: boolean
  icon?: ReactNode
  meta?: string
  group?: string | null
  current?: boolean
  onPath?: boolean
  alias?: boolean
  locked?: { action?: { label: string; href: string; external?: boolean } }
  children?: ContentsItem[]
  onSelect?: () => void
  changed?: boolean
  action?: ReactNode
}

export interface ContentsTreeProps {
  label: string
  items: ContentsItem[]
  choices?: {
    heading: string
    items: { id: string; label: string; href: string; icon?: ReactNode }[]
  }
  notice?: string
  link?:
    | { label: string; href: string; external?: boolean }
    | { label: string; onSelect: () => void }
  onNavigate?: (href: string) => void
  footer?: ReactNode
}

const CHANGED = 'Unpublished changes'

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

function Row({
  item,
  depth,
  onNavigate,
}: {
  item: ContentsItem
  depth: number
  onNavigate?: (href: string) => void
}) {
  const kids = item.alias ? [] : (item.children ?? [])
  const [open, setOpen] = useState(item.onPath || item.current || depth === 0)
  const branch = kids.length > 0
  const name = item.locked ? (
    <span className="contents-tree__name contents-tree__name--locked">
      <LockIcon aria-hidden size={12} />
      <span className="contents-tree__text" title={item.label}>
        {item.label}
      </span>
      <span className="tw:sr-only">, you can’t open it</span>
    </span>
  ) : !item.current && item.onSelect ? (
    <button type="button" className="contents-tree__name" title={item.meta} onClick={item.onSelect}>
      {item.icon}
      <span className="contents-tree__text" title={item.label}>
        {item.label}
      </span>
    </button>
  ) : item.current || !item.href ? (
    <span
      className="contents-tree__name"
      aria-current={item.current ? 'page' : undefined}
      tabIndex={item.current ? -1 : undefined}
    >
      {item.icon}
      <span className="contents-tree__text" title={item.label}>
        {item.label}
      </span>
    </span>
  ) : (
    <AppLink
      className="contents-tree__name"
      href={item.href}
      title={item.meta}
      onClick={(event) => {
        if (!onNavigate || item.external) return
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return
        event.preventDefault()
        onNavigate(item.href!)
      }}
      {...(item.external ? { target: '_blank', rel: 'noopener' } : {})}
    >
      {item.alias ? <Link2Icon aria-hidden size={14} /> : item.icon}
      <span className="contents-tree__text" title={item.label}>
        {item.label}
      </span>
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
        {item.changed && (
          <span className="contents-tree__changed" title={CHANGED}>
            <span className="tw:sr-only">{CHANGED}</span>
          </span>
        )}
        {item.action && <span className="contents-tree__row-action">{item.action}</span>}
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
      {branch && open && <List items={kids} depth={depth + 1} onNavigate={onNavigate} />}
    </li>
  )
}

function Group({
  label,
  items,
  depth,
  onNavigate,
}: {
  label: string | null
  items: ContentsItem[]
  depth: number
  onNavigate?: (href: string) => void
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
          <Row key={item.id} item={item} depth={depth} onNavigate={onNavigate} />
        ))}
      </ul>
    </li>
  )
}

function List({
  items,
  depth,
  onNavigate,
}: {
  items: ContentsItem[]
  depth: number
  onNavigate?: (href: string) => void
}) {
  return (
    <ul className="contents-tree__list">
      {groupsOf(items).map((group, index) => (
        <Group
          key={`${group.label ?? ''}-${index}`}
          label={group.label}
          items={group.items}
          depth={depth}
          onNavigate={onNavigate}
        />
      ))}
    </ul>
  )
}

export function ContentsTree({
  label,
  items,
  choices,
  notice,
  link,
  onNavigate,
  footer,
}: ContentsTreeProps) {
  return (
    <nav className="contents-tree" aria-label={label}>
      {items.length > 0 && <List items={items} depth={0} onNavigate={onNavigate} />}
      {footer}
      {choices && choices.items.length > 0 && (
        <section className="contents-tree__group contents-tree__choices">
          <h3 className="contents-tree__group-label">{choices.heading}</h3>
          <ul className="contents-tree__list">
            {choices.items.map((choice) => (
              <Row key={choice.id} item={choice} depth={0} onNavigate={onNavigate} />
            ))}
          </ul>
        </section>
      )}
      {notice && <p className="contents-tree__notice">{notice}</p>}
      {link &&
        ('onSelect' in link ? (
          <button type="button" className="contents-tree__link" onClick={link.onSelect}>
            {link.label}
          </button>
        ) : (
          <AppLink
            className="contents-tree__link"
            href={link.href}
            {...(link.external ? { target: '_blank', rel: 'noopener' } : {})}
          >
            {link.label}
            {link.external ? ' ↗' : ''}
          </AppLink>
        ))}
    </nav>
  )
}
