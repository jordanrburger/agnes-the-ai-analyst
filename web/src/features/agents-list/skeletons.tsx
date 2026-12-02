import { Button } from '@keboola/design'
import { useLayoutEffect, useRef } from 'react'
import { PlusIcon, SlidersHorizontal } from '@keboola/design/icons'
import { chatColumn } from '../../patterns/ChatThread'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { ListRow } from '../../patterns/ListRow'
import { SkeletonShape, SkeletonText, type SkeletonTextWidth } from '../../patterns/PageSkeleton'
import { readSimpleDisplay, SIMPLE_DISPLAY_KEY } from './simpleDisplay'

export const LIST_ROWS_DEFAULT = 5
const LIST_ROWS_MAX = 12
const LIST_ROWS_KEY = 'agnes.agents.listRows'
const ROW_TITLES: SkeletonTextWidth[] = [60, 50, 70, 60, 70, 40, 60, 50]
const ROW_SUBS: (SkeletonTextWidth | null)[] = [80, 70, 70, null, 80, null, 70, null]

export function rememberListRows(count: number) {
  try {
    window.localStorage.setItem(LIST_ROWS_KEY, String(Math.min(count, LIST_ROWS_MAX)))
  } catch {
    return
  }
}

export function rememberedListRows(): number {
  try {
    const raw = window.localStorage.getItem(LIST_ROWS_KEY)
    const value = raw === null ? Number.NaN : Number(raw)
    return Number.isInteger(value) && value >= 0
      ? Math.min(value, LIST_ROWS_MAX)
      : LIST_ROWS_DEFAULT
  } catch {
    return LIST_ROWS_DEFAULT
  }
}

export function rememberedPanelClosed(): boolean {
  try {
    return window.localStorage.getItem('agnes.agent-conversation.panel') === 'closed'
  } catch {
    return false
  }
}

const noop = () => undefined
const HEADER_META_KEY = 'agnes.agents.headerMeta'
const HEADER_META_MAX = 50

interface HeaderMeta {
  last: boolean
  ids: Record<string, boolean>
}

function readHeaderMeta(): HeaderMeta | null {
  try {
    const raw = window.localStorage.getItem(HEADER_META_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<HeaderMeta>
    return { last: parsed.last === true, ids: parsed.ids ?? {} }
  } catch {
    return null
  }
}

export function headerMetaFor(agentRef?: string | null): boolean {
  const stored = readHeaderMeta()
  if (!stored) return true
  return (agentRef ? stored.ids[agentRef] : undefined) ?? stored.last
}

export function rememberHeaderMeta(agentRefs: readonly string[], has: boolean) {
  try {
    const stored = readHeaderMeta() ?? { last: has, ids: {} }
    const ids = Object.fromEntries(
      Object.entries(stored.ids)
        .filter(([key]) => !agentRefs.includes(key))
        .slice(-(HEADER_META_MAX - agentRefs.length)),
    )
    for (const ref of agentRefs) ids[ref] = has
    window.localStorage.setItem(HEADER_META_KEY, JSON.stringify({ last: has, ids }))
  } catch {
    return
  }
}

export function openFromLocation(): string | null {
  try {
    return new URLSearchParams(window.location.search).get('open')
  } catch {
    return null
  }
}

export function displayFromLocation(): boolean {
  try {
    const bootstrap = document.getElementById('agnes-bootstrap')?.textContent ?? '{}'
    if (
      (JSON.parse(bootstrap) as { switches?: Record<string, unknown> }).switches
        ?.simple_agents_list === true
    )
      return true
    const view = new URLSearchParams(window.location.search).get('view')
    return view !== 'scheduled' && view !== 'templates'
  } catch {
    return true
  }
}

export function compactFromLocation(): boolean {
  try {
    return (
      readSimpleDisplay(Object.fromEntries(new URLSearchParams(window.location.search))).preview ===
      false
    )
  } catch {
    return false
  }
}

export const AGENTS_SHAPE_SCRIPT = `(function(){try{var s=document.currentScript.parentElement;var q=new URLSearchParams(location.search),d=['order','topics','done','preview'].some(function(k){return q.has(k)})?q.get('preview'):(JSON.parse(localStorage.getItem('${SIMPLE_DISPLAY_KEY}')||'{}')||{}).preview;if(d==='hide')s.setAttribute('data-compact','');var w=q.get('view'),b=document.getElementById('agnes-bootstrap'),sl=b&&(JSON.parse(b.textContent||'{}').switches||{}).simple_agents_list===true;if(!sl&&(w==='scheduled'||w==='templates'))s.setAttribute('data-no-display','');var raw=localStorage.getItem('${LIST_ROWS_KEY}');var n=raw===null?${LIST_ROWS_DEFAULT}:Number(raw);if(Number.isInteger(n)&&n>=0){s.querySelectorAll('[data-skeleton-row]').forEach(function(r,i){if(i>=n)r.remove()})}if(localStorage.getItem('agnes.agent-conversation.panel')==='closed')s.setAttribute('data-panel','closed');var t=s.getBoundingClientRect().top+window.scrollY;s.style.setProperty('--split-view-height','max(240px, calc(100dvh - '+t+'px))');var o=new URLSearchParams(location.search).get('open');if(o)s.setAttribute('data-open','');var m=JSON.parse(localStorage.getItem('${HEADER_META_KEY}')||'null');if(m){var v=o&&m.ids&&o in m.ids?m.ids[o]:m.last;if(v===false)s.setAttribute('data-no-meta','')}}catch(e){}})()`

function Line({ width, height = 'xxs' }: { width: SkeletonTextWidth; height?: 'xxs' | 'xs' }) {
  return <SkeletonText width={width} size={height === 'xs' ? 'title' : 'line'} />
}

function Face({ size }: { size: 'avatar' | 'hero' }) {
  return <SkeletonShape size={size} round />
}

function Block({ size }: { size: 'icon' | 'button' | 'chip' }) {
  return <SkeletonShape size={size} />
}

function SkeletonRow({ index }: { index: number }) {
  const sub = ROW_SUBS[index % ROW_SUBS.length]
  return (
    <div data-skeleton-row>
      <ListRow
        interactive={false}
        clamp={1}
        mark={<Face size="avatar" />}
        title={<Line width={ROW_TITLES[index % ROW_TITLES.length] ?? 60} />}
        sub={sub ? <Line width={sub} /> : undefined}
      />
    </div>
  )
}

export function AgentListSkeleton({
  rows = LIST_ROWS_DEFAULT,
  label,
  compact = false,
}: {
  rows?: number
  label?: string
  compact?: boolean
}) {
  return (
    <div
      className="agents-skeleton__list"
      role={label ? 'status' : undefined}
      data-compact={compact ? '' : undefined}
    >
      {label ? <span className="tw:sr-only">{label}</span> : null}
      <div className="agents-simple__agnes" aria-hidden="true">
        <ListRow
          interactive={false}
          size="hero"
          mark={<Face size="hero" />}
          title={<Line width={30} height="xs" />}
          sub={<Line width={50} />}
        />
      </div>
      <section className="agents-simple__list" aria-hidden="true">
        {Array.from({ length: rows }, (_, i) => (
          <SkeletonRow key={i} index={i} />
        ))}
      </section>
    </div>
  )
}

export function ConversationSkeleton({
  header = true,
  meta = false,
}: {
  header?: boolean
  meta?: boolean
}) {
  return (
    <div className="agents-skeleton__conversation" aria-hidden="true">
      {header ? (
        <div className="chat-gutter agents-skeleton__head">
          <div className="chat-thread-header">
            <div className="chat-thread-header__leading agents-skeleton__back">
              <Block size="button" />
            </div>
            <div className="chat-thread-header__who">
              <span className="chat-thread-header__title">
                <Line width={40} height="xs" />
              </span>
              {meta ? (
                <span className="chat-thread-header__sub">
                  <Line width={50} />
                </span>
              ) : null}
            </div>
            <div className="chat-thread-header__actions">
              <Block size="icon" />
              <Block size="icon" />
            </div>
          </div>
        </div>
      ) : null}
      <div className="agents-skeleton__transcript">
        <div className="chat-gutter agents-skeleton__thread" style={chatColumn}>
          <div className="agents-skeleton__bubble">
            <Line width={100} />
          </div>
          <div className="agents-skeleton__answer">
            <Line width={100} />
            <Line width={90} />
            <Line width={90} />
            <Line width={50} />
          </div>
          <div className="agents-skeleton__bubble agents-skeleton__bubble--short">
            <Line width={100} />
          </div>
          <div className="agents-skeleton__answer">
            <Line width={90} />
            <Line width={70} />
          </div>
        </div>
      </div>
      <div className="chat-gutter agents-skeleton__foot" style={chatColumn}>
        <div className="agents-skeleton__composer">
          <Block size="icon" />
          <Line width={40} />
          <span className="agents-skeleton__composer-end">
            <Block size="chip" />
            <Block size="button" />
          </span>
        </div>
      </div>
    </div>
  )
}

function CardSkeleton({ lines }: { lines: SkeletonTextWidth[] }) {
  return (
    <div className="agents-skeleton__card">
      <div className="agents-skeleton__card-head">
        <Line width={30} />
      </div>
      <div className="agents-skeleton__card-body">
        {lines.map((width, i) => (
          <Line key={i} width={width} />
        ))}
      </div>
    </div>
  )
}

export function PanelSkeleton() {
  return (
    <div className="agents-skeleton__panel" aria-hidden="true">
      <CardSkeleton lines={[40, 90, 30, 90, 80]} />
      <CardSkeleton lines={[70, 50]} />
      <CardSkeleton lines={[20, 90, 80, 80]} />
    </div>
  )
}

export function AgentsPageSkeleton({
  rows = LIST_ROWS_MAX,
  panelClosed = false,
  meta = true,
  open = false,
  compact = false,
  display = true,
}: {
  rows?: number
  panelClosed?: boolean
  meta?: boolean
  open?: boolean
  compact?: boolean
  display?: boolean
}) {
  const ref = useRef<HTMLDivElement | null>(null)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const top = el.getBoundingClientRect().top + window.scrollY
    el.style.setProperty('--split-view-height', `max(240px, calc(100dvh - ${top}px))`)
  }, [])
  return (
    <div
      ref={ref}
      className="split-view agents-skeleton"
      data-list-width="narrow"
      data-panel={panelClosed ? 'closed' : undefined}
      data-open={open ? '' : undefined}
      data-no-meta={meta ? undefined : ''}
      data-compact={compact ? '' : undefined}
      data-no-display={display ? undefined : ''}
      data-page-skeleton
      role="status"
    >
      <span className="tw:sr-only">Loading agents…</span>
      <div className="split-view__column split-view__column--list" aria-hidden="true" inert>
        <div className="agents-split__list">
          <ListPaneHeader
            title="Agents"
            actions={
              <>
                <Button
                  type="button"
                  variant="invisible"
                  size="icon-sm"
                  aria-label="Display"
                  className="agents-skeleton__display"
                >
                  <SlidersHorizontal aria-hidden size={16} />
                </Button>
                <Button type="button" variant="invisible" size="icon-sm" aria-label="New agent">
                  <PlusIcon aria-hidden size={16} />
                </Button>
              </>
            }
            search={{
              label: 'Search agents',
              placeholder: 'Search agents…',
              value: '',
              onChange: noop,
              collapsible: true,
            }}
          />
          <div className="agents-split__scroll agents-simple">
            <AgentListSkeleton rows={rows} />
          </div>
        </div>
      </div>
      <div className="split-view__column split-view__column--pane" aria-hidden="true">
        <ConversationSkeleton meta />
      </div>
      <div className="agents-skeleton__aside" aria-hidden="true">
        <PanelSkeleton />
      </div>
    </div>
  )
}
