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
  type ReactNode,
  type RefObject,
} from 'react'
import { Button, FullScreenModal, SearchInput } from '@keboola/design'
import { ChevronDown, Maximize2, X } from '@keboola/design/icons'
import type {
  ForceGraphMethods,
  ForceGraphProps,
  LinkObject,
  NodeObject,
} from 'react-force-graph-2d'
import { IconButton } from './IconButton'
import { identityByName, type IdentityName } from './identityColors'
import { ListRow } from './ListRow'
import { useMotionEnv } from './motion/motionEnv'
import { matchesAllTerms } from './quickFilter'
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

export interface KnowledgeMapProps extends MapData {
  title?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  height?: number
  bare?: boolean
  loading?: boolean
  failed?: string
  collapsed?: boolean
  onCollapsedChange?: (collapsed: boolean) => void
  onExplore?: () => void
}

export interface KnowledgeMapPanel {
  key: string
  title: string
  subtitle?: ReactNode
  actions?: ReactNode
  onClose: () => void
  content: ReactNode
}

export interface KnowledgeMapExplorerProps extends MapData {
  open: boolean
  onClose: () => void
  title: ReactNode
  meta?: ReactNode
  panels?: readonly KnowledgeMapPanel[]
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
  ref?: RefObject<MapMethods | undefined>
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
      return next
    })
  return { hidden, toggle, reveal, reset: () => setHidden(new Set()) }
}

interface CanvasProps extends MapData {
  height: number | 'fill'
  variant: 'card' | 'full' | 'bare'
  hidden: ReadonlySet<string>
  inset?: number
  loading?: boolean
  failed?: string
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
}: CanvasProps) {
  const env = useMotionEnv()
  const still = env.reduced || !env.look
  const frame = useRef<HTMLDivElement>(null)
  const graph = useRef<MapMethods | undefined>(undefined)
  const fitted = useRef(false)
  const shaped = useRef(false)
  const [size, setSize] = useState({ width: 0, height: 0 })
  const [hover, setHover] = useState<string | null>(null)
  const space = variant !== 'bare' && !still && hasWebGL()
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

  const data = useMemo(() => {
    fitted.current = false
    shaped.current = false
    return {
      nodes: nodes.map((n) => ({ ...n })) as MapNode[],
      links: links.map((l) => ({ ...l })) as MapLink[],
    }
  }, [nodes, links])

  const shown = useMemo(() => {
    if (hidden.size === 0) return data
    const nodesShown = data.nodes.filter((n) => !hidden.has(n.group))
    const ids = new Set(nodesShown.map((n) => String(n.id)))
    return {
      nodes: nodesShown,
      links: data.links.filter((l) => ids.has(endId(l.source)) && ids.has(endId(l.target))),
    }
  }, [data, hidden])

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
    const perGroup = new Map<string, number>()
    const out = new Set<string>()
    for (const node of ranked) {
      const seen = perGroup.get(node.group) ?? 0
      if (seen >= LABELS_PER_GROUP) continue
      perGroup.set(node.group, seen + 1)
      out.add(node.id)
    }
    return out
  }, [ranked])
  const maxWeight = ranked[0]?.weight ?? 1

  const focusId = hover ?? selectedId
  const focus = useMemo(() => {
    if (!focusId) return null
    return new Set([focusId, ...(neighbours.get(focusId) ?? [])])
  }, [focusId, neighbours])

  const colour = useCallback(
    (group: string) => knowledgeMapColor(groups, group, env.dark),
    [groups, env.dark],
  )

  const radius = useCallback(
    (node: MapNode) => 3 + 7 * Math.sqrt((node.weight ?? 1) / Math.max(1, maxWeight)),
    [maxWeight],
  )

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
        graph.current.zoomToFit(0, 28)
        window.clearInterval(timer)
      } else if (tries > 40) window.clearInterval(timer)
    }, 100)
    return () => window.clearInterval(timer)
  }, [width, shownHeight, data, still, space])

  useEffect(() => {
    if (space || !selectedId || !graph.current) return
    const node = data.nodes.find((n) => n.id === selectedId)
    if (node?.x === undefined || node.y === undefined) return
    graph.current.centerAt(node.x, node.y, still ? 0 : 500)
  }, [selectedId, data.nodes, still, space])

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
      ctx.strokeStyle = ink.surface
      ctx.stroke()
      ctx.globalAlpha = 1
    },
    [radius, focus, selectedId, hover, colour, ink],
  )

  const paintLabels = useCallback(
    (ctx: CanvasRenderingContext2D, scale: number) => {
      const rank = (node: MapNode) =>
        node.id === selectedId ? 0 : node.id === hover ? 1 : focus?.has(node.id) ? 2 : 3
      const order = [...shown.nodes].sort(
        (a, b) => rank(a) - rank(b) || (b.weight ?? 0) - (a.weight ?? 0),
      )
      const placed: [number, number, number, number][] = []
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
        const box: [number, number, number, number] = [
          x - w / 2 - pad,
          y - pad,
          w + 2 * pad,
          fontSize + 2 * pad,
        ]
        const clash = placed.some(
          ([bx, by, bw, bh]) =>
            box[0] < bx + bw && bx < box[0] + box[2] && box[1] < by + bh && by < box[1] + box[3],
        )
        if (clash && !chosen) continue
        placed.push(box)
        ctx.lineWidth = 3 / scale
        ctx.strokeStyle = ink.surface
        ctx.strokeText(text, x, y)
        ctx.fillStyle = ink.text
        ctx.fillText(text, x, y)
      }
    },
    [shown.nodes, selectedId, hover, focus, labelled, ink, radius],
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
  const top = ranked.slice(0, 24)
  return (
    <>
      <div
        ref={frame}
        className="knowledge-map__canvas"
        data-variant={variant}
        data-space={space ? '' : undefined}
        style={height === 'fill' ? undefined : { height: shownHeight }}
        role="img"
        aria-label={label}
        data-pointer={hover ? 'node' : undefined}
      >
        {failed ? (
          <StateView state="failed" message={failed} />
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
              label={shortLabel}
              onHover={setHover}
              onSelect={onSelect}
            />
          </Suspense>
        ) : ready ? (
          <Suspense fallback={<StateView state="loading" message={label} />}>
            <ForceGraph2D
              ref={graph}
              graphData={shown}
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
              warmupTicks={still ? 200 : 120}
              cooldownTicks={still ? 0 : 80}
              d3VelocityDecay={0.32}
              enableNodeDrag={false}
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
                graph.current?.zoomToFit(still ? 0 : 600, 28)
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

function Legend({
  groups,
  hidden,
  onToggle,
  onReset,
  floating = false,
}: {
  groups: readonly KnowledgeMapGroup[]
  hidden: ReadonlySet<string>
  onToggle: (key: string) => void
  onReset: () => void
  floating?: boolean
}) {
  const env = useMotionEnv()
  if (groups.length === 0) return null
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
              onClick={() => onToggle(group.key)}
            >
              <span className="knowledge-map__key" data-off={off ? '' : undefined}>
                <span
                  className="knowledge-map__dot"
                  style={
                    {
                      '--knowledge-map-dot': knowledgeMapColor(groups, group.key, env.dark),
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
        <li>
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
  collapsed = false,
  onCollapsedChange,
  onExplore,
}: KnowledgeMapProps) {
  const legend = useHiddenGroups(groups)
  const canvas = (
    <MapCanvas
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
    />
  )
  if (bare) return <div className="knowledge-map knowledge-map--bare">{canvas}</div>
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
          <Legend
            groups={groups}
            hidden={legend.hidden}
            onToggle={legend.toggle}
            onReset={legend.reset}
          />
        </>
      )}
    </section>
  )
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
}: KnowledgeMapExplorerProps) {
  const legend = useHiddenGroups(groups)
  const { hidden, reveal } = legend
  const pickedGroup = selectedId ? nodes.find((n) => n.id === selectedId)?.group : undefined
  useEffect(() => {
    if (pickedGroup && hidden.has(pickedGroup)) reveal(pickedGroup)
  }, [pickedGroup, hidden, reveal])
  const [query, setQuery] = useState('')
  const groupLabel = useMemo(() => new Map(groups.map((g) => [g.key, g.one ?? g.label])), [groups])
  const results = useMemo(() => {
    const term = query.trim()
    if (!term) return []
    return [...nodes]
      .filter((n) => matchesAllTerms(n.label, term))
      .sort((a, b) => (b.weight ?? 0) - (a.weight ?? 0))
      .slice(0, SEARCH_RESULTS)
  }, [nodes, query])

  if (!open) return null

  const pick = (id: string) => {
    setQuery('')
    onSelect?.(id)
  }

  return (
    <FullScreenModal
      className="knowledge-explorer"
      aria-label={typeof title === 'string' ? title : label}
      onEscapeKeyDown={(event) => {
        event.preventDefault()
        const last = panels[panels.length - 1]
        if (last) last.onClose()
        else onClose()
      }}
    >
      <div className="knowledge-explorer__stage">
        <MapCanvas
          label={label}
          nodes={nodes}
          links={links}
          groups={groups}
          selectedId={selectedId}
          onSelect={onSelect}
          height="fill"
          variant="full"
          hidden={legend.hidden}
          inset={panels.length === 0 ? 0 : panels.length * PANEL_WIDTH}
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
            placeholder="Find a client, person, topic…"
            aria-label="Find on the map"
            onKeyDown={(event) => {
              if (event.key === 'Enter' && results[0]) pick(results[0].id)
            }}
          />
          {results.length > 0 && (
            <div className="knowledge-explorer__results" aria-label="Matches">
              {results.map((node) => (
                <ListRow
                  key={node.id}
                  selected={node.id === selectedId}
                  title={node.label}
                  sub={groupLabel.get(node.group) ?? node.group}
                  onClick={() => pick(node.id)}
                />
              ))}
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
        onReset={legend.reset}
        floating
      />
      {panels.length > 0 && (
        <div className="knowledge-explorer__panels" data-count={panels.length}>
          {panels.map((panel) => (
            <section key={panel.key} className="knowledge-explorer__panel" aria-label={panel.title}>
              <header className="knowledge-explorer__panel-head">
                <div className="knowledge-explorer__panel-text">
                  <h3 className="knowledge-explorer__panel-title">{panel.title}</h3>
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
              </header>
              <div className="knowledge-explorer__panel-body">{panel.content}</div>
            </section>
          ))}
        </div>
      )}
    </FullScreenModal>
  )
}

export function KnowledgeMapExcerpt({ text, quote }: { text: string; quote: string }) {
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
