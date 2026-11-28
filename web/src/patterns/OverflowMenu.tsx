import { SearchInput } from '@keboola/design'
import { AppLink } from './AppLink'
import { DropdownMenu } from './DropdownMenu'
import { IconButton } from './IconButton'
import { EllipsisIcon } from '@keboola/design/icons'
import {
  Fragment,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import { matchesAllTerms } from './quickFilter'

export interface OverflowMenuItem {
  label: string
  description?: string
  icon?: ReactNode
  heading?: string
  href?: string
  onSelect?: () => void
  danger?: boolean
  disabled?: boolean
  disabledReason?: string
  external?: boolean
  separator?: boolean
  keepFocus?: boolean
  items?: OverflowMenuItem[]
  find?: string
}

export interface OverflowMenuProps {
  label: string
  tooltip?: string
  items: OverflowMenuItem[]
  variant?: 'secondary' | 'invisible'
  trigger?: ReactNode
  align?: 'start' | 'end'
  open?: boolean
  onOpenChange?: (open: boolean) => void
  header?: ReactNode
}

function described(items: readonly OverflowMenuItem[], base?: string): string | undefined {
  const width = items.some((item) => item.description) ? 'pattern-menu--described' : undefined
  return [base, width].filter(Boolean).join(' ') || undefined
}

function lineOf(item: OverflowMenuItem): { reason: boolean; text: string } | undefined {
  const reason = item.disabled ? item.disabledReason : undefined
  const text = reason ?? item.description
  return text ? { reason: reason !== undefined, text } : undefined
}

function ItemText({ item, lineId }: { item: OverflowMenuItem; lineId: string }) {
  const line = lineOf(item)
  if (!line) return <>{item.label}</>
  return (
    <span className="pattern-menu__labelled">
      <span id={`${lineId}-label`}>{item.label}</span>
      <span
        id={lineId}
        className={line.reason ? 'pattern-menu__reason' : 'pattern-menu__description'}
      >
        {line.text}
      </span>
    </span>
  )
}

interface Run {
  heading?: string
  from: number
  items: OverflowMenuItem[]
}

function runsOf(items: readonly OverflowMenuItem[]): Run[] {
  const runs: Run[] = []
  items.forEach((item, index) => {
    const last = runs[runs.length - 1]
    if (!last || item.heading !== undefined)
      runs.push({ heading: item.heading, from: index, items: [item] })
    else last.items.push(item)
  })
  return runs
}

function Entries({
  items,
  onKeepFocus,
  onDone,
}: {
  items: readonly OverflowMenuItem[]
  onKeepFocus: () => void
  onDone: () => void
}) {
  const id = useId()
  return runsOf(items).map((run, r) => {
    const rows = run.items.map((item, k) => {
      const index = run.from + k
      return (
        <Fragment key={index}>
          {item.separator && index > 0 && (k > 0 || run.heading === undefined) && (
            <DropdownMenu.Separator />
          )}
          <Item item={item} onKeepFocus={onKeepFocus} onDone={onDone} />
        </Fragment>
      )
    })
    if (run.heading === undefined) return <Fragment key={`run-${r}`}>{rows}</Fragment>
    const labelId = `${id}-${r}`
    return (
      <Fragment key={`run-${r}`}>
        {run.items[0]?.separator && run.from > 0 && <DropdownMenu.Separator />}
        <DropdownMenu.Group aria-labelledby={labelId}>
          <DropdownMenu.Label id={labelId}>{run.heading}</DropdownMenu.Label>
          {rows}
        </DropdownMenu.Group>
      </Fragment>
    )
  })
}

function leftSpace(trigger: HTMLElement | null): number | undefined {
  const parent = trigger?.closest('[data-side]')
  if (parent?.getAttribute('data-side') !== 'left') return undefined
  return Math.max(0, window.innerWidth - parent.getBoundingClientRect().left)
}

const EDGE = 16

const REM_PX = 16

interface Overlap {
  offset: number
  width: number
}

function overlapOf(trigger: HTMLElement | null, rems: number): Overlap | undefined {
  const menu = trigger?.closest('[role="menu"]')
  if (!trigger || !menu) return undefined
  const box = menu.getBoundingClientRect()
  const width = Math.min(rems * REM_PX, window.innerWidth - 2 * EDGE)
  const room = Math.max(window.innerWidth - box.right, box.left) - EDGE
  if (room >= width) return undefined
  return { offset: window.innerWidth - EDGE - trigger.getBoundingClientRect().right - width, width }
}

function subRems(items: readonly OverflowMenuItem[]): number {
  return items.some((item) => item.description) ? 22 : 16
}

function Item({
  item,
  onKeepFocus,
  onDone,
}: {
  item: OverflowMenuItem
  onKeepFocus: () => void
  onDone: () => void
}) {
  const className = item.danger ? 'pattern-menu__item--danger' : undefined
  const lineId = useId()
  const trigger = useRef<HTMLDivElement>(null)
  const [right, setRight] = useState<number | undefined>(undefined)
  const [overlap, setOverlap] = useState<Overlap | undefined>(undefined)
  const hasLine = lineOf(item) !== undefined
  const describedBy = hasLine ? lineId : undefined
  const labelledBy = hasLine ? `${lineId}-label` : undefined
  if (item.items && item.items.length > 0) {
    return (
      <DropdownMenu.Sub
        onOpenChange={(open) => {
          if (!open) return
          setRight(leftSpace(trigger.current))
          setOverlap(item.items && overlapOf(trigger.current, subRems(item.items)))
        }}
      >
        <DropdownMenu.SubTrigger
          ref={trigger}
          disabled={item.disabled}
          icon={item.icon}
          aria-labelledby={labelledBy}
          aria-describedby={describedBy}
        >
          <ItemText item={item} lineId={lineId} />
        </DropdownMenu.SubTrigger>
        {item.find ? (
          <FindContent
            items={item.items}
            label={item.find}
            overlap={overlap}
            onKeepFocus={onKeepFocus}
            onDone={onDone}
          />
        ) : (
          <DropdownMenu.SubContent
            className={described(item.items, 'pattern-menu__sub')}
            collisionPadding={right === undefined ? undefined : { right }}
            sideOffset={overlap?.offset}
            style={overlap && { width: overlap.width }}
          >
            <Entries items={item.items} onKeepFocus={onKeepFocus} onDone={onDone} />
          </DropdownMenu.SubContent>
        )}
      </DropdownMenu.Sub>
    )
  }
  if (item.href && !item.disabled) {
    return (
      <DropdownMenu.Item asChild className={className}>
        <AppLink href={item.href} external={item.external}>
          {item.label}
        </AppLink>
      </DropdownMenu.Item>
    )
  }
  return (
    <DropdownMenu.Item
      className={className}
      disabled={item.disabled}
      aria-labelledby={labelledBy}
      aria-describedby={describedBy}
      icon={item.icon}
      onSelect={() => {
        if (item.keepFocus) onKeepFocus()
        item.onSelect?.()
        onDone()
      }}
      asModalTrigger
    >
      <ItemText item={item} lineId={lineId} />
    </DropdownMenu.Item>
  )
}

function found(items: readonly OverflowMenuItem[], query: string): OverflowMenuItem[] {
  return items.flatMap((item) => {
    if (!item.items) {
      const text = [item.label, item.description ?? '']
      return matchesAllTerms(text, query) ? [item] : []
    }
    const hits = item.items.filter((leaf) =>
      matchesAllTerms([leaf.label, leaf.description ?? '', item.label], query),
    )
    return hits.map((leaf, index) => ({
      ...leaf,
      heading: index === 0 ? item.label : undefined,
      separator: index === 0,
    }))
  })
}

const MENU_ITEM = '[role="menuitem"]:not([data-disabled])'

function FindContent({
  items,
  label,
  overlap,
  onKeepFocus,
  onDone,
}: {
  items: readonly OverflowMenuItem[]
  label: string
  overlap?: Overlap
  onKeepFocus: () => void
  onDone: () => void
}) {
  const [query, setQuery] = useState('')
  const box = useRef<HTMLDivElement>(null)
  const field = () => box.current?.querySelector<HTMLInputElement>('input') ?? null
  useEffect(() => {
    const frame = requestAnimationFrame(() => field()?.focus())
    return () => cancelAnimationFrame(frame)
  }, [])
  const term = query.trim()
  const shown = term ? found(items, term) : items
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') return
    event.stopPropagation()
    const first = box.current?.parentElement?.querySelector<HTMLElement>(MENU_ITEM)
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      first?.focus()
    } else if (event.key === 'Enter') {
      event.preventDefault()
      if (term) first?.click()
    } else if (event.key === 'Tab') event.preventDefault()
  }
  const toField = (event: KeyboardEvent<HTMLDivElement>) => {
    const input = field()
    if (!input || event.target === input) return
    const typed =
      event.key.length === 1 &&
      event.key !== ' ' &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.altKey
    const first = box.current?.parentElement?.querySelector<HTMLElement>(MENU_ITEM)
    if (!typed && !(event.key === 'ArrowUp' && event.target === first)) return
    event.preventDefault()
    event.stopPropagation()
    if (typed) setQuery((current) => current + event.key)
    input.focus()
  }
  return (
    <DropdownMenu.SubContent
      className={described(items, 'pattern-menu__sub')}
      sideOffset={overlap?.offset}
      style={overlap && { width: overlap.width }}
      onKeyDownCapture={toField}
      onEscapeKeyDown={(event) => {
        if (!query) return
        event.preventDefault()
        setQuery('')
        requestAnimationFrame(() => field()?.focus())
      }}
    >
      <div ref={box} className="tw:px-1 tw:pb-2" onKeyDown={onKeyDown}>
        <SearchInput
          type="search"
          placeholder={label}
          aria-label={label}
          autoComplete="off"
          value={query}
          disableDebounce
          onValueChange={setQuery}
        />
      </div>
      {shown.length > 0 ? (
        <Entries items={shown} onKeepFocus={onKeepFocus} onDone={onDone} />
      ) : (
        <DropdownMenu.Label>{`Nothing matches “${term}”.`}</DropdownMenu.Label>
      )}
    </DropdownMenu.SubContent>
  )
}

export function OverflowMenu({
  label,
  tooltip,
  items,
  variant = 'secondary',
  trigger,
  align = 'end',
  open: openProp,
  onOpenChange,
  header,
}: OverflowMenuProps) {
  const keepFocus = useRef(false)
  const [ownOpen, setOwnOpen] = useState(false)
  const open = openProp ?? ownOpen
  const setOpen = (next: boolean) => {
    setOwnOpen(next)
    onOpenChange?.(next)
  }
  if (items.length === 0 && !header) return null
  const safe = items.filter((item) => !item.danger)
  const danger = items.filter((item) => item.danger)
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger asChild>
        {trigger ?? (
          <IconButton variant={variant} size="icon" label={label} tooltip={tooltip}>
            <EllipsisIcon aria-hidden size={16} />
          </IconButton>
        )}
      </DropdownMenu.Trigger>
      <DropdownMenu.Content
        align={align}
        className={described(safe)}
        data-row-activate-ignore
        onCloseAutoFocus={(event) => {
          if (keepFocus.current || openDialogShown()) event.preventDefault()
          keepFocus.current = false
        }}
      >
        {header}
        {header && items.length > 0 && <DropdownMenu.Separator />}
        <Entries
          items={safe}
          onKeepFocus={() => {
            keepFocus.current = true
          }}
          onDone={() => setOpen(false)}
        />
        {safe.length > 0 && danger.length > 0 && <DropdownMenu.Separator />}
        {danger.map((item, i) => (
          <Item
            key={`danger-${i}`}
            item={item}
            onKeepFocus={() => {
              keepFocus.current = true
            }}
            onDone={() => setOpen(false)}
          />
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function openDialogShown(): boolean {
  return [...document.querySelectorAll('[role="dialog"], [role="alertdialog"]')].some(
    (dialog) => dialog.getClientRects().length > 0,
  )
}
