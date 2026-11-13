import { SearchInput, TooltipProvider } from '@keboola/design'
import { SearchIcon } from '@keboola/design/icons'
import {
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from 'react'
import { IconButton } from './IconButton'
import { useListTitleTag } from './PaneHost'
import './ListPaneHeader.css'
import { Segmented } from './Segmented'

export interface ListPaneTab {
  value: string
  label: string
  count?: number
  unread?: boolean
}

export interface ListPaneSearch {
  label: string
  placeholder: string
  value: string
  onChange: (value: string) => void
  collapsible?: boolean
}

export interface ListPaneHeaderProps {
  title: string
  menu?: ReactNode
  actions?: ReactNode
  tabs?: {
    label: string
    items: readonly ListPaneTab[]
    value: string
    onChange: (value: string, via: 'keyboard' | 'pointer') => void
  }
  fillViews?: boolean
  search?: ListPaneSearch
  phone?: boolean
}

const capped = (n: number) => (n > 99 ? '99+' : String(n))

function useEdges(ref: RefObject<HTMLElement | null>, key: string) {
  const [edges, setEdges] = useState({ start: false, end: false })
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const measure = () => {
      const start = el.scrollLeft > 1
      const end = el.scrollLeft + el.clientWidth < el.scrollWidth - 1
      setEdges((prev) => (prev.start === start && prev.end === end ? prev : { start, end }))
    }
    measure()
    el.addEventListener('scroll', measure, { passive: true })
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    observer?.observe(el)
    return () => {
      el.removeEventListener('scroll', measure)
      observer?.disconnect()
    }
  }, [ref, key])
  return edges
}

function PaneViews({
  tabs,
  fill,
  phone,
}: {
  tabs: NonNullable<ListPaneHeaderProps['tabs']>
  fill: boolean
  phone: boolean
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const via = useRef<'keyboard' | 'pointer'>('pointer')
  const edges = useEdges(scroller, tabs.items.map((t) => `${t.label}${t.count ?? ''}`).join('|'))
  const active = tabs.items.some((t) => t.value === tabs.value) ? tabs.value : tabs.items[0]?.value

  useLayoutEffect(() => {
    const el = scroller.current?.querySelector<HTMLElement>('[data-state="on"]')
    if (el && typeof el.scrollIntoView === 'function')
      el.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [active])

  return (
    <div
      ref={scroller}
      className="list-pane-header__views"
      data-list-tabs
      data-fill={fill || undefined}
      data-phone={phone || undefined}
      data-fade-start={edges.start || undefined}
      data-fade-end={edges.end || undefined}
      onKeyDownCapture={() => {
        via.current = 'keyboard'
      }}
      onPointerDownCapture={() => {
        via.current = 'pointer'
      }}
    >
      <Segmented
        type="single"
        size="small"
        aria-label={tabs.label}
        value={active}
        onValueChange={(v) => {
          if (v && v !== active) tabs.onChange(v, via.current)
        }}
      >
        {tabs.items.map((t) => (
          <Segmented.Item key={t.value} value={t.value}>
            <span className="list-pane-header__view">
              {t.label}
              {t.count ? <span className="list-pane-header__count">{capped(t.count)}</span> : null}
              {t.unread ? (
                <>
                  <span className="list-pane-header__dot" data-unread-dot aria-hidden />
                  <span className="tw:sr-only">, unread</span>
                </>
              ) : null}
            </span>
          </Segmented.Item>
        ))}
      </Segmented>
    </div>
  )
}

function SearchField({
  search,
  autoFocus,
  onCollapse,
}: {
  search: ListPaneSearch
  autoFocus: boolean
  onCollapse?: (returnFocus: boolean) => void
}) {
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== 'Escape' || !onCollapse) return
    event.preventDefault()
    event.stopPropagation()
    if (search.value === '') onCollapse(true)
    else search.onChange('')
  }
  return (
    <div className="list-pane-header__search">
      <SearchInput
        type="search"
        placeholder={search.placeholder}
        aria-label={search.label}
        autoComplete="off"
        autoFocus={autoFocus}
        value={search.value}
        disableDebounce
        allowClear
        onValueChange={search.onChange}
        onKeyDown={onKeyDown}
        onBlur={() => {
          if (search.value === '') onCollapse?.(false)
        }}
      />
    </div>
  )
}

function SearchToggle({
  label,
  expanded,
  onToggle,
}: {
  label: string
  expanded: boolean
  onToggle: () => void
}) {
  return (
    <IconButton
      variant="invisible"
      size="icon-sm"
      label={label}
      aria-expanded={expanded}
      data-search-toggle
      onMouseDown={(event) => {
        if (expanded) event.preventDefault()
      }}
      onClick={onToggle}
    >
      <SearchIcon aria-hidden size={16} />
    </IconButton>
  )
}

export function ListPaneHeader({
  title,
  menu,
  actions,
  tabs,
  fillViews = false,
  search,
  phone = false,
}: ListPaneHeaderProps) {
  const Title = useListTitleTag()
  const [expanded, setExpanded] = useState(false)
  const toggle = useRef<HTMLDivElement>(null)
  const root = useRef<HTMLDivElement>(null)
  const collapsible = search?.collapsible === true
  const searchShown = search != null && (!collapsible || expanded || search.value !== '')
  const collapse = (returnFocus: boolean) => {
    setExpanded(false)
    if (returnFocus)
      toggle.current?.querySelector<HTMLButtonElement>('[data-search-toggle]')?.focus()
  }
  return (
    <TooltipProvider>
      <div className="list-pane-header" data-phone={phone || undefined} ref={root}>
        <div className="list-pane-header__bar" data-list-header data-phone={phone || undefined}>
          <Title className="list-pane-header__title">{title}</Title>
          {menu}
          {actions || collapsible ? (
            <div className="list-pane-header__actions" data-header-actions ref={toggle}>
              {collapsible && search ? (
                <SearchToggle
                  label={search.label}
                  expanded={searchShown}
                  onToggle={() => {
                    if (!searchShown) setExpanded(true)
                    else if (search.value === '') collapse(true)
                    else
                      root.current?.querySelector<HTMLInputElement>('input[type=search]')?.focus()
                  }}
                />
              ) : null}
              {actions}
            </div>
          ) : null}
        </div>
        {tabs ? <PaneViews tabs={tabs} fill={fillViews} phone={phone} /> : null}
        {search && searchShown ? (
          <SearchField
            search={search}
            autoFocus={collapsible && expanded}
            onCollapse={collapsible ? collapse : undefined}
          />
        ) : null}
      </div>
    </TooltipProvider>
  )
}
