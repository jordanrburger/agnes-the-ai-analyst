import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type Ref,
} from 'react'
import { Button, FullScreenModal, SearchInput } from '@keboola/design'
import { ChevronDown, Maximize2, Minus, Plus, Scan, SparklesIcon, X } from '@keboola/design/icons'
import type {
  ForceGraphMethods,
  ForceGraphProps,
  LinkObject,
  NodeObject,
} from 'react-force-graph-2d'
import { useBrand } from '../brand'
import { IconButton } from './IconButton'
import { identityByName, type IdentityName } from './identityColors'
import { ListRow } from './ListRow'
import { useMotionEnv } from './motion/motionEnv'
import { foldText, matchesAllTerms } from './quickFilter'
import { Segmented } from './Segmented'
import { StateView } from './StateView'
import './KnowledgeMap.css'

export interface KnowledgeMapNode {
  id: string
  label: string
  group: string
  weight?: number
}

export interface KnowledgeMapLink {
  source: string
  target: string
  label?: string
}

export interface KnowledgeMapGroup {
  key: string
  label: string
  one?: string
  count?: number
}

interface MapData {
  label: string
  nodes: readonly KnowledgeMapNode[]
  links: readonly KnowledgeMapLink[]
  groups: readonly KnowledgeMapGroup[]
  selectedId?: string | null
  onSelect?: (id: string | null) => void
}

const MAX_ZOOM = 4

export type KnowledgeMapView = '2d' | '3d'

interface MapViewChoice {
  view?: KnowledgeMapView
  onViewChange?: (view: KnowledgeMapView) => void
}

export interface KnowledgeMapProps extends MapData, MapViewChoice {
  title?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  height?: number
  bare?: boolean
  loading?: boolean
  failed?: string
  blocked?: string
  collapsed?: boolean
  onCollapsedChange?: (collapsed: boolean) => void
  onExplore?: () => void
  rings?: boolean
  legend?: boolean
}

export interface KnowledgeMapPanel {
  key: string
  title: string
  subtitle?: ReactNode
  actions?: ReactNode
  leading?: ReactNode
  above?: ReactNode
  toolbar?: ReactNode
  onClose: () => void
  content: ReactNode
}

export type KnowledgeMapCommand = { kind: 'in' | 'out' | 'fit'; at: number }

export interface KnowledgeMapExplorerProps extends MapData, MapViewChoice {
  open: boolean
  onClose: () => void
  title: ReactNode
  meta?: ReactNode
  panels?: readonly KnowledgeMapPanel[]
  query?: string
  onQueryChange?: (query: string) => void
  results?: readonly KnowledgeMapNode[]
  resultsNote?: string
  onAsk?: (question: string) => void
  searchPlaceholder?: string
  failed?: string
  blocked?: string
}

const GROUP_PALETTE: readonly IdentityName[] = [
  'cobalt',
  'mint',
  'amber',
  'violet',
  'sky',
  'orchid',
  'aqua',
  'peach',
  'teal',
  'pink',
  'lime',
  'navy',
]

type MapNode = NodeObject<KnowledgeMapNode>
type MapLink = LinkObject<MapNode, { label?: string }>
type MapMethods = ForceGraphMethods<MapNode, MapLink>
type GraphProps = ForceGraphProps<MapNode, MapLink> & {
  ref?: Ref<MapMethods | undefined>
}

const ForceGraph2D = lazy(() =>
  import('react-force-graph-2d').then((module) => ({
    default: module.default as unknown as ComponentType<GraphProps>,
  })),
)

const KnowledgeMapSpace = lazy(() => import('./knowledgeMapSpace'))

interface Ink {
  text: string
  muted: string
  surface: string
  line: string
  space: string
  spaceInk: string
  font: string
}

let webgl: boolean | null = null
function hasWebGL(): boolean {
  if (webgl !== null) return webgl
  try {
    const probe = document.createElement('canvas')
    webgl = Boolean(probe.getContext('webgl2') ?? probe.getContext('webgl'))
  } catch {
    webgl = false
  }
  return webgl
}

function mixHex(from: string, to: string, amount: number): string {
  const parse = (hex: string) => {
    const h = hex.replace('#', '')
    const full = h.length === 3 ? [...h].map((c) => c + c).join('') : h.slice(0, 6)
    return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16))
  }
  const a = parse(from)
  const b = parse(to)
  if (a.some(Number.isNaN) || b.some(Number.isNaN)) return from
  const mixed = a.map((v, i) => Math.round(v + (b[i]! - v) * amount))
  return `#${mixed.map((v) => v.toString(16).padStart(2, '0')).join('')}`
}

const LABELS_PER_GROUP = 2
const HIT_RADIUS = 8
const LABEL_MAX = 24
const SEARCH_RESULTS = 8
const PANEL_WIDTH = 392

function matchScore(label: string, term: string): number {
  const name = foldText(label)
  const wanted = foldText(term)
  if (name === wanted) return 100
  if (name.startsWith(wanted)) return 80
  if (name.split(/[\s·\-–—_/(),.]+/).some((word) => word.startsWith(wanted))) return 60
  if (name.includes(wanted)) return 30
  return matchesAllTerms(label, term) ? 20 : 0
}

export function rankKnowledgeMatches(
  term: string,
  nodes: readonly KnowledgeMapNode[],
  limit = SEARCH_RESULTS,
): KnowledgeMapNode[] {
  const wanted = term.trim().toLowerCase()
  if (!wanted) return []
  const seen = new Set<string>()
  return nodes
    .map((node) => ({ node, score: matchScore(node.label, wanted) }))
    .filter(({ node, score }) => score > 0 && !seen.has(node.id) && seen.add(node.id))
    .sort(
      (a, b) =>
        b.score - a.score ||
        a.node.label.length - b.node.label.length ||
        (b.node.weight ?? 0) - (a.node.weight ?? 0) ||
        a.node.label.localeCompare(b.node.label),
    )
    .slice(0, limit)
    .map(({ node }) => node)
}

function highlightMatch(label: string, term: string): ReactNode {
  const at = term ? label.toLowerCase().indexOf(term.trim().toLowerCase()) : -1
  if (at < 0) return label
  const end = at + term.trim().length
  return (
    <>
      {label.slice(0, at)}
      <mark className="knowledge-explorer__match">{label.slice(at, end)}</mark>
      {label.slice(end)}
    </>
  )
}

const shortLabel = (label: string, full: boolean) =>
  full || label.length <= LABEL_MAX ? label : `${label.slice(0, LABEL_MAX - 1).trimEnd()}…`

function squashForce(aspect: number) {
  let nodes: MapNode[] = []
  const pull = aspect > 1.2 ? Math.min(0.12, 0.04 * aspect) : 0
  return Object.assign(
    (alpha: number) => {
      for (const node of nodes) node.vy = (node.vy ?? 0) - (node.y ?? 0) * pull * alpha
    },
    {
      initialize: (next: MapNode[]) => {
        nodes = next
      },
    },
  )
}

const GRAVITY = 0.06
const CHARGE = -45
const NODE_GAP = 2
const LARGEST_RADIUS = 10

function gravityForce() {
  let nodes: MapNode[] = []
  return Object.assign(
    (alpha: number) => {
      for (const node of nodes) {
        node.vx = (node.vx ?? 0) - (node.x ?? 0) * GRAVITY * alpha
        node.vy = (node.vy ?? 0) - (node.y ?? 0) * GRAVITY * alpha
      }
    },
    {
      initialize: (next: MapNode[]) => {
        nodes = next
      },
    },
  )
}

function spacingForce(radius: (node: MapNode) => number) {
  let nodes: MapNode[] = []
  const reach = 2 * (LARGEST_RADIUS + NODE_GAP)
  const nextX = (node: MapNode) => (node.x ?? 0) + (node.vx ?? 0)
  const nextY = (node: MapNode) => (node.y ?? 0) + (node.vy ?? 0)
  return Object.assign(
    () => {
      const order = [...nodes].sort((a, b) => nextX(a) - nextX(b))
      order.forEach((a, at) => {
        for (let next = at + 1; next < order.length; next += 1) {
          const b = order[next]!
          const dx = nextX(b) - nextX(a)
          if (dx > reach) break
          const dy = nextY(b) - nextY(a)
          const wanted = radius(a) + radius(b) + 2 * NODE_GAP
          const apart = Math.hypot(dx, dy) || 0.01
          if (apart >= wanted) continue
          const push = ((wanted - apart) / apart) * 0.35
          a.vx = (a.vx ?? 0) - dx * push
          a.vy = (a.vy ?? 0) - dy * push
          b.vx = (b.vx ?? 0) + dx * push
          b.vy = (b.vy ?? 0) + dy * push
        }
      })
    },
    {
      initialize: (next: MapNode[]) => {
        nodes = next
      },
    },
  )
}

const RINGS_FIT_ZOOM = 1.3
const LABEL_ROOM = { x: 72, y: 20 }
const FIT_PADDING = 28
const FOCUS_PADDING = 72
const FOCUS_MAX_ZOOM = 3
const PANEL_ROOM_FROM = 900

const SHEET_SHARE = 0.62

interface PanelRoom {
  shift: number
  lift: number
}

const NO_PANEL: PanelRoom = { shift: 0, lift: 0 }

const panelRoom = (inset: number, width: number, height: number): PanelRoom => {
  if (inset === 0) return NO_PANEL
  return width > PANEL_ROOM_FROM
    ? { shift: Math.min(inset / 2, width / 3), lift: 0 }
    : { shift: 0, lift: (height * SHEET_SHARE) / 2 }
}

export interface RingPoint {
  x: number
  y: number
}

export function ringLayout(
  nodes: readonly KnowledgeMapNode[],
  groups: readonly KnowledgeMapGroup[],
  spacing: number,
  aspect = 1,
): Map<string, RingPoint> {
  const stretch = Math.min(2, Math.max(1, aspect))
  const order = (group: string) => {
    const at = groups.findIndex((g) => g.key === group)
    return at < 0 ? groups.length : at
  }
  const rings = new Map<number, KnowledgeMapNode[]>()
  for (const node of nodes) {
    const key = order(node.group)
    rings.set(key, [...(rings.get(key) ?? []), node])
  }
  const out = new Map<string, RingPoint>()
  let radius = 0
  ;[...rings.keys()]
    .sort((a, b) => a - b)
    .forEach((key, index) => {
      const members = rings.get(key) ?? []
      if (index === 0 && members.length === 1) {
        out.set(members[0]!.id, { x: 0, y: 0 })
        return
      }
      radius = Math.max(radius + spacing * 1.5, (members.length * spacing) / (2 * Math.PI))
      const offset = index % 2 === 0 ? 0 : Math.PI / Math.max(1, members.length)
      members.forEach((node, at) => {
        const angle = offset - Math.PI / 2 + (2 * Math.PI * at) / members.length
        out.set(node.id, { x: stretch * radius * Math.cos(angle), y: radius * Math.sin(angle) })
      })
    })
  return out
}

const ringStretch = (width: number, height: number) => {
  const across = width - 2 * (FIT_PADDING + LABEL_ROOM.x)
  const down = height - 2 * FIT_PADDING - LABEL_ROOM.y
  return across > 0 && down > 0 ? Math.round((across / down) * 4) / 4 : 1
}

function frameNodes(
  methods: MapMethods,
  width: number,
  height: number,
  ms: number,
  { shift, lift }: PanelRoom,
  ids?: ReadonlySet<string>,
): void {
  const box = methods.getGraphBbox(ids ? (node) => ids.has(String(node.id)) : undefined)
  if (!box || !Number.isFinite(box.x[0] + box.x[1] + box.y[0] + box.y[1])) return
  const padding = ids ? FOCUS_PADDING : FIT_PADDING
  const inner = (room: number) => room - 2 * Math.min(padding, room / 4)
  const zoom = Math.min(
    ids ? FOCUS_MAX_ZOOM : MAX_ZOOM,
    inner(width - 2 * shift) / Math.max(1, box.x[1] - box.x[0]),
    inner(height - 2 * lift) / Math.max(1, box.y[1] - box.y[0]),
  )
  methods.centerAt(
    (box.x[0] + box.x[1]) / 2 + shift / zoom,
    (box.y[0] + box.y[1]) / 2 + lift / zoom,
    ms,
  )
  methods.zoom(zoom, ms)
}

function fitView(
  methods: MapMethods,
  width: number,
  height: number,
  ms: number,
  rings: boolean,
  room: PanelRoom = NO_PANEL,
): void {
  if (!rings) {
    frameNodes(methods, width, height, ms, room)
    return
  }
  const box = methods.getGraphBbox()
  const zoom = Math.min(
    RINGS_FIT_ZOOM,
    (width - 2 * (FIT_PADDING + LABEL_ROOM.x)) / Math.max(1, box.x[1] - box.x[0]),
    (height - 2 * FIT_PADDING - LABEL_ROOM.y) / Math.max(1, box.y[1] - box.y[0]),
  )
  methods.centerAt(
    (box.x[0] + box.x[1]) / 2,
    (box.y[0] + box.y[1]) / 2 + LABEL_ROOM.y / 2 / zoom,
    ms,
  )
  methods.zoom(zoom, ms)
}

type Box = [number, number, number, number]

export const boxesOverlap = (a: Box, b: Box) =>
  a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3]

const nodeBox = (node: MapNode, r: number, pad: number): Box => [
  (node.x ?? 0) - r - pad,
  (node.y ?? 0) - r - pad,
  2 * (r + pad),
  2 * (r + pad),
]

const endId = (end: unknown): string =>
  typeof end === 'object' && end !== null ? String((end as { id?: unknown }).id) : String(end)

export function knowledgeMapColor(
  groups: readonly KnowledgeMapGroup[],
  key: string,
  dark = false,
): string {
  const index = Math.max(
    0,
    groups.findIndex((g) => g.key === key),
  )
  const identity = identityByName(GROUP_PALETTE[index % GROUP_PALETTE.length]!)
  return (dark ? identity?.mainDark : identity?.main) ?? ''
}

function readInk(element: HTMLElement | null): Ink {
  const style = element ? getComputedStyle(element) : null
  const read = (name: string) => style?.getPropertyValue(name).trim() ?? ''
  return {
    text: read('--ds-text-primary'),
    muted: read('--ds-text-muted'),
    surface: read('--ds-surface'),
    line: read('--ds-border-strong'),
    space: read('--knowledge-map-space'),
    spaceInk: read('--knowledge-map-space-ink'),
    font: style?.fontFamily ?? 'sans-serif',
  }
}

function useSpaceOffered(): boolean {
  const env = useMotionEnv()
  return !env.reduced && env.look && hasWebGL()
}

function MapViewSwitch({
  view,
  onChange,
}: {
  view: KnowledgeMapView
  onChange: (view: KnowledgeMapView) => void
}) {
  return (
    <Segmented
      type="single"
      aria-label="Map view"
      className="knowledge-map__view"
      value={view}
      onValueChange={(value: string) => {
        if (value === '2d' || value === '3d') onChange(value)
      }}
    >
      <Segmented.Item value="2d">2D</Segmented.Item>
      <Segmented.Item value="3d">3D</Segmented.Item>
    </Segmented>
  )
}

function useHiddenGroups(groups: readonly KnowledgeMapGroup[]) {
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set())
  const reveal = useCallback(
    (key: string) =>
      setHidden((previous) => {
        if (!previous.has(key)) return previous
        const next = new Set(previous)
        next.delete(key)
        return next
      }),
    [],
  )
  const toggle = (key: string) =>
    setHidden((previous) => {
      const next = new Set(previous)
      if (next.has(key)) next.delete(key)
      else if (next.size < groups.length - 1) next.add(key)
      else next.clear()
      return next
    })
  const only = (key: string) =>
    setHidden(new Set(groups.map((g) => g.key).filter((k) => k !== key)))
  return { hidden, toggle, only, reveal, reset: () => setHidden(new Set()) }
}

interface CanvasProps extends MapData {
  height: number | 'fill'
  variant: 'card' | 'full' | 'bare'
  hidden: ReadonlySet<string>
  inset?: number
  loading?: boolean
  failed?: string
  blocked?: string
  spotlight?: ReadonlySet<string> | null
  command?: KnowledgeMapCommand | null
  rings?: boolean
  view?: KnowledgeMapView
}

function MapCanvas({
  label,
  nodes,
  links,
  groups,
  selectedId = null,
  onSelect,
  height,
  variant,
  hidden,
  inset = 0,
  loading = false,
  failed,
  blocked,
  spotlight = null,
  command = null,
  rings = false,
  view = '2d',
}: CanvasProps) {
  const env = useMotionEnv()
  const still = env.reduced || !env.look
  const spaceOffered = useSpaceOffered()
  const frame = useRef<HTMLDivElement>(null)
  const graph = useRef<MapMethods | undefined>(undefined)
  const fitted = useRef(false)
  const shaped = useRef(false)
  const [size, setSize] = useState({ width: 0, height: 0 })
  const [hover, setHover] = useState<string | null>(null)
  const space = variant !== 'bare' && spaceOffered && view === '3d'
  const stage = variant !== 'bare' && !still
  const tuned = variant !== 'bare' && !rings
  const [ink, setInk] = useState<Ink>(() => readInk(null))
  const width = size.width
  const shownHeight =
    height === 'fill'
      ? size.height
      : width > 0 && width < 560
        ? Math.min(height, Math.round(width * 0.8))
        : height

  useEffect(() => {
    const element = frame.current
    if (!element) return
    setInk(readInk(element))
    const observer = new ResizeObserver(([entry]) => {
      if (entry)
        setSize({
          width: Math.round(entry.contentRect.width),
          height: Math.round(entry.contentRect.height),
        })
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [env.dark, env.look])

  const ringSpacing = width > 0 && width < 520 ? 60 : 90
  const ringAspect = ringStretch(width, shownHeight)
  const data = useMemo(() => {
    fitted.current = false
    shaped.current = false
    const placed = rings ? ringLayout(nodes, groups, ringSpacing, ringAspect) : null
    return {
      nodes: nodes.map((n) => {
        const at = placed?.get(n.id)
        return at ? { ...n, x: at.x, y: at.y, fx: at.x, fy: at.y } : { ...n }
      }) as MapNode[],
      links: links.map((l) => ({ ...l })) as MapLink[],
    }
  }, [nodes, links, rings, groups, ringSpacing, ringAspect])

  const shown = useMemo(() => {
    if (hidden.size === 0) return data
    const nodesShown = data.nodes.filter((n) => !hidden.has(n.group) || n.id === selectedId)
    const ids = new Set(nodesShown.map((n) => String(n.id)))
    return {
      nodes: nodesShown,
      links: data.links.filter((l) => ids.has(endId(l.source)) && ids.has(endId(l.target))),
    }
  }, [data, hidden, selectedId])

  const neighbours = useMemo(() => {
    const out = new Map<string, Set<string>>()
    for (const link of links) {
      if (!out.has(link.source)) out.set(link.source, new Set())
      if (!out.has(link.target)) out.set(link.target, new Set())
      out.get(link.source)!.add(link.target)
      out.get(link.target)!.add(link.source)
    }
    return out
  }, [links])

  const ranked = useMemo(
    () => [...nodes].sort((a, b) => (b.weight ?? 0) - (a.weight ?? 0)),
    [nodes],
  )
  const labelled = useMemo(() => {
    if (rings) return new Set(ranked.map((node) => node.id))
    const perGroup = new Map<string, number>()
    const out = new Set<string>()
    for (const node of ranked) {
      const seen = perGroup.get(node.group) ?? 0
      if (seen >= LABELS_PER_GROUP) continue
      perGroup.set(node.group, seen + 1)
      out.add(node.id)
    }
    return out
  }, [ranked, rings])
  const maxWeight = ranked[0]?.weight ?? 1

  const focusId = hover ?? selectedId
  const focus = useMemo(() => {
    if (!hover && spotlight && spotlight.size > 0) return spotlight
    if (!focusId) return null
    return new Set([focusId, ...(neighbours.get(focusId) ?? [])])
  }, [focusId, hover, spotlight, neighbours])

  const colour = useCallback(
    (group: string) => knowledgeMapColor(groups, group, env.dark),
    [groups, env.dark],
  )

  const radius = useCallback(
    (node: MapNode) => 3 + 7 * Math.sqrt((node.weight ?? 1) / Math.max(1, maxWeight)),
    [maxWeight],
  )

  const aspect = shownHeight > 0 ? width / shownHeight : 1
  const attachGraph = useCallback(
    (methods: MapMethods | null | undefined) => {
      graph.current = methods ?? undefined
      if (!methods || !tuned) return
      shaped.current = true
      const charge = methods.d3Force('charge') as { strength?: (value: number) => void } | undefined
      charge?.strength?.(CHARGE)
      methods.d3Force('gravity', gravityForce())
      methods.d3Force('squash', squashForce(aspect))
      methods.d3Force('spacing', spacingForce(radius))
    },
    [tuned, aspect, radius],
  )

  const room = useMemo(() => panelRoom(inset, width, shownHeight), [inset, width, shownHeight])
  const around = useCallback(
    (id: string) => new Set([id, ...(neighbours.get(id) ?? [])]),
    [neighbours],
  )
  const placeView = (methods: MapMethods, ms: number) => {
    const ids = tuned && selectedId ? around(selectedId) : null
    if (ids && ids.size > 1) frameNodes(methods, width, shownHeight, ms, room, ids)
    else fitView(methods, width, shownHeight, ms, rings, room)
  }
  const latestPlace = useRef(placeView)
  useEffect(() => {
    latestPlace.current = placeView
  })

  useEffect(() => {
    if (width === 0 || shownHeight === 0 || space) return
    let tries = 0
    const timer = window.setInterval(() => {
      tries += 1
      if (graph.current) {
        if (!shaped.current) {
          shaped.current = true
          graph.current.d3Force('squash', squashForce(width / shownHeight))
          if (!still) graph.current.d3ReheatSimulation()
        }
        latestPlace.current(graph.current, 0)
        window.clearInterval(timer)
      } else if (tries > 40) window.clearInterval(timer)
    }, 100)
    return () => window.clearInterval(timer)
  }, [width, shownHeight, data, still, space, rings])

  useEffect(() => {
    if (space || !command || !graph.current) return
    const methods = graph.current
    if (command.kind === 'fit') fitView(methods, width, shownHeight, still ? 0 : 400, rings, room)
    else methods.zoom(methods.zoom() * (command.kind === 'in' ? 1.4 : 1 / 1.4), still ? 0 : 250)
  }, [command, space, still, width, shownHeight, rings, room])

  useEffect(() => {
    if (space || !selectedId || !graph.current) return
    const node = data.nodes.find((n) => n.id === selectedId)
    if (node?.x === undefined || node.y === undefined) return
    const ids = around(selectedId)
    if (tuned && ids.size > 1)
      frameNodes(graph.current, width, shownHeight, still ? 0 : 600, room, ids)
    else {
      const zoom = graph.current.zoom()
      graph.current.centerAt(node.x + room.shift / zoom, node.y + room.lift / zoom, still ? 0 : 500)
    }
  }, [selectedId, data.nodes, still, space, tuned, around, width, shownHeight, room])

  const paintNode = useCallback(
    (node: MapNode, ctx: CanvasRenderingContext2D, scale: number) => {
      const r = radius(node)
      const x = node.x ?? 0
      const y = node.y ?? 0
      const dimmed = focus !== null && !focus.has(node.id)
      const chosen = node.id === selectedId
      const fill = colour(node.group)
      if (chosen || node.id === hover) {
        ctx.globalAlpha = 0.22
        ctx.beginPath()
        ctx.arc(x, y, r + 6 / scale, 0, 2 * Math.PI)
        ctx.fillStyle = fill
        ctx.fill()
      }
      ctx.globalAlpha = dimmed ? 0.16 : 1
      ctx.beginPath()
      ctx.arc(x, y, r, 0, 2 * Math.PI)
      ctx.fillStyle = fill
      ctx.fill()
      ctx.lineWidth = 1.5 / scale
      ctx.strokeStyle = stage ? ink.space : ink.surface
      ctx.stroke()
      ctx.globalAlpha = 1
    },
    [radius, focus, selectedId, hover, colour, ink, stage],
  )

  const paintLabels = useCallback(
    (ctx: CanvasRenderingContext2D, scale: number) => {
      const rank = (node: MapNode) =>
        node.id === selectedId ? 0 : node.id === hover ? 1 : focus?.has(node.id) ? 2 : 3
      const order = [...shown.nodes].sort(
        (a, b) => rank(a) - rank(b) || (b.weight ?? 0) - (a.weight ?? 0),
      )
      const placed: Box[] = []
      const pad = 3 / scale
      ctx.textAlign = 'center'
      ctx.textBaseline = 'top'
      ctx.lineJoin = 'round'
      for (const node of order) {
        const chosen = node.id === selectedId || node.id === hover
        const wanted =
          chosen || (focus !== null ? focus.has(node.id) : labelled.has(node.id) || scale > 2.4)
        if (!wanted) continue
        const fontSize = 11.5 / scale
        ctx.font = `${node.id === selectedId ? 600 : 500} ${fontSize}px ${ink.font}`
        const text = shortLabel(node.label, chosen)
        const w = ctx.measureText(text).width
        const x = node.x ?? 0
        const y = (node.y ?? 0) + radius(node) + pad
        const box: Box = [x - w / 2 - pad, y - pad, w + 2 * pad, fontSize + 2 * pad]
        const clash =
          placed.some((other) => boxesOverlap(box, other)) ||
          (rings &&
            shown.nodes.some(
              (other) => other !== node && boxesOverlap(box, nodeBox(other, radius(other), pad)),
            ))
        if (clash && !chosen) continue
        placed.push(box)
        ctx.lineWidth = 3 / scale
        ctx.strokeStyle = stage ? ink.space : ink.surface
        ctx.strokeText(text, x, y)
        ctx.fillStyle = ink.text
        ctx.fillText(text, x, y)
      }
    },
    [shown.nodes, selectedId, hover, focus, labelled, ink, radius, rings, stage],
  )

  const paintArea = useCallback(
    (node: MapNode, area: string, ctx: CanvasRenderingContext2D) => {
      ctx.fillStyle = area
      ctx.beginPath()
      ctx.arc(node.x ?? 0, node.y ?? 0, Math.max(radius(node) + 3, HIT_RADIUS), 0, 2 * Math.PI)
      ctx.fill()
    },
    [radius],
  )

  const linkTouches = useCallback(
    (link: MapLink) =>
      focusId !== null && (endId(link.source) === focusId || endId(link.target) === focusId),
    [focusId],
  )

  const linkPicked = useCallback(
    (link: MapLink) =>
      selectedId !== null &&
      (endId(link.source) === selectedId || endId(link.target) === selectedId),
    [selectedId],
  )

  const ready = width > 0 && shownHeight > 0
  const notice = failed ?? blocked
  const top = ranked.slice(0, 24)
  return (
    <>
      <div
        ref={frame}
        className="knowledge-map__canvas"
        data-variant={variant}
        data-space={space || stage ? '' : undefined}
        data-notice={notice ? '' : undefined}
        style={height === 'fill' || notice ? undefined : { height: shownHeight }}
        role={notice ? undefined : 'img'}
        aria-label={notice ? undefined : label}
        data-pointer={hover ? 'node' : undefined}
      >
        {failed ? (
          <StateView state="failed" message={failed} />
        ) : blocked ? (
          <StateView state="blocked" message={blocked} />
        ) : loading ? (
          <StateView state="loading" message={label} />
        ) : ready && space ? (
          <Suspense fallback={<StateView state="loading" message={label} />}>
            <KnowledgeMapSpace
              nodes={shown.nodes as never}
              links={shown.links as never}
              width={width}
              height={shownHeight}
              background={ink.space}
              glow={env.dark && !env.look}
              colour={colour}
              dim={(c) => mixHex(c, ink.space, 0.8)}
              ink={{ line: ink.spaceInk }}
              focus={focus}
              labelled={labelled}
              selectedId={selectedId}
              paused={env.hidden}
              immersive={variant === 'full'}
              inset={inset}
              command={command}
              label={shortLabel}
              onHover={setHover}
              onSelect={onSelect}
            />
          </Suspense>
        ) : ready ? (
          <Suspense fallback={<StateView state="loading" message={label} />}>
            <ForceGraph2D
              ref={attachGraph}
              graphData={shown}
              maxZoom={MAX_ZOOM}
              width={width}
              height={shownHeight}
              backgroundColor="rgba(0,0,0,0)"
              nodeId="id"
              nodeCanvasObject={paintNode}
              nodePointerAreaPaint={paintArea}
              onRenderFramePost={paintLabels}
              linkColor={(link) => (linkTouches(link) ? ink.muted : ink.line)}
              linkWidth={(link) => (linkTouches(link) ? 1.6 : 0.6)}
              linkDirectionalParticles={(link) => (!still && linkPicked(link) ? 2 : 0)}
              linkDirectionalParticleWidth={2.2}
              linkDirectionalParticleColor={() => ink.muted}
              warmupTicks={tuned ? (still ? 300 : 220) : still ? 200 : 120}
              cooldownTicks={still ? 0 : 80}
              d3VelocityDecay={0.32}
              enableNodeDrag={false}
              enableZoomInteraction={variant !== 'card'}
              onNodeHover={(node) => setHover(node ? String(node.id) : null)}
              onNodeClick={(node) => onSelect?.(String(node.id))}
              onBackgroundClick={() => onSelect?.(null)}
              onEngineStop={() => {
                for (const node of shown.nodes) {
                  node.fx = node.x
                  node.fy = node.y
                }
                if (fitted.current) return
                fitted.current = true
                if (graph.current) placeView(graph.current, still ? 0 : 600)
              }}
            />
          </Suspense>
        ) : null}
      </div>
      {onSelect && top.length > 0 && (
        <ul className="tw:sr-only">
          {top.map((node) => (
            <li key={node.id}>
              <Button variant="invisible" size="small" onClick={() => onSelect(node.id)}>
                {node.label}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

const DOUBLE_CLICK_MS = 220
const LONG_PRESS_MS = 500

function Legend({
  groups,
  palette = groups,
  hidden,
  onToggle,
  onOnly,
  onReset,
  floating = false,
}: {
  groups: readonly KnowledgeMapGroup[]
  palette?: readonly KnowledgeMapGroup[]
  hidden: ReadonlySet<string>
  onToggle: (key: string) => void
  onOnly?: (key: string) => void
  onReset: () => void
  floating?: boolean
}) {
  const env = useMotionEnv()
  const pending = useRef<number | null>(null)
  const holding = useRef<number | null>(null)
  const held = useRef(false)
  useEffect(
    () => () => {
      if (pending.current !== null) window.clearTimeout(pending.current)
      if (holding.current !== null) window.clearTimeout(holding.current)
    },
    [],
  )
  if (groups.length === 0) return null
  const isolating = Boolean(onOnly) && groups.length > 1
  const release = () => {
    if (holding.current !== null) window.clearTimeout(holding.current)
    holding.current = null
  }
  const press = (key: string) => {
    if (held.current) {
      held.current = false
      return
    }
    if (!isolating) return onToggle(key)
    if (pending.current !== null) window.clearTimeout(pending.current)
    pending.current = window.setTimeout(() => {
      pending.current = null
      onToggle(key)
    }, DOUBLE_CLICK_MS)
  }
  const isolate = (key: string) => {
    if (pending.current !== null) window.clearTimeout(pending.current)
    pending.current = null
    onOnly?.(key)
  }
  const hold = (event: ReactPointerEvent<HTMLButtonElement>, key: string) => {
    held.current = false
    if (!isolating || event.pointerType === 'mouse') return
    release()
    holding.current = window.setTimeout(() => {
      holding.current = null
      held.current = true
      isolate(key)
    }, LONG_PRESS_MS)
  }
  const shortcut = (event: ReactKeyboardEvent<HTMLButtonElement>, key: string) => {
    held.current = false
    if (!isolating || event.key !== 'Enter' || !event.shiftKey) return
    event.preventDefault()
    isolate(key)
  }
  return (
    <ul
      className="knowledge-map__legend"
      data-floating={floating ? '' : undefined}
      aria-label="Show or hide a type on the map"
    >
      {groups.map((group) => {
        const off = hidden.has(group.key)
        return (
          <li key={group.key}>
            <Button
              type="button"
              variant="invisible"
              size="small"
              aria-pressed={!off}
              title={
                isolating
                  ? `${off ? 'Show' : 'Hide'} ${group.label.toLowerCase()}. To show only them, double-click, press Shift+Enter or press and hold.`
                  : undefined
              }
              aria-keyshortcuts={isolating ? 'Shift+Enter' : undefined}
              onClick={() => press(group.key)}
              onDoubleClick={isolating ? () => isolate(group.key) : undefined}
              onKeyDown={(event) => shortcut(event, group.key)}
              onPointerDown={(event) => hold(event, group.key)}
              onPointerUp={release}
              onPointerLeave={release}
              onPointerCancel={release}
              onContextMenu={(event) => {
                if (held.current || holding.current !== null) event.preventDefault()
              }}
            >
              <span className="knowledge-map__key" data-off={off ? '' : undefined}>
                <span
                  className="knowledge-map__dot"
                  style={
                    {
                      '--knowledge-map-dot': knowledgeMapColor(palette, group.key, env.dark),
                    } as CSSProperties
                  }
                  aria-hidden="true"
                />
                {group.count !== undefined && (
                  <span className="knowledge-map__count">{group.count}</span>
                )}
                {group.label}
              </span>
            </Button>
          </li>
        )
      })}
      {hidden.size > 0 && (
        <li className="knowledge-map__hidden">
          <Button type="button" variant="inline" size="small" onClick={onReset}>
            Show all
          </Button>
        </li>
      )}
    </ul>
  )
}

export function KnowledgeMap({
  label,
  nodes,
  links,
  groups,
  title,
  meta,
  actions,
  selectedId = null,
  onSelect,
  height = 320,
  bare = false,
  loading = false,
  failed,
  blocked,
  collapsed = false,
  onCollapsedChange,
  onExplore,
  rings = false,
  legend: showLegend = false,
  view = '2d',
  onViewChange,
}: KnowledgeMapProps) {
  const listed = useMemo(() => groups.filter((group) => group.count !== 0), [groups])
  const legend = useHiddenGroups(listed)
  const spaceOffered = useSpaceOffered()
  const canvas = (
    <MapCanvas
      key={view}
      label={label}
      nodes={nodes}
      links={links}
      groups={groups}
      selectedId={selectedId}
      onSelect={onSelect}
      height={height}
      variant={bare ? 'bare' : 'card'}
      hidden={legend.hidden}
      loading={loading}
      failed={failed}
      blocked={blocked}
      rings={rings}
      view={view}
    />
  )
  const key = (
    <Legend
      groups={listed}
      palette={groups}
      hidden={legend.hidden}
      onToggle={legend.toggle}
      onOnly={legend.only}
      onReset={legend.reset}
    />
  )
  if (bare)
    return (
      <div className="knowledge-map knowledge-map--bare">
        {canvas}
        {showLegend && key}
      </div>
    )
  return (
    <section
      className="knowledge-map"
      data-collapsed={collapsed ? '' : undefined}
      aria-label={typeof title === 'string' ? title : label}
    >
      <div className="knowledge-map__head">
        <div className="knowledge-map__text">
          {title && <h2 className="knowledge-map__title">{title}</h2>}
          {meta && !collapsed && <p className="knowledge-map__meta">{meta}</p>}
        </div>
        <div className="knowledge-map__actions">
          {actions}
          {onViewChange && spaceOffered && !collapsed && !failed && !blocked && (
            <MapViewSwitch view={view} onChange={onViewChange} />
          )}
          {onExplore && !collapsed && (
            <Button type="button" variant="secondary" size="small" onClick={onExplore}>
              <Maximize2 />
              Explore
            </Button>
          )}
          {onCollapsedChange && (
            <IconButton
              variant="invisible"
              size="icon-sm"
              label={collapsed ? 'Show the map' : 'Hide the map'}
              aria-expanded={!collapsed}
              onClick={() => onCollapsedChange(!collapsed)}
            >
              <span className="knowledge-map__chevron" data-collapsed={collapsed ? '' : undefined}>
                <ChevronDown />
              </span>
            </IconButton>
          )}
        </div>
      </div>
      {!collapsed && (
        <>
          {canvas}
          {key}
        </>
      )}
    </section>
  )
}

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])'

function keepFocusInside(event: ReactKeyboardEvent<HTMLElement>) {
  if (event.key !== 'Tab') return
  const items = [...event.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (el) => el.offsetParent !== null,
  )
  const first = items[0]
  const last = items[items.length - 1]
  if (!first || !last) return
  const active = document.activeElement
  if (event.shiftKey && (active === first || !event.currentTarget.contains(active))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (active === last || !event.currentTarget.contains(active))) {
    event.preventDefault()
    first.focus()
  }
}

export function KnowledgeMapExplorer({
  open,
  onClose,
  title,
  meta,
  label,
  nodes,
  links,
  groups,
  selectedId = null,
  onSelect,
  panels = [],
  query: controlledQuery,
  onQueryChange,
  results: providedResults,
  resultsNote,
  onAsk,
  view = '2d',
  onViewChange,
  searchPlaceholder = 'Find a client, person, project… or ask',
  failed,
  blocked,
}: KnowledgeMapExplorerProps) {
  const brand = useBrand()
  const legend = useHiddenGroups(groups)
  const spaceOffered = useSpaceOffered()
  const [ownQuery, setOwnQuery] = useState('')
  const query = controlledQuery ?? ownQuery
  const setQuery = (next: string) => {
    if (onQueryChange) onQueryChange(next)
    else setOwnQuery(next)
    setActive(0)
  }
  const [active, setActive] = useState(0)
  const [command, setCommand] = useState<KnowledgeMapCommand | null>(null)
  const frame = useRef<HTMLDivElement>(null)
  const groupLabel = useMemo(() => new Map(groups.map((g) => [g.key, g.one ?? g.label])), [groups])
  const term = query.trim()
  const results = useMemo(
    () => (term ? (providedResults ?? rankKnowledgeMatches(term, nodes)) : []),
    [term, providedResults, nodes],
  )
  const spotlight = useMemo(
    () => (results.length > 0 ? new Set(results.map((r) => r.id)) : null),
    [results],
  )
  const options = results.length + (term && onAsk ? 1 : 0)
  const newest = panels[panels.length - 1]
  const lastPanel = newest ? `${newest.key}:${newest.title}:${selectedId ?? ''}` : null
  const lastTitle = useRef<HTMLHeadingElement>(null)
  const hadPanel = useRef(false)
  useEffect(() => {
    if (!open) return
    if (lastPanel) lastTitle.current?.focus({ preventScroll: true })
    else if (hadPanel.current)
      frame.current?.closest<HTMLElement>('.knowledge-explorer')?.focus({ preventScroll: true })
    hadPanel.current = lastPanel !== null
  }, [open, lastPanel])

  if (!open) return null

  const pick = (id: string) => {
    setQuery('')
    onSelect?.(id)
  }
  const choose = (index: number) => {
    const hit = results[index]
    if (hit) pick(hit.id)
    else if (term && onAsk) onAsk(term)
  }
  const zoom = (kind: KnowledgeMapCommand['kind']) => setCommand({ kind, at: Date.now() })
  const inset = panels.length === 0 ? 0 : panels.length * PANEL_WIDTH

  return (
    <FullScreenModal
      className="knowledge-explorer"
      aria-label={typeof title === 'string' ? title : label}
      onEscapeKeyDown={(event) => {
        event.preventDefault()
        if (!frame.current?.closest('.knowledge-explorer')?.contains(document.activeElement)) return
        if (term) {
          setQuery('')
          return
        }
        const last = panels[panels.length - 1]
        if (last) last.onClose()
        else onClose()
      }}
    >
      <div
        ref={frame}
        className="knowledge-explorer__frame"
        style={{ '--knowledge-explorer-inset': `${inset}px` } as CSSProperties}
        onKeyDown={keepFocusInside}
      >
        <div className="knowledge-explorer__stage">
          <MapCanvas
            key={view}
            label={label}
            nodes={nodes}
            links={links}
            groups={groups}
            selectedId={selectedId}
            onSelect={onSelect}
            height="fill"
            variant="full"
            hidden={legend.hidden}
            inset={inset}
            spotlight={spotlight}
            command={command}
            failed={failed}
            blocked={blocked}
            view={view}
          />
        </div>
        <div className="knowledge-explorer__bar">
          <div className="knowledge-explorer__heading">
            <h2 className="knowledge-explorer__title">{title}</h2>
            {meta && <p className="knowledge-explorer__meta">{meta}</p>}
          </div>
          <div className="knowledge-explorer__search">
            <SearchInput
              value={query}
              onValueChange={setQuery}
              allowClear
              disableDebounce
              placeholder={searchPlaceholder}
              aria-label="Find on the map"
              aria-controls="knowledge-explorer-results"
              aria-activedescendant={term ? `knowledge-result-${active}` : undefined}
              onKeyDown={(event) => {
                if (event.key === 'ArrowDown' && options > 0) {
                  event.preventDefault()
                  setActive((i) => (i + 1) % options)
                } else if (event.key === 'ArrowUp' && options > 0) {
                  event.preventDefault()
                  setActive((i) => (i - 1 + options) % options)
                } else if (event.key === 'Enter' && options > 0) {
                  event.preventDefault()
                  choose(active)
                }
              }}
            />
            {term && (
              <div
                className="knowledge-explorer__results"
                id="knowledge-explorer-results"
                role="listbox"
                aria-label="Matches"
              >
                {resultsNote && <p className="knowledge-explorer__empty">{resultsNote}</p>}
                {results.length === 0 && !resultsNote && (
                  <p className="knowledge-explorer__empty">
                    Nothing named “{term}” in what {brand.full} knows.
                  </p>
                )}
                {results.map((node, index) => (
                  <ListRow
                    key={node.id}
                    id={`knowledge-result-${index}`}
                    role="option"
                    aria-selected={index === active}
                    selected={index === active || node.id === selectedId}
                    mark={
                      <span
                        className="knowledge-map__dot"
                        style={
                          {
                            '--knowledge-map-dot': knowledgeMapColor(groups, node.group),
                          } as CSSProperties
                        }
                        aria-hidden="true"
                      />
                    }
                    title={highlightMatch(node.label, term)}
                    meta={groupLabel.get(node.group) ?? node.group}
                    onMouseMove={() => setActive(index)}
                    onClick={() => pick(node.id)}
                  />
                ))}
                {onAsk && (
                  <ListRow
                    id={`knowledge-result-${results.length}`}
                    role="option"
                    aria-selected={active === results.length}
                    selected={active === results.length}
                    mark={<SparklesIcon size={14} aria-hidden />}
                    title={`Ask ${brand.full}: “${term}”`}
                    onMouseMove={() => setActive(results.length)}
                    onClick={() => onAsk(term)}
                  />
                )}
              </div>
            )}
          </div>
          <span className="knowledge-explorer__close">
            <IconButton variant="invisible" size="icon-sm" label="Close the map" onClick={onClose}>
              <X />
            </IconButton>
          </span>
        </div>
        <Legend
          groups={groups}
          hidden={legend.hidden}
          onToggle={legend.toggle}
          onOnly={legend.only}
          onReset={legend.reset}
          floating
        />
        {!failed && !blocked && (
          <div className="knowledge-explorer__controls">
            {onViewChange && spaceOffered && <MapViewSwitch view={view} onChange={onViewChange} />}
            <div className="knowledge-explorer__zoom" role="group" aria-label="Zoom">
              <IconButton
                variant="invisible"
                size="icon-sm"
                label="Zoom in"
                onClick={() => zoom('in')}
              >
                <Plus />
              </IconButton>
              <IconButton
                variant="invisible"
                size="icon-sm"
                label="Zoom out"
                onClick={() => zoom('out')}
              >
                <Minus />
              </IconButton>
              <IconButton
                variant="invisible"
                size="icon-sm"
                label="Fit to view"
                onClick={() => zoom('fit')}
              >
                <Scan />
              </IconButton>
            </div>
          </div>
        )}
        {panels.length > 0 && (
          <div className="knowledge-explorer__panels" data-count={panels.length}>
            {panels.map((panel) => (
              <section
                key={panel.key}
                className="knowledge-explorer__panel"
                aria-label={panel.title}
              >
                <header className="knowledge-explorer__panel-head">
                  {panel.above}
                  <div className="knowledge-explorer__panel-row">
                    {panel.leading}
                    <div className="knowledge-explorer__panel-text">
                      <h3
                        ref={panel === newest ? lastTitle : undefined}
                        tabIndex={-1}
                        className="knowledge-explorer__panel-title"
                      >
                        {panel.title}
                      </h3>
                      {panel.subtitle && (
                        <div className="knowledge-explorer__panel-sub">{panel.subtitle}</div>
                      )}
                    </div>
                    {panel.actions}
                    <IconButton
                      variant="invisible"
                      size="icon-sm"
                      label={`Close ${panel.title}`}
                      onClick={panel.onClose}
                    >
                      <X />
                    </IconButton>
                  </div>
                  {panel.toolbar}
                </header>
                <div className="knowledge-explorer__panel-body">{panel.content}</div>
              </section>
            ))}
          </div>
        )}
      </div>
    </FullScreenModal>
  )
}

export function KnowledgeMapExcerpt({ text: raw, quote }: { text: string; quote: string }) {
  const text = raw.replace(/^#{1,6}\s+/gm, '')
  const at = quote ? text.indexOf(quote) : -1
  if (at < 0) return <p className="knowledge-map__excerpt">{text}</p>
  return (
    <p className="knowledge-map__excerpt">
      {text.slice(0, at)}
      <mark className="knowledge-map__quote">{quote}</mark>
      {text.slice(at + quote.length)}
    </p>
  )
}
