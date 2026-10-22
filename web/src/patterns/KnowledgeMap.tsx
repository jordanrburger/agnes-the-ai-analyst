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
import { Button } from '@keboola/design'
import { Maximize2, Minimize2 } from '@keboola/design/icons'
import type {
  ForceGraphMethods,
  ForceGraphProps,
  LinkObject,
  NodeObject,
} from 'react-force-graph-2d'
import { IconButton } from './IconButton'
import { identityByName, type IdentityName } from './identityColors'
import { useMotionEnv } from './motion/motionEnv'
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
  count?: number
}

export interface KnowledgeMapProps {
  label: string
  nodes: readonly KnowledgeMapNode[]
  links: readonly KnowledgeMapLink[]
  groups: readonly KnowledgeMapGroup[]
  title?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  selectedId?: string | null
  onSelect?: (id: string | null) => void
  height?: number
  expandable?: boolean
  bare?: boolean
  loading?: boolean
  failed?: string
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

interface Ink {
  text: string
  muted: string
  surface: string
  line: string
  font: string
}

const LABELS_PER_GROUP = 2
const LABEL_MAX = 24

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
    font: style?.fontFamily ?? 'sans-serif',
  }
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
  expandable = false,
  bare = false,
  loading = false,
  failed,
}: KnowledgeMapProps) {
  const env = useMotionEnv()
  const still = env.reduced || !env.look
  const frame = useRef<HTMLDivElement>(null)
  const graph = useRef<MapMethods | undefined>(undefined)
  const fitted = useRef(false)
  const shaped = useRef(false)
  const [width, setWidth] = useState(0)
  const [hover, setHover] = useState<string | null>(null)
  const [expanded, setExpanded] = useState(false)
  const [ink, setInk] = useState<Ink>(() => readInk(null))
  const fitHeight = width > 0 && width < 560 ? Math.min(height, Math.round(width * 0.8)) : height
  const shownHeight = expanded ? Math.max(560, Math.round(fitHeight * 1.8)) : fitHeight

  useEffect(() => {
    const element = frame.current
    if (!element) return
    setInk(readInk(element))
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.round(entry.contentRect.width))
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
    if (width === 0) return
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
  }, [width, shownHeight, data, still])

  useEffect(() => {
    if (!selectedId || !graph.current) return
    const node = data.nodes.find((n) => n.id === selectedId)
    if (node?.x === undefined || node.y === undefined) return
    graph.current.centerAt(node.x, node.y, still ? 0 : 500)
  }, [selectedId, data.nodes, still])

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
      const order = [...data.nodes].sort(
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
        const size = 11.5 / scale
        ctx.font = `${node.id === selectedId ? 600 : 500} ${size}px ${ink.font}`
        const text = shortLabel(node.label, chosen)
        const w = ctx.measureText(text).width
        const x = node.x ?? 0
        const y = (node.y ?? 0) + radius(node) + pad
        const box: [number, number, number, number] = [
          x - w / 2 - pad,
          y - pad,
          w + 2 * pad,
          size + 2 * pad,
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
    [data.nodes, selectedId, hover, focus, labelled, ink, radius],
  )

  const paintArea = useCallback(
    (node: MapNode, area: string, ctx: CanvasRenderingContext2D) => {
      ctx.fillStyle = area
      ctx.beginPath()
      ctx.arc(node.x ?? 0, node.y ?? 0, radius(node) + 3, 0, 2 * Math.PI)
      ctx.fill()
    },
    [radius],
  )

  const linkTouches = useCallback(
    (link: MapLink) =>
      focusId !== null && (endId(link.source) === focusId || endId(link.target) === focusId),
    [focusId],
  )

  const top = ranked.slice(0, 24)
  const canvas = (
    <>
      <div
        ref={frame}
        className="knowledge-map__canvas"
        style={{ height: shownHeight }}
        role="img"
        aria-label={label}
        data-pointer={hover ? 'node' : undefined}
      >
        {failed ? (
          <StateView state="failed" message={failed} />
        ) : loading ? (
          <StateView state="loading" message={label} />
        ) : width > 0 ? (
          <Suspense fallback={<StateView state="loading" message={label} />}>
            <ForceGraph2D
              ref={graph}
              graphData={data}
              width={width}
              height={shownHeight}
              backgroundColor="rgba(0,0,0,0)"
              nodeId="id"
              nodeCanvasObject={paintNode}
              nodePointerAreaPaint={paintArea}
              onRenderFramePost={paintLabels}
              linkColor={(link) => (linkTouches(link) ? ink.muted : ink.line)}
              linkWidth={(link) => (linkTouches(link) ? 1.6 : 0.6)}
              linkDirectionalParticles={(link) => (!still && linkTouches(link) ? 2 : 0)}
              linkDirectionalParticleWidth={2.2}
              linkDirectionalParticleColor={() => ink.muted}
              warmupTicks={still ? 200 : 120}
              cooldownTicks={still ? 0 : 80}
              d3VelocityDecay={0.32}
              enableNodeDrag={!still}
              onNodeHover={(node) => setHover(node ? String(node.id) : null)}
              onNodeClick={(node) => onSelect?.(String(node.id))}
              onBackgroundClick={() => onSelect?.(null)}
              onEngineStop={() => {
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

  if (bare) return <div className="knowledge-map knowledge-map--bare">{canvas}</div>

  return (
    <section className="knowledge-map" aria-label={typeof title === 'string' ? title : label}>
      {(title || meta || actions || expandable) && (
        <div className="knowledge-map__head">
          <div className="knowledge-map__text">
            {title && <h2 className="knowledge-map__title">{title}</h2>}
            {meta && <p className="knowledge-map__meta">{meta}</p>}
          </div>
          <div className="knowledge-map__actions">
            {actions}
            {expandable && (
              <IconButton
                variant="invisible"
                size="icon-sm"
                label={expanded ? 'Make the map smaller' : 'Make the map bigger'}
                aria-pressed={expanded}
                onClick={() => {
                  fitted.current = false
                  setExpanded((v) => !v)
                }}
              >
                {expanded ? <Minimize2 /> : <Maximize2 />}
              </IconButton>
            )}
          </div>
        </div>
      )}
      {canvas}
      {groups.length > 0 && (
        <ul className="knowledge-map__legend">
          {groups.map((group) => (
            <li key={group.key} className="knowledge-map__key">
              <span
                className="knowledge-map__dot"
                style={{ '--knowledge-map-dot': colour(group.key) } as CSSProperties}
                aria-hidden="true"
              />
              {group.count !== undefined && (
                <span className="knowledge-map__count">{group.count}</span>
              )}
              {group.label}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
