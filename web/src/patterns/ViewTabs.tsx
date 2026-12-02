import { Button, Tooltip, TooltipProvider } from '@keboola/design'
import { DropdownMenu } from './DropdownMenu'
import { Check, ChevronDown, Layers, Pencil, Plus } from '@keboola/design/icons'
import { useRouter } from '@tanstack/react-router'
import {
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from 'react'
import { AppLink } from './AppLink'
import { formatNumber } from './numberFormat'
import { GooPill } from './Segmented'
import { useLookNext } from './look'
import { useNarrow } from './useNarrow'

export interface ViewTab {
  id: string
  label: string
  count?: number
  countTone?: 'info'
  href: string
  hint?: string
  changed?: boolean
  saved?: boolean
}

export interface ViewPlace {
  id: string
  label: string
  hint?: string
  icon: ReactNode
  href: string
}

export interface ViewTabsProps {
  views: readonly ViewTab[]
  activeId: string | null
  places?: readonly ViewPlace[]
  activePlaceId?: string | null
  onNew?: () => void
  newDisabled?: boolean
  onEdit?: (id: string) => void
  onSelect?: (id: string, kind: 'view' | 'place') => void
  compact?: boolean
  narrow?: boolean
  description?: ReactNode
}

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return !(
    event.defaultPrevented ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey ||
    event.button !== 0
  )
}

function ChangedDot({ name }: { name: string }) {
  return (
    <span
      role="img"
      aria-label={`${name} has unsaved changes`}
      className="tw:inline-block tw:size-1.5 tw:shrink-0 tw:rounded-full"
      style={{ background: 'var(--ds-accent)' }}
    />
  )
}

function ViewLabel({ view }: { view: ViewTab }) {
  return (
    <>
      <span className="tw:max-w-40 tw:truncate" title={view.hint ? undefined : view.label}>
        {view.label}
      </span>
      {view.count !== undefined && (
        <span className="tab-strip__n" data-tone={view.countTone}>
          {formatNumber(view.count)}
        </span>
      )}
      {view.changed && <ChangedDot name={view.label} />}
    </>
  )
}

function Tab({
  href,
  active,
  icon,
  label,
  hint,
  place = false,
  children,
  onOpen,
}: {
  href: string
  active: boolean
  icon?: ReactNode
  label?: string
  hint?: string
  place?: boolean
  children?: ReactNode
  onOpen?: () => void
}) {
  const className = ['tab-strip__item', place ? 'tab-strip__place' : '', active ? 'is-active' : '']
    .filter(Boolean)
    .join(' ')
  const current = active ? ('page' as const) : undefined
  const tip = place ? (label ?? hint) : hint
  const title = tip ? undefined : (label ?? hint)
  const link = !onOpen ? (
    <AppLink
      href={href}
      className={className}
      aria-label={label}
      title={title}
      aria-current={current}
    >
      {icon}
      {children}
    </AppLink>
  ) : (
    <a
      href={href}
      aria-label={label}
      title={title}
      className={className}
      aria-current={current}
      onClick={(event) => {
        if (!isPlainClick(event)) return
        event.preventDefault()
        onOpen()
      }}
    >
      {icon}
      {children}
    </a>
  )
  if (!tip) return link
  return (
    <Tooltip tooltip={tip} triggerAsChild>
      {link}
    </Tooltip>
  )
}

function useFit(
  container: RefObject<HTMLElement | null>,
  measure: RefObject<HTMLElement | null>,
  builtinCount: number,
  key: string,
): { builtins: number; views: number; full: number } {
  const [fit, setFit] = useState({ builtins: builtinCount, views: 0, full: 0 })
  useLayoutEffect(() => {
    const box = container.current
    const ruler = measure.current
    if (!box || !ruler) return
    const compute = () => {
      const widths = Array.from(ruler.children).map((el) => (el as HTMLElement).offsetWidth)
      const full = widths.slice(0, builtinCount).reduce((sum, w) => sum + w + 2, 8)
      if (getComputedStyle(box).flexShrink === '0') {
        setFit((prev) =>
          prev.builtins === builtinCount && prev.views === 0 && prev.full === full
            ? prev
            : { builtins: builtinCount, views: 0, full },
        )
        return
      }
      if (box.clientWidth === 0) {
        setFit({ builtins: builtinCount, views: widths.length - builtinCount, full })
        return
      }
      let room = box.clientWidth - 4
      let builtins = 0
      let views = 0
      for (const [i, width] of widths.entries()) {
        if (width > room) break
        room -= width
        if (i < builtinCount) builtins += 1
        else views += 1
      }
      setFit((prev) =>
        prev.builtins === builtins && prev.views === views && prev.full === full
          ? prev
          : { builtins, views, full },
      )
    }
    compute()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(compute)
    observer.observe(box)
    return () => observer.disconnect()
  }, [container, measure, builtinCount, key])
  return fit
}

function ViewTabsBody({
  views,
  activeId,
  places = [],
  activePlaceId = null,
  onNew,
  newDisabled = false,
  onEdit,
  onSelect,
  compact = false,
  narrow: narrowProp,
}: ViewTabsProps) {
  const lookNext = useLookNext()
  const phone = useNarrow()
  const narrow = narrowProp ?? (lookNext ? phone : false)
  const router = useRouter({ warn: false })
  const boxRef = useRef<HTMLDivElement | null>(null)
  const rulerRef = useRef<HTMLDivElement | null>(null)
  const builtins = views.filter((v) => !v.saved)
  const saved = views.filter((v) => v.saved)
  const ordered = [...builtins, ...saved]
  const fit = useFit(
    boxRef,
    rulerRef,
    builtins.length,
    ordered.map((v) => `${v.id}:${v.label}:${v.count ?? ''}:${v.changed ? 1 : 0}`).join('|') +
      String(compact),
  )
  const open = (view: ViewTab) => {
    if (onSelect) onSelect(view.id, 'view')
    else if (router) void router.navigate({ href: view.href, resetScroll: false })
    else window.location.assign(view.href)
  }
  const openPlace = (place: ViewPlace) => {
    if (onSelect) onSelect(place.id, 'place')
    else if (router) void router.navigate({ href: place.href, resetScroll: false })
    else window.location.assign(place.href)
  }
  const tabOpener = (view: ViewTab) => (onSelect ? () => onSelect(view.id, 'view') : undefined)
  const placeOpener = (place: ViewPlace) =>
    onSelect ? () => onSelect(place.id, 'place') : undefined

  const activeSaved = saved.find((v) => v.id === activeId)
  const activeBuiltin = builtins.find((v) => v.id === activeId)
  const firstBuiltins = builtins.slice(0, fit.builtins)
  const shownBuiltins =
    activeBuiltin && !firstBuiltins.includes(activeBuiltin)
      ? [...firstBuiltins.slice(0, Math.max(0, firstBuiltins.length - 1)), activeBuiltin]
      : firstBuiltins
  const hiddenBuiltins = builtins.filter((v) => !shownBuiltins.includes(v))
  const inline = compact || hiddenBuiltins.length > 0 ? [] : saved.slice(0, fit.views)
  const more = saved.filter((v) => !inline.includes(v))
  const activeInMore = activeSaved !== undefined && more.includes(activeSaved)
  const menuCount = hiddenBuiltins.length + more.length
  const activePlace = places.find((p) => p.id === activePlaceId)

  if (narrow) {
    const current = activeSaved?.label ?? activeBuiltin?.label ?? activePlace?.label ?? 'Views'
    const currentView = activeSaved ?? activeBuiltin
    const mark = (on: boolean) => (on ? <Check aria-hidden size={14} /> : null)
    return (
      <nav aria-label="Views" className="tw:mb-4 tw:flex tw:items-center tw:gap-2">
        <DropdownMenu>
          <DropdownMenu.Trigger asChild>
            <Button type="button" variant="secondary" size="small" aria-label={`View: ${current}`}>
              {activeSaved ? <Layers aria-hidden size={14} /> : null}
              <span className="tw:max-w-56 tw:truncate">{current}</span>
              {currentView?.changed && <ChangedDot name={current} />}
              <ChevronDown aria-hidden size={14} />
            </Button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Content align="start">
            {builtins.map((view) => (
              <DropdownMenu.Item key={view.id} onSelect={() => open(view)}>
                <ViewLabel view={view} />
                {mark(view.id === activeId)}
              </DropdownMenu.Item>
            ))}
            {saved.length > 0 && <DropdownMenu.Separator />}
            {saved.map((view) => (
              <DropdownMenu.Item key={view.id} onSelect={() => open(view)}>
                <Layers aria-hidden size={14} />
                <ViewLabel view={view} />
                {mark(view.id === activeId)}
              </DropdownMenu.Item>
            ))}
            {places.length > 0 && <DropdownMenu.Separator />}
            {places.map((place) => (
              <DropdownMenu.Item key={place.id} onSelect={() => openPlace(place)}>
                {place.icon}
                {place.label}
                {mark(activeId === null && place.id === activePlaceId)}
              </DropdownMenu.Item>
            ))}
            {onNew && lookNext && (
              <>
                <DropdownMenu.Separator />
                <DropdownMenu.Item disabled={newDisabled} onSelect={onNew}>
                  <Plus aria-hidden size={14} />
                  New view
                </DropdownMenu.Item>
              </>
            )}
          </DropdownMenu.Content>
        </DropdownMenu>
        {activeSaved && onEdit && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-label={`Edit view ${activeSaved.label}`}
            onClick={() => onEdit(activeSaved.id)}
          >
            <Pencil aria-hidden size={14} />
          </Button>
        )}
        {onNew && !lookNext && (
          <Button type="button" variant="invisible" size="small" onClick={onNew}>
            <Plus aria-hidden size={14} />
            New view
          </Button>
        )}
      </nav>
    )
  }

  return (
    <nav
      aria-label="Views"
      className="tab-strip tw:relative tw:items-center"
      style={{ flexWrap: 'nowrap' }}
    >
      <div
        ref={boxRef}
        className="view-slices tw:flex tw:min-w-0 tw:flex-1 tw:items-center tw:overflow-hidden"
        style={lookNext && fit.full ? { flexBasis: fit.full } : undefined}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return
          const links = [...event.currentTarget.querySelectorAll<HTMLElement>('.tab-strip__item')]
          const at = links.indexOf(document.activeElement as HTMLElement)
          if (at < 0) return
          event.preventDefault()
          const next =
            links[(at + (event.key === 'ArrowRight' ? 1 : -1) + links.length) % links.length]
          next?.focus()
        }}
      >
        <GooPill selector='[aria-current="page"]' attribute="aria-current" />
        {shownBuiltins.map((view) => (
          <span key={view.id} className="tw:flex tw:shrink-0">
            <Tab
              href={view.href}
              active={activeId === view.id}
              hint={view.hint}
              onOpen={tabOpener(view)}
            >
              <ViewLabel view={view} />
            </Tab>
          </span>
        ))}
        {inline.map((view) => {
          const active = activeId === view.id
          return (
            <span key={view.id} className="tw:group tw:flex tw:shrink-0 tw:items-center">
              <Tab
                href={view.href}
                active={active}
                icon={<Layers aria-hidden size={14} />}
                onOpen={tabOpener(view)}
              >
                <ViewLabel view={view} />
              </Tab>
              {active && onEdit && (
                <Tooltip tooltip="Edit view" triggerAsChild>
                  <Button
                    type="button"
                    variant="invisible"
                    size="icon-xs"
                    className="tw:opacity-0 tw:group-hover:opacity-100 tw:group-focus-within:opacity-100 tw:focus-visible:opacity-100"
                    aria-label={`Edit view ${view.label}`}
                    onClick={() => onEdit(view.id)}
                  >
                    <Pencil aria-hidden className="tw:size-3" />
                  </Button>
                </Tooltip>
              )}
            </span>
          )
        })}
      </div>
      <div className="tw:flex tw:shrink-0 tw:items-center">
        {menuCount > 0 && (
          <DropdownMenu>
            <DropdownMenu.Trigger asChild>
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label={
                  activeInMore
                    ? `More views (${menuCount}), including the open view ${activeSaved.label}`
                    : `More views (${menuCount})`
                }
                style={activeInMore ? { color: 'var(--ds-accent-text)' } : undefined}
              >
                {activeInMore && <Layers aria-hidden size={14} />}
                {inline.length > 0 || shownBuiltins.length > 0
                  ? `${menuCount} more`
                  : `Views (${menuCount})`}
                {activeInMore && activeSaved.changed && <ChangedDot name={activeSaved.label} />}
                <ChevronDown aria-hidden size={14} />
              </Button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Content align="start">
              {hiddenBuiltins.map((view) => (
                <DropdownMenu.Item key={view.id} onSelect={() => open(view)}>
                  <ViewLabel view={view} />
                </DropdownMenu.Item>
              ))}
              {hiddenBuiltins.length > 0 && more.length > 0 && <DropdownMenu.Separator />}
              {more.map((view) => (
                <DropdownMenu.Item key={view.id} onSelect={() => open(view)}>
                  <Layers aria-hidden size={14} />
                  <ViewLabel view={view} />
                  {view.id === activeId && <Check aria-hidden size={14} />}
                </DropdownMenu.Item>
              ))}
              {activeInMore && onEdit && (
                <>
                  <DropdownMenu.Separator />
                  <DropdownMenu.Item onSelect={() => onEdit(activeSaved.id)}>
                    <Pencil aria-hidden size={14} />
                    Edit “{activeSaved.label}”
                  </DropdownMenu.Item>
                </>
              )}
            </DropdownMenu.Content>
          </DropdownMenu>
        )}
        {onNew && (
          <Tooltip tooltip="New view from the current filters" triggerAsChild>
            <Button
              type="button"
              variant="invisible"
              size="small"
              aria-label="New view"
              onClick={onNew}
            >
              <Plus aria-hidden size={16} />
            </Button>
          </Tooltip>
        )}
        {!onNew && newDisabled && (
          <Button type="button" variant="invisible" size="small" aria-label="New view" disabled>
            <Plus aria-hidden size={16} />
          </Button>
        )}
        {places.length > 0 && (
          <span
            aria-hidden
            className="tw:mx-2 tw:h-5"
            style={{ borderLeft: '1px solid var(--ds-border)' }}
          />
        )}
        {places.map((place) => {
          const active = activeId === null && place.id === activePlaceId
          const iconOnly = compact && !(active && lookNext)
          return (
            <Tab
              key={place.id}
              href={place.href}
              active={active}
              icon={place.icon}
              label={iconOnly ? place.label : undefined}
              hint={place.hint}
              place={lookNext}
              onOpen={placeOpener(place)}
            >
              {iconOnly ? null : place.label}
            </Tab>
          )
        })}
      </div>
      <div
        aria-hidden
        className="tw:pointer-events-none tw:absolute tw:overflow-hidden"
        style={{ visibility: 'hidden', left: 0, top: 0, width: 0, height: 0 }}
      >
        <div ref={rulerRef} className="tw:flex" style={{ width: 'max-content' }}>
          {ordered.map((view) => (
            <span key={view.id} className="tab-strip__item">
              {view.saved && <Layers size={14} />}
              <ViewLabel view={view} />
              {view.saved && <span className="tw:inline-block tw:w-6" />}
            </span>
          ))}
        </div>
      </div>
    </nav>
  )
}

export function ViewTabs({ description, ...props }: ViewTabsProps) {
  if (!description) {
    return (
      <TooltipProvider>
        <ViewTabsBody {...props} />
      </TooltipProvider>
    )
  }
  return (
    <TooltipProvider>
      <div className="view-tabs">
        <ViewTabsBody {...props} />
        <p className="view-tabs__description">{description}</p>
      </div>
    </TooltipProvider>
  )
}
