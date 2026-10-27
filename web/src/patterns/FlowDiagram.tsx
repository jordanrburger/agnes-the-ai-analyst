import {
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  ReactFlowProvider,
  getSmoothStepPath,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  CheckIcon,
  ClockIcon,
  LayersIcon,
  PlayIcon,
  RepeatIcon,
  ShieldCheckIcon,
  SparklesIcon,
  SplitIcon,
  UserIcon,
  WorkflowIcon,
  ZapIcon,
  FlagIcon,
} from '@keboola/design/icons'
import { useEffect, useMemo, useRef, useState, type ComponentType, type ReactNode } from 'react'
import { LogoOrMonogram } from './LogoOrMonogram'
import { StateView } from './StateView'
import { StatusMark } from './StatusMark'
import {
  MAX_FLOW_NODES,
  NARROW_PX,
  layoutFlow,
  marksStatus,
  narrowViewport,
  narrowZoom,
  overflowsNarrow,
  nextVertical,
  roundedPath,
  type FlowEdgeSpec,
  type FlowGlyph,
  type FlowLayout,
  type FlowNodeSpec,
  type FlowStatus,
  type PlacedEdge,
} from './flowLayout'
import './FlowDiagram.css'

const GLYPHS: Record<FlowGlyph, ComponentType<{ size?: number; 'aria-hidden'?: boolean }>> = {
  agent: SparklesIcon,
  action: ZapIcon,
  person: UserIcon,
  approval: ShieldCheckIcon,
  schedule: ClockIcon,
  start: PlayIcon,
  decision: SplitIcon,
  fork: LayersIcon,
  repeat: RepeatIcon,
  workflow: WorkflowIcon,
  check: CheckIcon,
  end: FlagIcon,
}

interface CardData extends Record<string, unknown> {
  spec: FlowNodeSpec
  status: FlowStatus | undefined
  unreached: boolean
  vertical: boolean
  selected: boolean
  onOpen: ((id: string) => void) | undefined
}

type FlowCard = Node<CardData, 'card'>
type FlowGroup = Node<CardData, 'group'>

function Mark({ spec }: { spec: FlowNodeSpec }) {
  if (spec.logo) {
    return (
      <span className="flow-diagram__mark" data-tone={spec.tone}>
        <LogoOrMonogram name={spec.logo} size={32} />
      </span>
    )
  }
  const Glyph = GLYPHS[spec.glyph]
  return (
    <span className="flow-diagram__mark" data-tone={spec.tone}>
      <Glyph size={spec.shape === 'pill' || spec.shape === 'end' ? 14 : 17} aria-hidden />
    </span>
  )
}

function Badge({ status }: { status: FlowStatus }) {
  return (
    <span className="flow-diagram__badge" data-tone={status.tone} data-skipped={status.skipped}>
      <StatusMark tone={status.tone} label={status.label} />
    </span>
  )
}

function Handles({ vertical }: { vertical: boolean }) {
  return (
    <>
      <Handle
        type="target"
        position={vertical ? Position.Top : Position.Left}
        isConnectable={false}
      />
      <Handle
        type="source"
        position={vertical ? Position.Bottom : Position.Right}
        isConnectable={false}
      />
    </>
  )
}

function describe(spec: FlowNodeSpec, status: FlowStatus | undefined): string {
  return [spec.kindLabel, spec.title, spec.detail, status?.label].filter(Boolean).join(', ')
}

function CardBody({ spec }: { spec: FlowNodeSpec }) {
  if (spec.shape === 'pill' || spec.shape === 'end') {
    return (
      <>
        <Mark spec={spec} />
        <span className="flow-diagram__pill-title">{spec.title}</span>
      </>
    )
  }
  return (
    <>
      <Mark spec={spec} />
      <span className="flow-diagram__text">
        {spec.kindLabel ? <span className="flow-diagram__kind">{spec.kindLabel}</span> : null}
        <span className="flow-diagram__title">{spec.title}</span>
        {spec.detail ? <span className="flow-diagram__detail">{spec.detail}</span> : null}
      </span>
    </>
  )
}

function CardNode({ data }: NodeProps<FlowCard>) {
  const { spec, status, unreached, vertical, selected, onOpen } = data
  const classes = ['flow-diagram__node', `flow-diagram__node--${spec.shape}`]
  const common = {
    className: classes.join(' '),
    'data-tone': spec.tone,
    'data-unreached': unreached || undefined,
    'data-skipped': status?.skipped || undefined,
    'data-selected': selected || undefined,
  }
  return (
    <>
      <Handles vertical={vertical} />
      {spec.openable && onOpen ? (
        <button
          type="button"
          {...common}
          aria-label={describe(spec, status)}
          aria-pressed={selected}
        >
          <CardBody spec={spec} />
        </button>
      ) : (
        <div {...common} role="group" aria-label={describe(spec, status)}>
          <CardBody spec={spec} />
        </div>
      )}
      {status && marksStatus(status) ? <Badge status={status} /> : null}
    </>
  )
}

function GroupNode({ data }: NodeProps<FlowGroup>) {
  const { spec, status, unreached, vertical } = data
  const Glyph = GLYPHS[spec.glyph]
  return (
    <div
      className="flow-diagram__group"
      data-tone={spec.tone}
      data-unreached={unreached || undefined}
      role="group"
      aria-label={describe(spec, status)}
    >
      <Handles vertical={vertical} />
      <div className="flow-diagram__group-head">
        <Glyph size={14} aria-hidden />
        <span className="flow-diagram__group-title">{spec.title}</span>
        {spec.detail ? <span className="flow-diagram__group-detail">{spec.detail}</span> : null}
      </div>
      {status && marksStatus(status) ? <Badge status={status} /> : null}
    </div>
  )
}

interface LinkData extends Record<string, unknown> {
  points: PlacedEdge['points']
  labelAt: PlacedEdge['labelAt']
  title: string | undefined
}

function LinkEdge(props: EdgeProps<Edge<LinkData, 'link'>>) {
  const { id, data, markerEnd, label } = props
  const [fallback, fx, fy] = getSmoothStepPath({
    sourceX: props.sourceX,
    sourceY: props.sourceY,
    targetX: props.targetX,
    targetY: props.targetY,
    sourcePosition: props.sourcePosition,
    targetPosition: props.targetPosition,
    borderRadius: 12,
    offset: 18,
  })
  const routed = data && data.points.length >= 2
  const path = routed ? roundedPath(data.points) : fallback
  const at = routed && data.labelAt ? data.labelAt : { x: fx, y: fy }
  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd} />
      {label ? (
        <EdgeLabelRenderer>
          <div
            className="flow-diagram__edge-label"
            title={data?.title}
            style={{ transform: `translate(-50%, -50%) translate(${at.x}px, ${at.y}px)` }}
          >
            {label}
          </div>
        </EdgeLabelRenderer>
      ) : null}
    </>
  )
}

const NODE_TYPES = { card: CardNode, group: GroupNode }
const EDGE_TYPES = { link: LinkEdge }

export interface FlowDiagramProps {
  label: string
  nodes: readonly FlowNodeSpec[]
  edges: readonly FlowEdgeSpec[]
  statuses?: Readonly<Record<string, FlowStatus>>
  selectedId?: string | null
  onOpen?: (id: string) => void
}

interface Overlay {
  statuses: FlowDiagramProps['statuses']
  selectedId: string | null | undefined
  onOpen: FlowDiagramProps['onOpen']
}

function toFlow(
  layout: FlowLayout,
  specs: ReadonlyMap<string, FlowNodeSpec>,
  props: Overlay,
): { nodes: Node[]; edges: Edge[] } {
  const ordered = [...layout.nodes].sort(
    (a, b) => Number(a.parent !== undefined) - Number(b.parent !== undefined),
  )
  const tracked = props.statuses !== undefined
  const nodes: Node[] = ordered.map((placed) => {
    const spec = specs.get(placed.id) as FlowNodeSpec
    const status = props.statuses?.[placed.id]
    return {
      id: placed.id,
      type: placed.group ? 'group' : 'card',
      position: { x: placed.x, y: placed.y },
      parentId: placed.parent,
      extent: placed.parent ? 'parent' : undefined,
      width: placed.width,
      height: placed.height,
      draggable: false,
      selectable: false,
      focusable: false,
      connectable: false,
      deletable: false,
      data: {
        spec,
        status,
        unreached: tracked && !status,
        vertical: layout.vertical,
        selected: props.selectedId === placed.id,
        onOpen: props.onOpen,
      } satisfies CardData,
    }
  })
  const edges: Edge[] = layout.edges.map((edge) => ({
    id: edge.id,
    type: 'link',
    source: edge.from,
    target: edge.to,
    label: edge.label,
    focusable: false,
    selectable: false,
    deletable: false,
    data: { points: edge.points, labelAt: edge.labelAt, title: edge.title } satisfies LinkData,
    markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
  }))
  return { nodes, edges }
}

function useWidth(ref: React.RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const element = ref.current
    if (!element) return
    setWidth(element.clientWidth)
    const observer = new ResizeObserver(() => setWidth(element.clientWidth))
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref])
  return width
}

function Canvas({
  label,
  nodes,
  statuses,
  selectedId,
  onOpen,
  narrow,
  layout,
  height,
  width,
}: Pick<FlowDiagramProps, 'label' | 'nodes' | 'statuses' | 'selectedId' | 'onOpen'> & {
  height: number
  width: number
  narrow: boolean
  layout: FlowLayout
}) {
  const specs = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes])
  const flow = useMemo(
    () => toFlow(layout, specs, { statuses, selectedId, onOpen }),
    [layout, specs, statuses, selectedId, onOpen],
  )
  const { fitView, setViewport } = useReactFlow()
  const overflowing = narrow && overflowsNarrow(width, layout.width)
  const focusId = nodes[0]?.id
  useEffect(() => {
    if (narrow) void setViewport(narrowViewport(layout, width, focusId), { duration: 0 })
    else void fitView({ padding: 0.1, maxZoom: 1, duration: 0 })
  }, [fitView, setViewport, layout, height, narrow, width, focusId])
  return (
    <ReactFlow
      nodes={flow.nodes}
      edges={flow.edges}
      nodeTypes={NODE_TYPES}
      edgeTypes={EDGE_TYPES}
      fitView={!narrow}
      fitViewOptions={{ padding: 0.1, maxZoom: 1 }}
      minZoom={0.3}
      maxZoom={1.6}
      nodesDraggable={false}
      nodesConnectable={false}
      nodesFocusable={false}
      edgesFocusable={false}
      elementsSelectable={false}
      deleteKeyCode={null}
      selectionKeyCode={null}
      multiSelectionKeyCode={null}
      panOnDrag={!narrow || overflowing}
      panOnScroll={false}
      zoomOnScroll={false}
      zoomOnDoubleClick={false}
      preventScrolling={false}
      proOptions={{ hideAttribution: true }}
      onNodeClick={(_, node) => {
        if (specs.get(node.id)?.openable) onOpen?.(node.id)
      }}
      aria-label={label}
    >
      <Controls showInteractive={false} position="bottom-right" />
    </ReactFlow>
  )
}

function Frame({ children, height }: { children: ReactNode; height: number }) {
  return (
    <div className="flow-diagram__canvas" style={{ height }}>
      {children}
    </div>
  )
}

interface RowMemo {
  nodes: unknown
  edges: unknown
  width: number
}

function rowFor(memo: RowMemo | null, nodes: unknown, edges: unknown): number | null {
  return memo && memo.nodes === nodes && memo.edges === edges ? memo.width : null
}

function frameHeight(layout: FlowLayout, width: number, narrow: boolean): number {
  const scale = Math.min(1, Math.max(width - 24, 1) / Math.max(layout.width, 1))
  return Math.round(
    narrow
      ? Math.min(Math.max(240, layout.height * narrowZoom(width, layout.width) + 56), 1600)
      : Math.min(Math.max(260, layout.height * scale + 64), layout.vertical ? 1600 : 640),
  )
}

function Diagram({ label, nodes, edges, statuses, selectedId, onOpen }: FlowDiagramProps) {
  const hostRef = useRef<HTMLDivElement>(null)
  const width = useWidth(hostRef)
  const widthRef = useRef(width)
  widthRef.current = width
  const narrow = width > 0 && width < NARROW_PX
  const [vertical, setVertical] = useState(false)
  const [layout, setLayout] = useState<FlowLayout | null>(null)
  const [failed, setFailed] = useState(false)
  const row = useRef<RowMemo | null>(null)
  const tooBig = nodes.length > MAX_FLOW_NODES
  const measured = width > 0

  useEffect(() => {
    if (!measured || tooBig) return
    const wanted = nextVertical(vertical, width, rowFor(row.current, nodes, edges))
    if (wanted !== vertical) setVertical(wanted)
  }, [measured, tooBig, width, vertical, nodes, edges])

  useEffect(() => {
    if (!measured || tooBig) return
    let stale = false
    setFailed(false)
    layoutFlow(nodes, edges, vertical, narrow)
      .then((next) => {
        if (stale) return
        if (!vertical) row.current = { nodes, edges, width: next.width }
        setLayout(next)
        const wanted = nextVertical(vertical, widthRef.current, rowFor(row.current, nodes, edges))
        if (wanted !== vertical) setVertical(wanted)
      })
      .catch(() => {
        if (!stale) setFailed(true)
      })
    return () => {
      stale = true
    }
  }, [measured, tooBig, nodes, edges, vertical, narrow])

  let content: ReactNode
  let hint = false
  if (tooBig) {
    content = (
      <StateView state="empty" message="This workflow is too large to draw. Use the list below." />
    )
  } else if (failed) {
    content = (
      <StateView
        state="failed"
        message="The diagram could not be drawn. The list below has every step."
      />
    )
  } else if (!layout) {
    content = <StateView state="loading" message="Drawing the workflow…" />
  } else {
    const height = frameHeight(layout, width, narrow)
    content = (
      <Frame height={height}>
        <Canvas
          key={`${layout.vertical}:${layout.width}:${layout.height}:${height}`}
          label={label}
          nodes={nodes}
          statuses={statuses}
          selectedId={selectedId}
          onOpen={onOpen}
          layout={layout}
          height={height}
          width={width}
          narrow={narrow}
        />
      </Frame>
    )
    hint = narrow && overflowsNarrow(width, layout.width)
  }
  return (
    <div ref={hostRef} className="flow-diagram" data-narrow={narrow || undefined}>
      {content}
      {hint ? <p className="flow-diagram__hint">Drag to see the whole diagram</p> : null}
    </div>
  )
}

export function FlowDiagram(props: FlowDiagramProps) {
  return (
    <ReactFlowProvider>
      <Diagram {...props} />
    </ReactFlowProvider>
  )
}
