import { Command } from '@keboola/design'
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import './CommandMenu.css'

export interface CommandMenuItem {
  id: string
  label: string
  group: string
  icon?: ReactNode
  hint?: string
  disabledReason?: string
}

export interface CommandMenuAnchor {
  left: number
  top: number
  bottom: number
}

export interface CommandMenuProps {
  id?: string
  owner?: HTMLElement | null
  label: string
  items: CommandMenuItem[]
  active: string | null
  onActive: (id: string) => void
  onPick: (id: string) => void
  anchor: CommandMenuAnchor
  emptyText: string
  footer?: ReactNode
}

const GAP = 6
const EDGE = 16
const MAX_LIST = 560

export function nextCommand(
  items: CommandMenuItem[],
  active: string | null,
  step: 1 | -1,
): string | null {
  const open = items.filter((item) => !item.disabledReason)
  if (open.length === 0) return null
  const at = open.findIndex((item) => item.id === active)
  if (at < 0) return (step === 1 ? open[0] : open[open.length - 1])?.id ?? null
  return open[(at + step + open.length) % open.length]?.id ?? null
}

function viewport() {
  const view = window.visualViewport
  return view
    ? { top: view.offsetTop, height: view.height, width: view.width }
    : { top: 0, height: window.innerHeight, width: window.innerWidth }
}

export function CommandMenu({
  id,
  owner,
  label,
  items,
  active,
  onActive,
  onPick,
  anchor,
  emptyText,
  footer,
}: CommandMenuProps) {
  const box = useRef<HTMLDivElement>(null)
  const [place, setPlace] = useState<{ left: number; top: number; listMax: number } | null>(null)

  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const list = el.querySelector<HTMLElement>('.command-menu__list')
    const { width } = el.getBoundingClientRect()
    const content = list?.querySelector<HTMLElement>('[data-radix-scroll-area-viewport]') ?? list
    const listHeight = content?.scrollHeight ?? 0
    const chrome = el.getBoundingClientRect().height - (list?.getBoundingClientRect().height ?? 0)
    const full = chrome + Math.min(listHeight, MAX_LIST)
    const view = viewport()
    const below = anchor.bottom + GAP
    const roomBelow = view.top + view.height - EDGE - below
    const roomAbove = anchor.top - GAP - (view.top + EDGE)
    const downward = full <= roomBelow || roomBelow >= roomAbove
    const room = downward ? roomBelow : roomAbove
    const height = Math.min(full, room)
    const top = downward ? below : anchor.top - GAP - height
    const left = Math.max(EDGE, Math.min(anchor.left, view.width - EDGE - width))
    setPlace({ left, top, listMax: Math.max(80, Math.min(MAX_LIST, height - chrome)) })
  }, [anchor.left, anchor.top, anchor.bottom, items.length])

  useLayoutEffect(() => {
    if (!active) return
    box.current
      ?.querySelector<HTMLElement>(`[data-command-id="${CSS.escape(active)}"]`)
      ?.scrollIntoView({ block: 'nearest' })
  }, [active])

  useEffect(() => {
    if (!owner) return
    const list = box.current?.querySelector<HTMLElement>('[cmdk-list]')
    const option = active
      ? box.current?.querySelector<HTMLElement>(`[data-command-id="${CSS.escape(active)}"]`)
      : null
    if (list?.id) owner.setAttribute('aria-controls', list.id)
    if (option?.id) owner.setAttribute('aria-activedescendant', option.id)
    else owner.removeAttribute('aria-activedescendant')
    return () => {
      owner.removeAttribute('aria-controls')
      owner.removeAttribute('aria-activedescendant')
    }
  }, [owner, active, items])

  const groups = [...new Set(items.map((item) => item.group))]
  const open = items.filter((item) => !item.disabledReason)
  const at = open.findIndex((item) => item.id === active)
  const spoken =
    at >= 0
      ? `${open[at]?.label}, ${at + 1} of ${open.length}`
      : items.length === 0
        ? 'No matches'
        : ''
  return createPortal(
    <div
      ref={box}
      id={id}
      className="command-menu"
      style={
        place
          ? ({
              left: place.left,
              top: place.top,
              '--command-menu-list-max': `${place.listMax}px`,
            } as CSSProperties)
          : { left: anchor.left, top: anchor.bottom + GAP, visibility: 'hidden' }
      }
      onMouseDown={(event) => event.preventDefault()}
    >
      <Command
        compact
        label={label}
        shouldFilter={false}
        value={active ?? ''}
        onValueChange={(next) => {
          if (next) onActive(next)
        }}
      >
        <Command.Content>
          <Command.List className="command-menu__list">
            {items.length === 0 && <p className="command-menu__empty">{emptyText}</p>}
            {groups.map((group) => (
              <Command.Group key={group} heading={group}>
                {items
                  .filter((item) => item.group === group)
                  .map((item) => (
                    <Command.Item
                      key={item.id}
                      value={item.id}
                      data-command-id={item.id}
                      icon={item.icon}
                      disabled={!!item.disabledReason}
                      onSelect={() => onPick(item.id)}
                    >
                      {item.disabledReason ? (
                        <span className="command-menu__stack">
                          <span className="command-menu__label">{item.label}</span>
                          <span className="command-menu__reason">{item.disabledReason}</span>
                        </span>
                      ) : (
                        <>
                          <span className="command-menu__label">{item.label}</span>
                          {item.hint && <span className="command-menu__hint">{item.hint}</span>}
                        </>
                      )}
                    </Command.Item>
                  ))}
              </Command.Group>
            ))}
          </Command.List>
        </Command.Content>
      </Command>
      {footer && <div className="command-menu__footer">{footer}</div>}
      <span className="tw:sr-only" role="status" aria-live="polite">
        {spoken}
      </span>
    </div>,
    document.body,
  )
}
