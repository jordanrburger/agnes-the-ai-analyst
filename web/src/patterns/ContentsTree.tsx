import { ChevronRightIcon, Link2Icon, LockIcon } from '@keboola/design/icons'
import {
  createContext,
  useContext,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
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
  collapsed?: boolean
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

const StartsClosed = createContext(false)

const TreeFocus = createContext<{ active: string | null; setActive: (id: string) => void }>({
  active: null,
  setActive: () => undefined,
})

const ITEM = '[role="treeitem"]'

function visibleItems(from: HTMLElement): HTMLElement[] {
  const tree = from.closest('[role="tree"]')
  return tree ? Array.from(tree.querySelectorAll<HTMLElement>(ITEM)) : []
}

function moveFocus(from: HTMLElement, key: string): boolean {
  const all = visibleItems(from)
  const at = all.indexOf(from)
  const target =
    key === 'ArrowDown'
      ? all[at + 1]
      : key === 'ArrowUp'
        ? all[at - 1]
        : key === 'Home'
          ? all[0]
          : key === 'End'
            ? all.at(-1)
            : undefined
  if (!target) return false
  target.focus()
  return true
}

function activate(row: HTMLElement) {
  const own = row.querySelector<HTMLElement>(':scope > .contents-tree__row')
  const locked = own?.querySelector<HTMLElement>('.contents-tree__action')
  const name = own?.querySelector<HTMLElement>('a.contents-tree__name, button.contents-tree__name')
  ;(locked ?? name)?.click()
}

function Tree({
  label,
  first,
  children,
}: {
  label: string
  first: string | undefined
  children: ReactNode
}) {
  const [active, setActive] = useState<string | null>(first ?? null)
  const [seen, setSeen] = useState(first)
  if (seen !== first) {
    setSeen(first)
    setActive(first ?? null)
  }
  return (
    <TreeFocus.Provider value={{ active, setActive }}>
      <ul role="tree" aria-label={label} className="contents-tree__list">
        {children}
      </ul>
    </TreeFocus.Provider>
  )
}

function firstFocus(items: ContentsItem[]): string | undefined {
  const find = (list: ContentsItem[]): ContentsItem | undefined => {
    for (const item of list) {
      if (item.current) return item
      const deeper = item.alias ? undefined : find(item.children ?? [])
      if (deeper) return deeper
    }
    return undefined
  }
  return (find(items) ?? items[0])?.id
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
  const startsClosed = useContext(StartsClosed)
  const [open, setOpen] = useState(item.onPath || item.current || (depth === 0 && !startsClosed))
  const branch = kids.length > 0
  const focus = useContext(TreeFocus)
  const self = useRef<HTMLLIElement>(null)
  const collapse = () => {
    if (self.current?.querySelector(`${ITEM}[tabindex="0"]`)) focus.setActive(item.id)
    setOpen(false)
  }
  const toggle = () => {
    self.current?.focus({ preventScroll: true })
    if (open) collapse()
    else setOpen(true)
  }
  const onKeyDown = (event: KeyboardEvent<HTMLLIElement>) => {
    if (event.target !== event.currentTarget) return
    const row = event.currentTarget
    let handled = true
    if (event.key === 'ArrowRight') {
      if (branch && !open) setOpen(true)
      else if (branch) row.querySelector<HTMLElement>(ITEM)?.focus()
    } else if (event.key === 'ArrowLeft') {
      if (branch && open) collapse()
      else row.parentElement?.closest<HTMLElement>(ITEM)?.focus()
    } else if (event.key === 'Enter') {
      activate(row)
    } else {
      handled = moveFocus(row, event.key)
    }
    if (handled) event.preventDefault()
  }
  const name = item.locked ? (
    <span className="contents-tree__name contents-tree__name--locked">
      <LockIcon aria-hidden size={12} />
      <span className="contents-tree__text" title={item.label}>
        {item.label}
      </span>
      <span className="tw:sr-only">, you can’t open it</span>
    </span>
  ) : !item.current && item.onSelect ? (
    <button
      type="button"
      className="contents-tree__name"
      title={item.meta}
      tabIndex={-1}
      onClick={item.onSelect}
    >
      {item.icon}
      <span className="contents-tree__text" title={item.label}>
        {item.label}
      </span>
    </button>
  ) : branch && !item.current && !item.href ? (
    <button type="button" className="contents-tree__name" tabIndex={-1} onClick={toggle}>
      {item.icon}
      <span className="contents-tree__text" title={item.label}>
        {item.label}
      </span>
    </button>
  ) : item.current || !item.href ? (
    <span className="contents-tree__name">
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
      tabIndex={-1}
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
    <li
      ref={self}
      role="treeitem"
      className="contents-tree__item"
      data-tree-id={item.id}
      aria-expanded={branch ? open : undefined}
      aria-selected={item.current ? true : undefined}
      aria-current={item.current ? 'page' : undefined}
      tabIndex={focus.active === item.id ? 0 : -1}
      onFocus={(event) => {
        if ((event.target as HTMLElement).closest(ITEM) === event.currentTarget)
          focus.setActive(item.id)
      }}
      onKeyDown={onKeyDown}
    >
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
            aria-hidden
            tabIndex={-1}
            onClick={toggle}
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
            tabIndex={-1}
            href={item.locked.action.href}
            {...(item.locked.action.external ? { target: '_blank', rel: 'noopener' } : {})}
          >
            {item.locked.action.label}
          </AppLink>
        )}
      </div>
      {branch && open && (
        <List items={kids} depth={depth + 1} onNavigate={onNavigate} role="group" />
      )}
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
    <li role="none" className="contents-tree__group">
      {label && (
        <div
          role="presentation"
          id={id}
          className="contents-tree__group-label"
          style={{ paddingInlineStart: `calc(${depth} * var(--space-4) + 28px)` }}
        >
          {label}
        </div>
      )}
      <ul
        role={label ? 'group' : 'none'}
        className="contents-tree__list"
        aria-labelledby={label ? id : undefined}
      >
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
  role = 'none',
}: {
  items: ContentsItem[]
  depth: number
  onNavigate?: (href: string) => void
  role?: 'none' | 'group'
}) {
  return (
    <ul role={role} className="contents-tree__list">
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
  collapsed = false,
}: ContentsTreeProps) {
  return (
    <nav className="contents-tree" aria-label={label}>
      {items.length > 0 && (
        <StartsClosed.Provider value={collapsed}>
          <Tree label={label} first={firstFocus(items)}>
            <li role="none">
              <List items={items} depth={0} onNavigate={onNavigate} />
            </li>
          </Tree>
        </StartsClosed.Provider>
      )}
      {footer}
      {choices && choices.items.length > 0 && (
        <section className="contents-tree__group contents-tree__choices">
          <h3 className="contents-tree__group-label">{choices.heading}</h3>
          <Tree label={choices.heading} first={choices.items[0]?.id}>
            {choices.items.map((choice) => (
              <Row key={choice.id} item={choice} depth={0} onNavigate={onNavigate} />
            ))}
          </Tree>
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
