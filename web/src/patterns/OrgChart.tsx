import { Button, Checkbox, Label, RadioGroup, ToggleGroup } from '@keboola/design'
import { Minus, Plus, X } from '@keboola/design/icons'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import { sessionFetch } from '../api/sessionExpiry'
import { BranchItem, BranchList } from './BranchList'
import { DialogShell } from './DialogShell'
import { IconButton } from './IconButton'
import { identityFor } from './identityColors'
import { KindGlyph } from './KindGlyph'
import { ListRow } from './ListRow'
import { formatNumber } from './numberFormat'
import { OrgChartMark } from './orgChartMark'
import { pluralize } from './pluralize'
import { ResourceChip } from './ResourceChip'
import { StateView } from './StateView'
import {
  TOO_LARGE_FOR_PNG,
  cropLayout,
  exportChoiceProblem,
  exportExtent,
  exportSelection,
  exportSize,
  initialsOf,
  layoutToSvg,
  type ExportCard,
  type ExportChoice,
  type ExportFrame,
  type ExportKey,
  type ExportPalette,
} from './orgChartExport'
import {
  FRAME_HEAD_LINES,
  METRICS,
  TOP_MORE_ID,
  initialScroll,
  layoutTrio,
  mixLayouts,
  type LayoutTrio,
  linkPath,
  moreId,
  pathExtent,
  pickAnchor,
  spatialTarget,
  stubCount,
  stubId,
  stubReach,
  type ChartBox,
  type ChartFrame,
  type NavDirection,
  type OrgChartDensity,
  type OrgChartLayout,
  type OrgChartNode,
  type OrgChartTree,
  type OrgChartDot,
} from './orgChartLayout'
import {
  anchoredView,
  clampView,
  MAX_ZOOM,
  MIN_ZOOM,
  detailWeights,
  type DetailWeights,
  fitReadable,
  fitView,
  flyView,
  minimapPoint,
  minimapScale,
  percent,
  revealView,
  viewFromScroll,
  visibleRect,
  zoomAt,
  zoomStep,
  type ChartView,
} from './orgChartView'
import { useChartGestures } from './useChartGestures'
import { useTeamGlide } from './orgChartGlide'
import './OrgChart.css'

export type {
  OrgChartDot,
  OrgChartGroup,
  OrgChartKind,
  OrgChartNode,
  OrgChartTree,
} from './orgChartLayout'

export interface OrgChartTop {
  moreLabel: string
  loadingLabel: string
  busy: boolean
  error?: string
  onMore: () => void
}

export interface OrgChartKeyRow {
  label: string
  main: string
  mainDark: string
  detail?: string
}

export interface OrgChartKey {
  title: string
  rows: readonly OrgChartKeyRow[]
}

export interface OrgChartProps {
  label: string
  tree: OrgChartTree
  isOpen: (id: string) => boolean
  onToggle: (id: string, open: boolean) => void
  onLoadMore: (id: string) => void
  loading: ReadonlySet<string>
  failed: ReadonlyMap<string, string>
  retryLabel: string
  path: ReadonlySet<string>
  active?: string
  start?: string
  resetKey: string
  stubs?: ReadonlyMap<string, readonly string[]>
  onStub?: (id: string) => void
  top?: OrgChartTop
  mine?: OrgChartMine
  exportName?: string
  summary?: ReactNode
  selected?: string
  exportAgentsLabel?: string
  exportKey?: OrgChartKey
  lensOn?: boolean
  fit?: boolean
  controls?: ReactNode
}

export interface OrgChartMine {
  id: string
  label: string
  onFar?: () => void
}

interface Parts {
  props: OrgChartProps
  layout: OrgChartLayout
  trio: LayoutTrio
  colour: boolean
  plain: boolean
}

const DIRECTIONS: Record<string, NavDirection> = {
  ArrowUp: 'up',
  ArrowDown: 'down',
  ArrowLeft: 'left',
  ArrowRight: 'right',
}

function unitInk(unit: string, dark: boolean): string {
  const color = identityFor(unit)
  return dark ? color.mainDark : color.main
}

function unitVars(unit: string): CSSProperties {
  const color = identityFor(unit)
  return { '--oc-main': color.main, '--oc-main-dark': color.mainDark } as CSSProperties
}

function dotVars(dot: OrgChartDot): CSSProperties {
  return { '--oc-main': dot.main, '--oc-main-dark': dot.mainDark } as CSSProperties
}

const TrioContext = createContext<LayoutTrio | undefined>(undefined)

function mixCss(far: number, mid: number, near: number): number | string {
  return far === mid && mid === near
    ? mid
    : `calc((${far} * var(--oc-wf) + ${mid} * var(--oc-wm) + ${near} * var(--oc-wn)) * 1px)`
}

function useBoxStyle(box: ChartBox | undefined): CSSProperties | undefined {
  const trio = useContext(TrioContext)
  if (!box) return undefined
  const mid = trio?.[1].byId.get(box.id) ?? box
  const far = trio?.[0].byId.get(box.id) ?? mid
  const near = trio?.[2].byId.get(box.id) ?? mid
  return {
    left: mixCss(far.x, mid.x, near.x),
    top: mixCss(far.y, mid.y, near.y),
    width: mixCss(far.w, mid.w, near.w),
    height: mixCss(far.h, mid.h, near.h),
  }
}

function dotCells(dots: readonly OrgChartDot[]): readonly (OrgChartDot | undefined)[] {
  if (!dots.some((dot) => dot.slot !== undefined)) return dots
  return Array.from({ length: Math.max(...dots.map((dot) => dot.slot ?? 0)) + 1 }, (_, slot) =>
    dots.find((dot) => dot.slot === slot),
  )
}

export function OrgChartDots({
  dots,
  more,
  label,
}: {
  dots: readonly OrgChartDot[]
  more?: number
  label?: string
}) {
  const cells = dotCells(dots)
  return (
    <span className="org-chart__dots">
      {cells.map((dot, index) =>
        dot ? (
          <span
            key={dot.id}
            className="org-chart__dot"
            aria-hidden
            title={dot.label}
            style={dotVars(dot)}
          />
        ) : (
          <span key={`empty-${index}`} className="org-chart__dot" data-empty="" aria-hidden />
        ),
      )}
      {more !== undefined && more > 0 && (
        <span className="org-chart__dots-more" aria-hidden={label ? true : undefined}>
          {`+${formatNumber(more)}`}
        </span>
      )}
      {label && <span className="tw:sr-only">{label}</span>}
    </span>
  )
}

function Card({ node, plain }: { node: OrgChartNode; plain: boolean }) {
  const slim = Boolean(node.slim) && node.childCount === 0 && !node.group
  const shared = {
    card: true as const,
    size: slim ? undefined : ('large' as const),
    clamp: plain || slim ? 1 : 2,
    'data-chart-id': node.id,
    mark: <OrgChartMark avatar={node.avatar} photoUrl={node.photoUrl} />,
    title: (
      <span className="org-chart__title">
        <span className="org-chart__name">{node.title}</span>
        {node.badges}
        {node.dots && node.dots.length > 0 && (
          <>
            {' '}
            <OrgChartDots dots={node.dots} more={node.dotsMore} label={node.dotsLabel} />
          </>
        )}
        {node.countsLabel && <span className="tw:sr-only">{`, ${node.countsLabel}`}</span>}
      </span>
    ),
    sub: slim ? undefined : node.details?.length ? (
      <>
        <span className="org-chart__role">{node.subtitle}</span>
        {node.details.map((line) => (
          <span key={line} className="org-chart__detail">
            {line}
          </span>
        ))}
      </>
    ) : (
      node.subtitle
    ),
    note: slim ? undefined : node.note,
    noteTone: node.noteTone,
    tooltip: node.tooltip,
  }
  if (node.href !== undefined) return <ListRow {...shared} href={node.href} />
  return <ListRow {...shared} onClick={node.onOpen} />
}

function edgeCounts(node: OrgChartNode): { people: number; agents: number } {
  const agents = node.agents ?? 0
  const people = node.reports ?? 0
  return people + agents > 0 ? { people, agents } : { people: node.childCount, agents: 0 }
}

function Toggle({
  node,
  open,
  props,
}: {
  node: OrgChartNode
  open: boolean
  props: OrgChartProps
}) {
  const { people, agents } = edgeCounts(node)
  return (
    <div className="org-chart__toggle">
      <button
        type="button"
        className="org-chart__count"
        data-open={open || undefined}
        tabIndex={-1}
        aria-hidden
        title={node.toggleLabel}
        onMouseDown={(event) => {
          event.preventDefault()
          event.currentTarget
            .closest<HTMLElement>('.branch-list__item')
            ?.querySelector<HTMLElement>('[role="treeitem"]')
            ?.focus({ preventScroll: true })
        }}
        onClick={() => props.onToggle(node.id, !open)}
      >
        {people > 0 && <span>{formatNumber(people)}</span>}
        {agents > 0 && (
          <span className="org-chart__count-agents">
            <KindGlyph kind="agent" size={12} />
            {formatNumber(agents)}
          </span>
        )}
      </button>
    </div>
  )
}

function StateItem({
  itemKey,
  box,
  level,
  setSize,
  posInSet,
  loadingLabel,
  error,
  retryLabel,
  onRetry,
}: {
  itemKey: string
  box: ChartBox | undefined
  level: number
  setSize: number
  posInSet: number
  loadingLabel: string
  error?: string
  retryLabel: string
  onRetry: () => void
}) {
  const failed = error !== undefined
  const at = useBoxStyle(box)
  return (
    <BranchItem
      style={at ? { ...at, position: 'absolute' } : undefined}
      tree={{
        key: itemKey,
        level,
        setSize,
        posInSet,
        label: failed ? retryLabel : loadingLabel,
        busy: !failed,
        onActivate: failed ? onRetry : undefined,
      }}
    >
      <div className="org-chart__state">
        {failed ? (
          <StateView
            state="failed"
            message={error}
            action={
              <Button variant="secondary" size="small" tabIndex={-1} onClick={onRetry}>
                Try again
              </Button>
            }
          />
        ) : (
          <StateView state="loading" message={loadingLabel} />
        )}
      </div>
    </BranchItem>
  )
}

function MoreItem({
  itemKey,
  box,
  level,
  setSize,
  posInSet,
  title,
  onClick,
  muted,
}: {
  itemKey: string
  box: ChartBox | undefined
  level: number
  setSize: number
  posInSet: number
  title: string
  onClick: () => void
  muted?: boolean
}) {
  const at = useBoxStyle(box)
  return (
    <BranchItem tree={{ key: itemKey, level, setSize, posInSet }}>
      <div className="org-chart__node" data-more="" data-muted={muted || undefined} style={at}>
        <ListRow muted title={title} onClick={onClick} />
      </div>
    </BranchItem>
  )
}

function Rest({
  node,
  shown,
  level,
  parts,
}: {
  node: OrgChartNode
  shown: number
  level: number
  parts: Parts
}) {
  const { props, layout } = parts
  const key = moreId(node.id)
  const box = layout.byId.get(key)
  if (props.loading.has(node.id) || props.failed.has(node.id))
    return (
      <StateItem
        itemKey={key}
        box={box}
        level={level}
        setSize={shown + 1}
        posInSet={shown + 1}
        loadingLabel={node.loadingLabel}
        error={props.failed.get(node.id)}
        retryLabel={props.retryLabel}
        onRetry={() => props.onLoadMore(node.id)}
      />
    )
  return (
    <MoreItem
      itemKey={key}
      box={box}
      level={level}
      setSize={shown + 1}
      posInSet={shown + 1}
      title={node.moreLabel}
      onClick={() => props.onLoadMore(node.id)}
    />
  )
}

function Branch({
  id,
  level,
  setSize,
  posInSet,
  parts,
}: {
  id: string
  level: number
  setSize: number
  posInSet: number
  parts: Parts
}) {
  const { props, layout } = parts
  const node = props.tree.nodes.get(id)
  const box = layout.byId.get(id)
  const at = useBoxStyle(box)
  if (!node || !box) return null
  const open = node.childCount > 0 && props.isOpen(id)
  const kept = props.stubs?.get(id)
  const stubbed = open && kept !== undefined
  const loaded = props.tree.children.get(id) ?? []
  const shown = stubbed ? kept.filter((child) => props.tree.nodes.has(child)) : loaded
  const missing = stubbed ? 0 : node.missing
  const extra = stubbed || missing > 0 ? 1 : 0
  const foldedMatches = shown.reduce((left, child) => {
    const shownNode = props.tree.nodes.get(child)
    return left - (shownNode && !shownNode.muted ? 1 : 0) - (shownNode?.matchesBelow ?? 0)
  }, node.matchesBelow ?? 0)
  return (
    <BranchItem
      current={props.path.has(id)}
      tree={{
        key: id,
        level,
        setSize,
        posInSet,
        expanded: node.childCount > 0 ? open : undefined,
      }}
    >
      <div
        className="org-chart__node"
        style={node.unit ? { ...at, ...unitVars(node.unit) } : at}
        data-kind={node.kind ?? 'card'}
        data-unit={(parts.colour && node.unit) || undefined}
        data-lead={id === props.start || undefined}
        data-you={node.current || undefined}
        data-muted={(node.muted && id !== props.selected) || undefined}
        data-heat={node.heat}
        data-selected={id === props.selected || undefined}
        data-slim={(node.slim && node.childCount === 0 && !node.group) || undefined}
      >
        <Card node={node} plain={parts.plain} />
        {node.childCount > 0 && <Toggle node={node} open={open} props={props} />}
      </div>
      {open && (
        <BranchList label={node.groupLabel} tree="group">
          {shown.map((child, index) => (
            <Branch
              key={child}
              id={child}
              level={level + 1}
              setSize={shown.length + extra}
              posInSet={index + 1}
              parts={parts}
            />
          ))}
          {stubbed && (
            <MoreItem
              itemKey={stubId(id)}
              box={layout.byId.get(stubId(id))}
              level={level + 1}
              setSize={shown.length + 1}
              posInSet={shown.length + 1}
              title={stubText(node, kept?.length ?? 0)}
              onClick={() => props.onStub?.(id)}
              muted={Boolean(props.lensOn) && foldedMatches <= 0}
            />
          )}
          {missing > 0 && <Rest node={node} shown={shown.length} level={level + 1} parts={parts} />}
        </BranchList>
      )}
    </BranchItem>
  )
}

function Frame({ frame, node }: { frame: ChartFrame; node: OrgChartNode | undefined }) {
  const group = node?.group
  const trio = useContext(TrioContext)
  const find = (layout: OrgChartLayout | undefined) =>
    layout?.frames.find((other) => other.id === frame.id) ?? frame
  const far = find(trio?.[0])
  const mid = find(trio?.[1])
  const near = find(trio?.[2])
  return (
    <div
      className="org-chart__frame"
      aria-hidden
      style={{
        left: mixCss(far.x, mid.x, near.x),
        top: mixCss(far.y, mid.y, near.y),
        width: mixCss(far.w, mid.w, near.w),
        height: mixCss(far.h, mid.h, near.h),
      }}
    >
      <div
        className="org-chart__frame-head"
        style={
          {
            height: mixCss(far.head, mid.head, near.head),
            '--org-chart-head-lines': FRAME_HEAD_LINES,
          } as CSSProperties
        }
        title={[group?.title, group?.caption, group?.detail].filter(Boolean).join(' · ')}
      >
        <span>
          <b>{group?.title}</b>
          {group?.caption ? ` · ${group.caption}` : ''}
        </span>
        {group?.detail !== undefined && <span>{group.detail}</span>}
      </div>
    </div>
  )
}

function itemFor(root: ParentNode | null, key: string): HTMLElement | null {
  const wrap = root?.querySelector<HTMLElement>(`[data-tree-key="${CSS.escape(key)}"]`)
  if (!wrap) return null
  return wrap.getAttribute('role') === 'treeitem'
    ? wrap
    : wrap.querySelector<HTMLElement>('[role="treeitem"]')
}

function reducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
  )
}

function focusVisible(element: Element): boolean {
  try {
    return element.matches(':focus-visible')
  } catch {
    return true
  }
}

function paletteOf(element: Element): ExportPalette {
  const style = getComputedStyle(element)
  const read = (name: string, fallback = 'currentColor') =>
    style.getPropertyValue(name).trim() || fallback
  return {
    background: read('--ds-surface', 'none'),
    surface: read('--ds-surface'),
    accentSoft: read('--ds-kind-agent-soft'),
    selected: read('--ds-state-selected-bg'),
    border: read('--ds-border'),
    borderStrong: read('--ds-border-strong'),
    accent: read('--ds-accent'),
    text: read('--ds-text-primary'),
    muted: read('--ds-text-muted'),
    warning: read('--ds-warn-ink'),
    font: style.fontFamily || 'sans-serif',
  }
}

function download(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function svgToPng(svg: string, size: ReturnType<typeof exportSize>): Promise<Blob> {
  const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }))
  try {
    const image = new Image()
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve()
      image.onerror = () => reject(new Error('The chart could not be drawn.'))
      image.src = url
    })
    const canvas = document.createElement('canvas')
    canvas.width = size.pixelWidth
    canvas.height = size.pixelHeight
    const context = canvas.getContext('2d')
    if (!context) throw new Error('The chart could not be drawn.')
    context.scale(size.scale, size.scale)
    context.drawImage(image, 0, 0, size.width, size.height)
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob(
        (blob) => (blob ? resolve(blob) : reject(new Error('The chart is too large to export.'))),
        'image/png',
      ),
    )
  } finally {
    URL.revokeObjectURL(url)
  }
}

const EXPORT_SCOPES: { value: ExportChoice['scope']; label: string }[] = [
  { value: 'all', label: 'The whole chart as it is open' },
  { value: 'view', label: 'Only what is on screen' },
  { value: 'branch', label: 'The branch from the selected card down' },
]

const DEFAULT_EXPORT: ExportChoice = {
  format: 'png',
  scope: 'all',
  agents: true,
  photos: true,
  onlyHighlighted: false,
  transparent: false,
}

async function photoData(url: string): Promise<string | undefined> {
  try {
    const response = await sessionFetch(url, { credentials: 'same-origin' })
    if (!response.ok) return undefined
    const blob = await response.blob()
    return await new Promise((resolve) => {
      const reader = new FileReader()
      reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : undefined)
      reader.onerror = () => resolve(undefined)
      reader.readAsDataURL(blob)
    })
  } catch {
    return undefined
  }
}

const PHOTO_POOL = 6
const MOVE_MS = 340
const MOVE_EASE = 'cubic-bezier(0.2, 0.7, 0.2, 1)'
const SETTLE_MS = 160

function stubText(node: OrgChartNode, kept: number): string {
  return `${formatNumber(stubCount(node, kept))} more`
}

async function photosFor(urls: readonly string[]): Promise<Map<string, string | undefined>> {
  const queue = [...new Set(urls)]
  const found = new Map<string, string | undefined>()
  const worker = async () => {
    for (let url = queue.shift(); url !== undefined; url = queue.shift())
      found.set(url, await photoData(url))
  }
  await Promise.all(Array.from({ length: Math.min(PHOTO_POOL, queue.length) }, worker))
  return found
}

export function OrgChart(props: OrgChartProps) {
  const { tree, active, resetKey, top } = props
  const density: OrgChartDensity = 'detailed'
  const colour = true
  const [exporting, setExporting] = useState<string | undefined>(undefined)
  const [exportOpen, setExportOpen] = useState(false)
  const [choice, setChoice] = useState<ExportChoice>(DEFAULT_EXPORT)
  const [exportError, setExportError] = useState<string | undefined>(undefined)
  const hasMoreAtTop = top !== undefined
  const plain = useMemo(() => ![...tree.nodes.values()].some((node) => node.note), [tree])
  const detailLines = useMemo(
    () => Math.max(0, ...[...tree.nodes.values()].map((node) => node.details?.length ?? 0)),
    [tree],
  )
  const weights = useRef<DetailWeights>(detailWeights(1))
  const [, settle] = useState(0)
  const trio = useMemo(
    () =>
      layoutTrio({
        tree,
        isOpen: props.isOpen,
        hasMoreAtTop,
        stubs: props.stubs,
        density,
        plain,
        detailLines,
      }),
    [tree, props.isOpen, hasMoreAtTop, props.stubs, density, plain, detailLines],
  )
  const layout = mixLayouts(trio, weights.current)
  const exportLayout = trio[1]
  const zoomLabel = useRef<HTMLSpanElement>(null)
  const parts: Parts = { props, layout, trio, colour, plain }
  const size = tree.roots.length + (top ? 1 : 0)
  const root = useRef<HTMLDivElement>(null)
  const viewport = useRef<HTMLDivElement>(null)
  const stage = useRef<HTMLDivElement>(null)
  const viewport_rect = useRef<SVGRectElement>(null)
  const view = useRef<ChartView>({ k: 1, x: 0, y: 0 })
  const layoutRef = useRef(layout)
  layoutRef.current = layout
  const centred = useRef<string | undefined>(undefined)
  const last = useRef<{ layout: OrgChartLayout; view: ChartView } | undefined>(undefined)
  const pending = useRef<string | undefined>(undefined)
  const settleTimer = useRef<number | undefined>(undefined)
  const trioRef = useRef(trio)
  trioRef.current = trio
  const goal = props.start && layout.byId.has(props.start) ? props.start : active
  const centre = goal !== undefined && goal === props.start
  const target = goal ? layout.byId.get(goal) : undefined
  const above = target?.parentId ? layout.byId.get(target.parentId) : undefined
  const parentX = above?.x
  const parentY = above?.y
  const [pathMin, pathMax] = pathExtent(layout, props.path)
  const reachMax = stubReach(layout, props.path)
  const targetX = target?.x
  const targetY = target?.y
  const targetW = target?.w ?? 0
  const targetH = target?.h ?? 0

  const bounds = useCallback(() => {
    const box = viewport.current
    return { width: box?.clientWidth ?? 0, height: box?.clientHeight ?? 0 }
  }, [])
  const paintMini = useCallback(
    (next: ChartView) => {
      const rect = viewport_rect.current
      const box = bounds()
      if (!rect || box.width === 0) return
      const seen = visibleRect(next, box)
      rect.setAttribute('x', String(seen.x))
      rect.setAttribute('y', String(seen.y))
      rect.setAttribute('width', String(seen.w))
      rect.setAttribute('height', String(seen.h))
    },
    [bounds],
  )
  const commit = useCallback(
    (next: ChartView, animate = false, keep = true) => {
      const el = stage.current
      const box = bounds()
      if (!el || box.width === 0) return
      const before = layoutRef.current
      const mix = detailWeights(Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, next.k)))
      const moved = mix.some((weight, index) => weight !== weights.current[index])
      const live = moved ? mixLayouts(trioRef.current, mix) : before
      let wanted = next
      if (moved && keep) {
        const was = view.current
        const zoomed = Math.abs(next.k - was.k) > 1e-6
        const focus = zoomed
          ? {
              x: (next.x * was.k - was.x * next.k) / (was.k - next.k),
              y: (next.y * was.k - was.y * next.k) / (was.k - next.k),
            }
          : { x: box.width / 2, y: box.height / 2 }
        const point = { x: (focus.x - next.x) / next.k, y: (focus.y - next.y) / next.k }
        const span = { width: box.width / next.k, height: box.height / next.k }
        const id = pickAnchor(
          before,
          { left: point.x - span.width / 2, top: point.y - span.height / 2 },
          span,
        )
        const from = id ? before.byId.get(id) : undefined
        const to = id ? live.byId.get(id) : undefined
        if (from && to) {
          const relX = from.w > 0 ? (point.x - from.x) / from.w : 0
          const relY = from.h > 0 ? (point.y - from.y) / from.h : 0
          wanted = {
            k: next.k,
            x: focus.x - (to.x + relX * to.w) * next.k,
            y: focus.y - (to.y + relY * to.h) * next.k,
          }
        }
      }
      const inside = clampView(wanted, { width: live.width, height: live.height }, box)
      view.current = inside
      const moving = animate && !reducedMotion()
      el.style.transition = moving ? `transform ${MOVE_MS}ms ${MOVE_EASE}` : 'none'
      el.style.transform = `translate(${inside.x}px, ${inside.y}px) scale(${inside.k})`
      if (zoomLabel.current) zoomLabel.current.textContent = `${percent(inside)}%`
      if (moved) {
        weights.current = mix
        layoutRef.current = live
        last.current = { layout: live, view: inside }
        const host = root.current
        if (host) {
          host.toggleAttribute('data-moving', moving)
          host.style.setProperty('--oc-wf', String(mix[0]))
          host.style.setProperty('--oc-wm', String(mix[1]))
          host.style.setProperty('--oc-wn', String(mix[2]))
        }
        el.querySelectorAll('.org-chart__links path').forEach((path, index) => {
          const link = live.links[index]
          if (link) path.setAttribute('d', linkPath(link))
        })
        window.clearTimeout(settleTimer.current)
        settleTimer.current = window.setTimeout(
          () => settle((tick) => tick + 1),
          moving ? MOVE_MS + SETTLE_MS : SETTLE_MS,
        )
      }
      paintMini(inside)
    },
    [bounds, paintMini],
  )
  const getView = useCallback(() => view.current, [])
  useChartGestures({ viewport, view: getView, commit })

  const fly = (id: string, animate = true) => {
    const box = layoutRef.current.byId.get(id)
    if (!box) return false
    commit(flyView(box, bounds(), Math.max(view.current.k, 0.8)), animate)
    return true
  }

  useEffect(() => {
    const box = viewport.current
    if (
      !box ||
      box.clientWidth === 0 ||
      props.fit ||
      targetX === undefined ||
      targetY === undefined ||
      centred.current === resetKey
    )
      return
    const first = centred.current === undefined
    centred.current = resetKey
    const plan = initialScroll(
      {
        target: { x: targetX, y: targetY, w: targetW, h: targetH },
        parent:
          parentX !== undefined && parentY !== undefined
            ? { x: parentX, y: parentY, w: targetW, h: targetH }
            : undefined,
        pathMin,
        pathMax,
        reachMax,
        centre,
      },
      { width: box.clientWidth, height: box.clientHeight },
    )
    commit(viewFromScroll(plan), !first)
  }, [
    props.fit,
    resetKey,
    targetX,
    targetY,
    targetW,
    targetH,
    parentX,
    parentY,
    pathMin,
    pathMax,
    reachMax,
    centre,
    commit,
  ])

  useEffect(() => {
    const box = viewport.current
    if (!props.fit || !box || box.clientWidth === 0 || centred.current === resetKey) return
    const first = centred.current === undefined
    centred.current = resetKey
    commit(fitReadable({ width: layout.width, height: layout.height }, bounds()), !first)
  }, [props.fit, resetKey, layout, bounds, commit])

  useLayoutEffect(() => {
    const box = viewport.current
    const before = last.current
    last.current = { layout, view: view.current }
    if (!box || !before || before.layout === layout || centred.current !== resetKey) return
    if (box.clientWidth === 0) return
    const current = view.current
    const seen = bounds()
    const focused = document.activeElement?.closest<HTMLElement>('[data-chart-id]')
    const id = pickAnchor(
      before.layout,
      { left: -current.x / current.k, top: -current.y / current.k },
      { width: seen.width / current.k, height: seen.height / current.k },
      focused?.dataset.chartId,
    )
    const from = id ? before.layout.byId.get(id) : undefined
    const to = id ? layout.byId.get(id) : undefined
    if (!from || !to || (from.x === to.x && from.y === to.y)) return
    commit(anchoredView(from, to, current), false, false)
    last.current = { layout, view: view.current }
  })

  useEffect(() => {
    const key = pending.current
    if (!key || !props.isOpen(key)) return
    const next = spatialTarget(layout, tree, key, 'down')
    if (!next) return
    pending.current = undefined
    itemFor(root.current, next)?.focus()
  })

  useEffect(() => {
    paintMini(view.current)
  }, [layout, paintMini])

  useEffect(() => () => window.clearTimeout(settleTimer.current), [])

  const onKeyDownCapture = (event: KeyboardEvent<HTMLDivElement>) => {
    const direction = DIRECTIONS[event.key]
    if (!direction || event.altKey || event.ctrlKey || event.metaKey) return
    const target = event.target as Element
    const wrap = target.closest<HTMLElement>('[data-tree-key]')
    const key = wrap?.dataset.treeKey
    if (!key || !target.closest('[role="tree"]') || !layout.byId.has(key)) return
    event.preventDefault()
    event.stopPropagation()
    const node = tree.nodes.get(key)
    const open = node !== undefined && node.childCount > 0 && props.isOpen(key)
    if (event.shiftKey) {
      if (direction === 'up' && open) props.onToggle(key, false)
      return
    }
    if (direction === 'down' && node && node.childCount > 0 && !open) {
      pending.current = key
      props.onToggle(key, true)
      return
    }
    const next = spatialTarget(layout, tree, key, direction)
    if (next) itemFor(root.current, next)?.focus()
  }

  const onFocusCapture = (event: React.FocusEvent<HTMLDivElement>) => {
    const box = viewport.current
    if (!box || box.clientWidth === 0) return
    box.scrollLeft = 0
    box.scrollTop = 0
    const key = (event.target as Element).closest<HTMLElement>('[data-tree-key]')?.dataset.treeKey
    if (pending.current && key !== pending.current) pending.current = undefined
    const at = key ? layout.byId.get(key) : undefined
    if (!at) return
    if (!focusVisible(event.target as Element)) return
    const next = revealView(view.current, at, bounds())
    if (next !== view.current) commit(next, true)
  }

  const lensOn = props.lensOn ?? [...tree.nodes.values()].some((node) => node.muted)
  const exportPicked = (picked: ExportChoice) => {
    const shown = visibleRect(view.current, bounds())
    const rect = { x: shown.x, y: shown.y, width: shown.w, height: shown.h }
    const ids = exportSelection(layout, tree.nodes, picked, rect, props.selected)
    const scoped = picked.scope === 'all' && !picked.onlyHighlighted && picked.agents
    return scoped ? exportLayout : cropLayout(exportLayout, ids)
  }
  const cardsIn = (drawn: OrgChartLayout) => drawn.boxes.filter((box) => box.kind === 'card').length
  const exportFacts = (picked: ExportChoice) => {
    const counts = new Map(
      EXPORT_SCOPES.map((scope) => {
        const drawn = exportPicked({ ...picked, scope: scope.value })
        return [scope.value, { drawn, cards: cardsIn(drawn) }] as const
      }),
    )
    const mine = counts.get(picked.scope)
    return {
      cards: (scope: ExportChoice['scope']) => counts.get(scope)?.cards ?? 0,
      problem: exportChoiceProblem(picked, {
        lensOn,
        selected: props.selected,
        size: exportSize(exportExtent(mine?.drawn ?? exportLayout, props.exportKey)),
        picked: mine?.cards ?? 0,
      }),
    }
  }
  const facts = exportOpen ? exportFacts(choice) : undefined

  const exportChart = async (picked: ExportChoice) => {
    const box = viewport.current
    if (!box) return
    const format = picked.format
    setExportError(undefined)
    setExporting(format)
    try {
      const dark = document.documentElement.dataset.theme === 'dark'
      const drawn = exportPicked(picked)
      const photos = picked.photos
        ? await photosFor(
            drawn.boxes.flatMap((at) => {
              const url = at.kind === 'card' ? tree.nodes.get(at.id)?.photoUrl : undefined
              return url ? [url] : []
            }),
          )
        : new Map<string, string | undefined>()
      const cards = new Map<string, ExportCard>()
      for (const at of drawn.boxes) {
        const node = tree.nodes.get(at.id)
        if (!node || at.kind !== 'card') continue
        cards.set(at.id, {
          title: node.title,
          sub: node.subtitle,
          note: node.note,
          noteTone: node.noteTone,
          initials: initialsOf(node.title),
          accent: node.kind === 'accent',
          you: node.current,
          muted: node.muted && at.id !== props.selected,
          unit: colour && node.unit ? unitInk(node.unit, dark) : undefined,
          photo: node.photoUrl ? photos.get(node.photoUrl) : undefined,
          dots: node.dots?.length
            ? dotCells(node.dots).map((dot) => (dot ? (dark ? dot.mainDark : dot.main) : null))
            : undefined,
          dotsMore: node.dotsMore,
          counts:
            node.childCount > 0
              ? {
                  ...edgeCounts(node),
                  open: props.isOpen(at.id),
                }
              : undefined,
        })
      }
      const key: ExportKey | undefined = props.exportKey && {
        title: props.exportKey.title,
        rows: props.exportKey.rows.map((row) => ({
          label: row.label,
          colour: dark ? row.mainDark : row.main,
          detail: row.detail,
        })),
      }
      const frames = new Map<string, ExportFrame>()
      for (const frame of drawn.frames) {
        const group = tree.nodes.get(frame.id)?.group
        if (group) frames.set(frame.id, group)
      }
      const more = new Map<string, string>()
      for (const at of drawn.boxes) {
        if (at.kind !== 'more') continue
        const owner = at.id.slice(5)
        const node = tree.nodes.get(owner)
        more.set(
          at.id,
          at.id === TOP_MORE_ID
            ? (top?.moreLabel ?? '')
            : at.id.startsWith('stub:')
              ? node
                ? stubText(node, props.stubs?.get(owner)?.length ?? 0)
                : ''
              : (node?.moreLabel ?? ''),
        )
      }
      const svg = layoutToSvg({
        layout: drawn,
        density,
        palette: paletteOf(box),
        cards,
        frames,
        more,
        ink: props.path,
        title: props.label,
        transparent: picked.format === 'png' && picked.transparent,
        key,
      })
      const name = props.exportName ?? 'org-chart'
      if (format === 'svg') download(new Blob([svg], { type: 'image/svg+xml' }), `${name}.svg`)
      else {
        const size = exportSize(exportExtent(drawn, key))
        if (!size.readable) throw new Error(TOO_LARGE_FOR_PNG)
        download(await svgToPng(svg, size), `${name}.png`)
      }
      return true
    } catch (error) {
      setExportError(error instanceof Error ? error.message : 'The chart could not be exported.')
      return false
    } finally {
      setExporting(undefined)
    }
  }

  const topBox = layout.byId.get(TOP_MORE_ID)
  const mine = props.mine
  const metrics = METRICS[density]
  return (
    <div
      className="org-chart"
      data-density={density}
      data-colour={colour || undefined}
      style={
        {
          '--oc-wf': weights.current[0],
          '--oc-wm': weights.current[1],
          '--oc-wn': weights.current[2],
        } as CSSProperties
      }
      ref={root}
    >
      {props.summary && <div className="org-chart__summary">{props.summary}</div>}
      <div className="org-chart__bar">
        <span className="org-chart__bar-group">{props.controls}</span>
        <span className="org-chart__bar-group">
          <Button
            variant="secondary"
            size="small"
            disabled={exporting !== undefined}
            onClick={() => {
              setExportError(undefined)
              setExportOpen(true)
            }}
          >
            {exporting ? 'Exporting…' : 'Export…'}
          </Button>
        </span>
        {exportError && (
          <span className="org-chart__export-error" role="status">
            {exportError}
          </span>
        )}
      </div>
      <div
        ref={viewport}
        className="org-chart__viewport"
        tabIndex={-1}
        onKeyDownCapture={onKeyDownCapture}
        onFocusCapture={onFocusCapture}
        onScroll={(event) => {
          const el = event.currentTarget
          if (el.scrollLeft === 0 && el.scrollTop === 0) return
          const dx = el.scrollLeft
          const dy = el.scrollTop
          el.scrollLeft = 0
          el.scrollTop = 0
          commit({ ...view.current, x: view.current.x - dx, y: view.current.y - dy })
        }}
      >
        <div
          ref={stage}
          className="org-chart__canvas"
          style={{
            width: mixCss(trio[0].width, trio[1].width, trio[2].width),
            height: mixCss(trio[0].height, trio[1].height, trio[2].height),
          }}
        >
          <TrioContext.Provider value={trio}>
            <svg
              className="org-chart__links"
              width={Math.max(trio[0].width, trio[1].width, trio[2].width)}
              height={Math.max(trio[0].height, trio[1].height, trio[2].height)}
              aria-hidden
              focusable="false"
            >
              {layout.links.map((link) => (
                <path
                  key={link.to}
                  d={linkPath(link)}
                  data-ink={props.path.has(link.to) || undefined}
                />
              ))}
            </svg>
            {layout.frames.map((frame) => (
              <Frame key={frame.id} frame={frame} node={tree.nodes.get(frame.id)} />
            ))}
            <BranchList
              tree="root"
              label={props.label}
              className="org-chart__tree"
              active={active}
              onExpand={(key, open) => props.onToggle(key, open)}
            >
              {tree.roots.map((id, index) => (
                <Branch
                  key={id}
                  id={id}
                  level={1}
                  setSize={size}
                  posInSet={index + 1}
                  parts={parts}
                />
              ))}
              {top?.busy || top?.error !== undefined ? (
                <StateItem
                  itemKey={TOP_MORE_ID}
                  box={topBox}
                  level={1}
                  setSize={size}
                  posInSet={size}
                  loadingLabel={top.loadingLabel}
                  error={top.busy ? undefined : top.error}
                  retryLabel={props.retryLabel}
                  onRetry={top.onMore}
                />
              ) : top ? (
                <MoreItem
                  itemKey={TOP_MORE_ID}
                  box={topBox}
                  level={1}
                  setSize={size}
                  posInSet={size}
                  title={top.moreLabel}
                  onClick={top.onMore}
                />
              ) : null}
            </BranchList>
          </TrioContext.Provider>
        </div>
        <div className="org-chart__zoombar" role="toolbar" aria-label="Chart view" data-chart-ui="">
          <IconButton
            variant="invisible"
            size="icon-sm"
            label="Zoom out"
            onClick={() => commit(zoomStep(view.current, -1, bounds()), true)}
          >
            <Minus aria-hidden size={14} />
          </IconButton>
          <span className="org-chart__zoom" aria-live="polite" ref={zoomLabel}>
            100%
          </span>
          <IconButton
            variant="invisible"
            size="icon-sm"
            label="Zoom in"
            onClick={() => commit(zoomStep(view.current, 1, bounds()), true)}
          >
            <Plus aria-hidden size={14} />
          </IconButton>
          <Button
            variant="invisible"
            size="small"
            onClick={() => {
              const seen = bounds()
              let fitted = fitView(layoutRef.current, seen)
              for (let round = 0; round < 4; round += 1)
                fitted = fitView(mixLayouts(trioRef.current, detailWeights(fitted.k)), seen)
              commit(fitted, true, false)
            }}
          >
            Fit
          </Button>
          <Button
            variant="invisible"
            size="small"
            onClick={() => {
              const box = bounds()
              commit(zoomAt(view.current, 1, { x: box.width / 2, y: box.height / 2 }), true)
            }}
          >
            100%
          </Button>
          {mine && (
            <Button
              variant="invisible"
              size="small"
              onClick={() => {
                if (!fly(mine.id)) mine.onFar?.()
              }}
            >
              {mine.label}
            </Button>
          )}
        </div>
        <svg
          className="org-chart__mini"
          data-chart-ui=""
          aria-hidden
          focusable="false"
          viewBox={`0 0 ${layout.width} ${layout.height}`}
          preserveAspectRatio="xMidYMid meet"
          onClick={(event) => {
            const rect = event.currentTarget.getBoundingClientRect()
            const scale = minimapScale(
              { width: layout.width, height: layout.height },
              { width: rect.width, height: rect.height },
            )
            const at = minimapPoint(scale, {
              x: event.clientX - rect.left,
              y: event.clientY - rect.top,
            })
            commit(flyView({ x: at.x, y: at.y, w: 0, h: 0 }, bounds(), view.current.k, 0.5), true)
          }}
        >
          {layout.boxes.map((box) => (
            <rect
              key={box.id}
              x={box.x}
              y={box.y}
              width={box.w}
              height={Math.min(box.h, metrics.cardH)}
              rx={6}
              data-ink={props.path.has(box.id) || undefined}
              data-more={box.kind === 'more' || undefined}
            />
          ))}
          <rect ref={viewport_rect} className="org-chart__mini-view" rx={8} />
        </svg>
      </div>
      <DialogShell
        open={exportOpen}
        title="Export the chart"
        error={exportError}
        onDismiss={() => setExportOpen(false)}
        actions={
          <>
            <Button variant="invisible" onClick={() => setExportOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={facts?.problem !== undefined || exporting !== undefined}
              onClick={() => {
                void exportChart(choice).then((done) => {
                  if (done) setExportOpen(false)
                })
              }}
            >
              Export
            </Button>
          </>
        }
      >
        <div className="org-chart__export">
          <Label className="org-chart__export-field">
            <span>Format</span>
            <ToggleGroup
              type="single"
              value={choice.format}
              onValueChange={(next) =>
                next && setChoice({ ...choice, format: next as 'png' | 'svg' })
              }
            >
              <ToggleGroup.Item value="png">PNG</ToggleGroup.Item>
              <ToggleGroup.Item value="svg">SVG</ToggleGroup.Item>
            </ToggleGroup>
          </Label>
          <div className="org-chart__export-field" role="group" aria-label="What to export">
            <span>What to export</span>
            <RadioGroup
              orientation="vertical"
              aria-label="What to export"
              value={choice.scope}
              onValueChange={(next) =>
                next && setChoice({ ...choice, scope: next as ExportChoice['scope'] })
              }
            >
              {EXPORT_SCOPES.map((scope) => (
                <RadioGroup.Item key={scope.value} value={scope.value}>
                  {scope.label} ·{' '}
                  {scope.value === 'branch' && !props.selected
                    ? 'pick a person first'
                    : pluralize(facts?.cards(scope.value) ?? 0, 'card')}
                </RadioGroup.Item>
              ))}
            </RadioGroup>
          </div>
          <div className="org-chart__export-field" role="group" aria-label="Include">
            <span>Include</span>
            {props.exportAgentsLabel && (
              <Label className="org-chart__export-check">
                <Checkbox
                  checked={choice.agents}
                  onCheckedChange={(on) => setChoice({ ...choice, agents: on === true })}
                />
                {props.exportAgentsLabel}
              </Label>
            )}
            <Label className="org-chart__export-check">
              <Checkbox
                checked={choice.photos}
                onCheckedChange={(on) => setChoice({ ...choice, photos: on === true })}
              />
              Photos
            </Label>
            <Label className="org-chart__export-check">
              <Checkbox
                checked={choice.onlyHighlighted}
                onCheckedChange={(on) => setChoice({ ...choice, onlyHighlighted: on === true })}
              />
              Only highlighted cards and the path to them
            </Label>
            {choice.format === 'png' && (
              <Label className="org-chart__export-check">
                <Checkbox
                  checked={choice.transparent}
                  onCheckedChange={(on) => setChoice({ ...choice, transparent: on === true })}
                />
                Transparent background
              </Label>
            )}
          </div>
          {facts?.problem && (
            <p className="org-chart__export-problem" role="status">
              {facts.problem}
            </p>
          )}
        </div>
      </DialogShell>
    </div>
  )
}

export function OrgChartChip({
  label,
  clearLabel,
  onClear,
}: {
  label: string
  clearLabel: string
  onClear?: () => void
}) {
  return (
    <span className="org-chart__chip">
      <span>{label}</span>
      {onClear && (
        <IconButton variant="invisible" size="icon-sm" label={clearLabel} onClick={onClear}>
          <X aria-hidden size={14} />
        </IconButton>
      )}
    </span>
  )
}

export function OrgChartControls({
  chip,
  onExpandAll,
  onCollapseAll,
}: {
  chip?: ReactNode
  onExpandAll: () => void
  onCollapseAll: () => void
}) {
  return (
    <div className="org-chart__controls">
      {chip}
      <Button variant="secondary" size="small" onClick={onExpandAll}>
        Expand all
      </Button>
      <Button variant="secondary" size="small" onClick={onCollapseAll}>
        Collapse all
      </Button>
    </div>
  )
}

export function OrgChartReserve({ children }: { children: ReactNode }) {
  return <div className="org-chart__reserve">{children}</div>
}

export interface OrgChartTeamAgent {
  id: string
  name: string
  avatarSeed: string
  href: string
}

export interface OrgChartTeamPerson {
  id: string
  name: string
  subtitle?: string
  avatar: ReactNode
  counts?: string
  note?: string
  you?: boolean
  agents?: readonly OrgChartTeamAgent[]
  agentsMore?: { count: number; href: string }
}

export interface OrgChartTeamCrumb {
  id: string
  label: string
}

export interface OrgChartTeamOthers {
  label: string
  note?: string
  people: readonly OrgChartTeamPerson[]
}

export interface OrgChartTeamStrays {
  title: string
  note: string
  agents: readonly OrgChartTeamAgent[]
}

const TEAM_AGENT_CHIPS = 6

function TeamAgents({
  agents,
  more,
  onOpenAgent,
}: {
  agents: readonly OrgChartTeamAgent[]
  more?: { count: number; href: string }
  onOpenAgent?: (id: string) => void
}) {
  const [all, setAll] = useState(false)
  const shown = all ? agents : agents.slice(0, TEAM_AGENT_CHIPS)
  const rest = agents.length - TEAM_AGENT_CHIPS
  return (
    <ul className="org-team__agents" aria-label="Agents">
      {shown.map((agent) => (
        <li key={agent.id} data-team-id={`agent:${agent.id}`}>
          <ResourceChip
            kind="agent"
            size="sm"
            name={agent.name}
            avatarSeed={agent.avatarSeed}
            href={agent.href}
            onClick={
              onOpenAgent
                ? (event) => {
                    if (event.metaKey || event.ctrlKey || event.shiftKey) return
                    event.preventDefault()
                    onOpenAgent(agent.id)
                  }
                : undefined
            }
          />
        </li>
      ))}
      {rest > 0 && (
        <li>
          <ResourceChip.More
            size="sm"
            count={rest}
            expanded={all}
            onClick={() => setAll((open) => !open)}
          />
        </li>
      )}
      {more && more.count > 0 && (
        <li>
          <ResourceChip.More size="sm" count={more.count} href={more.href} />
        </li>
      )}
    </ul>
  )
}

function TeamCard({
  person,
  tier,
  selected,
  onActivate,
  actionLabel,
  action,
  extra,
}: {
  person: OrgChartTeamPerson
  tier: 'up' | 'focus' | 'report'
  selected?: boolean
  onActivate?: () => void
  actionLabel?: string
  action?: ReactNode
  extra?: ReactNode
}) {
  const body = (
    <>
      <span className="org-team__avatar">{person.avatar}</span>
      <span className="org-team__text">
        <span className="org-team__name" title={person.name}>
          {person.name}
        </span>
        {person.subtitle && (
          <span className="org-team__sub" title={person.subtitle}>
            {person.subtitle}
          </span>
        )}
        {person.counts && <span className="org-team__counts">{person.counts}</span>}
        {person.note && <span className="org-team__note">{person.note}</span>}
      </span>
      {person.you && <span className="org-team__you">You</span>}
    </>
  )
  const className = [
    'org-team__card',
    `org-team__card--${tier}`,
    person.you ? 'org-team__card--you' : '',
    selected ? 'org-team__card--selected' : '',
  ]
    .filter(Boolean)
    .join(' ')
  if (tier === 'focus')
    return (
      <div className={className} data-team-id={person.id}>
        {body}
        {action && <span className="org-team__action">{action}</span>}
        {extra && <div className="org-team__extra">{extra}</div>}
      </div>
    )
  return (
    <button
      type="button"
      className={className}
      data-team-id={person.id}
      aria-label={actionLabel}
      onClick={onActivate}
    >
      {body}
    </button>
  )
}

export function OrgChartTeam({
  label,
  trail,
  manager,
  focus,
  reports,
  reportsLabel,
  emptyLabel,
  selected,
  busy,
  controls,
  summary,
  strays,
  others,
  openLabel,
  onFocus,
  onOpen,
  onOpenAgent,
  onPrefetch,
}: {
  label: string
  trail: readonly OrgChartTeamCrumb[]
  manager?: OrgChartTeamPerson
  focus: OrgChartTeamPerson
  reports: readonly OrgChartTeamPerson[]
  reportsLabel: string
  emptyLabel: string
  selected?: string
  busy?: boolean
  controls?: ReactNode
  summary?: ReactNode
  strays?: OrgChartTeamStrays
  others?: OrgChartTeamOthers
  openLabel?: string
  onFocus: (id: string) => void
  onOpen?: (id: string) => void
  onOpenAgent?: (id: string) => void
  onPrefetch?: (id: string) => void
}) {
  const stageRef = useRef<HTMLDivElement | null>(null)
  useTeamGlide(stageRef, focus.id)
  const above = trail.slice(0, -1)
  return (
    <section className="org-team" aria-label={label} aria-busy={busy || undefined}>
      {(controls || summary) && (
        <div className="org-chart__bar">
          <div className="org-chart__bar-group">{controls}</div>
          {summary && <div className="org-team__summary">{summary}</div>}
        </div>
      )}
      {above.length > 0 && (
        <nav className="org-chart__crumbs org-team__trail" aria-label="Reporting line">
          <ol>
            {above.map((crumb) => (
              <li key={crumb.id}>
                <Button
                  variant="inline"
                  onClick={() => onFocus(crumb.id)}
                  onPointerEnter={() => onPrefetch?.(crumb.id)}
                >
                  {crumb.label}
                </Button>
              </li>
            ))}
            <li aria-current="page">{trail[trail.length - 1]?.label}</li>
          </ol>
        </nav>
      )}
      <div className="org-team__body">
        <div className="org-team__stage" ref={stageRef}>
          {manager && (
            <div className="org-team__tier" onPointerEnter={() => onPrefetch?.(manager.id)}>
              <TeamCard
                person={manager}
                tier="up"
                selected={selected === manager.id}
                onActivate={() => onFocus(manager.id)}
                actionLabel={`${manager.name}, manager. Show their team`}
              />
              <span className="org-team__stem org-team__stem--up" aria-hidden="true" />
            </div>
          )}
          <div className="org-team__tier">
            <TeamCard
              person={focus}
              tier="focus"
              selected={selected === focus.id}
              action={
                onOpen ? (
                  <Button variant="secondary" size="small" onClick={() => onOpen(focus.id)}>
                    {openLabel ?? 'Details'}
                  </Button>
                ) : undefined
              }
              extra={
                (focus.agents && focus.agents.length > 0) || focus.agentsMore ? (
                  <TeamAgents
                    agents={focus.agents ?? []}
                    more={focus.agentsMore}
                    onOpenAgent={onOpenAgent}
                  />
                ) : undefined
              }
            />
          </div>
          {reports.length > 0 ? (
            <div className="org-team__tier org-team__tier--reports">
              <span className="org-team__stem" aria-hidden="true" />
              <div className="org-team__team">
                <div className="org-team__team-head">{reportsLabel}</div>
                <ul className="org-team__grid">
                  {reports.map((person) => (
                    <li key={person.id} onPointerEnter={() => onPrefetch?.(person.id)}>
                      <TeamCard
                        person={person}
                        tier="report"
                        selected={selected === person.id}
                        onActivate={() => onFocus(person.id)}
                        actionLabel={`${person.name}${person.subtitle ? `, ${person.subtitle}` : ''}. Show their team`}
                      />
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          ) : (
            <p className="org-team__empty">{emptyLabel}</p>
          )}
          {others && others.people.length > 0 && (
            <div className="org-team__team org-team__team--others">
              <div className="org-team__team-head">{others.label}</div>
              {others.note && <p className="org-team__strays-note">{others.note}</p>}
              <ul className="org-team__grid">
                {others.people.map((person) => (
                  <li key={person.id} onPointerEnter={() => onPrefetch?.(person.id)}>
                    <TeamCard
                      person={person}
                      tier="report"
                      selected={selected === person.id}
                      onActivate={() => onFocus(person.id)}
                      actionLabel={`${person.name}${person.subtitle ? `, ${person.subtitle}` : ''}. Show their team`}
                    />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
        {strays && strays.agents.length > 0 && (
          <aside className="org-team__strays" aria-label={strays.title}>
            <div className="org-team__strays-head">
              <span>{strays.title}</span>
              <span className="org-team__strays-count">{formatNumber(strays.agents.length)}</span>
            </div>
            <p className="org-team__strays-note">{strays.note}</p>
            <TeamAgents agents={strays.agents} onOpenAgent={onOpenAgent} />
          </aside>
        )}
      </div>
    </section>
  )
}
