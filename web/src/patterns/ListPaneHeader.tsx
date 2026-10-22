import { SearchInput, TooltipProvider } from '@keboola/design'
import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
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

export function ListPaneHeader({
  title,
  menu,
  actions,
  tabs,
  fillViews = false,
  search,
  phone = false,
}: ListPaneHeaderProps) {
  return (
    <TooltipProvider>
      <div className="list-pane-header" data-phone={phone || undefined}>
        <div className="list-pane-header__bar" data-list-header data-phone={phone || undefined}>
          <h1 className="list-pane-header__title">{title}</h1>
          {menu}
          {actions ? (
            <div className="list-pane-header__actions" data-header-actions>
              {actions}
            </div>
          ) : null}
        </div>
        {tabs ? <PaneViews tabs={tabs} fill={fillViews} phone={phone} /> : null}
        {search ? (
          <div className="list-pane-header__search">
            <SearchInput
              type="search"
              variant="secondary"
              sizing="small"
              placeholder={search.placeholder}
              aria-label={search.label}
              autoComplete="off"
              value={search.value}
              disableDebounce
              allowClear
              onValueChange={search.onChange}
            />
          </div>
        ) : null}
      </div>
    </TooltipProvider>
  )
}
