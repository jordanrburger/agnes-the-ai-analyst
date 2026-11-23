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
  getViewportForBounds,
  useNodesInitialized,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  CheckIcon,
  CircleAlertIcon,
  ClockIcon,
  EllipsisIcon,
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
  Folder,
  FileText,
  File,
  Lock,
  PlusIcon,
  AppWindowIcon,
  DatabaseIcon,
  PlugIcon,
  GlobeIcon,
  MailIcon,
  PhoneIcon,
  MessageSquareIcon,
  TicketIcon,
  ListTodoIcon,
} from '@keboola/design/icons'
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { IconButton } from './IconButton'
import { LogoOrMonogram } from './LogoOrMonogram'
import { formatNumber } from './numberFormat'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { StateView } from './StateView'
import { StatusMark } from './StatusMark'
import {
  ANCHOR_SIZE,
  BRACKET_HEADER,
  LANE_LABEL_W,
  LANE_PAD,
  MAX_FLOW_NODES,
  NARROW_PX,
  captionFor,
  edgeTitles,
  layoutFlow,
  layoutKey,
  marksStatus,
  narrowViewport,
  narrowZoom,
  overflowsNarrow,
  nextVertical,
  occupiedLanes,
  readingOrder,
  roundedPath,
  type FlowEdgeSpec,
  type FlowGlyph,
  type FlowLane,
  type FlowLayout,
  type FlowNodeSpec,
  type FlowProblem,
  type FlowStatus,
  type PlacedBracket,
  type PlacedEdge,
  type PlacedLane,
  type PlacedRail,
} from './flowLayout'
import './FlowDiagram.css'

const QUIET_DESCRIPTIONS = {
  'node.a11yDescription.default': '',
  'node.a11yDescription.keyboardDisabled': '',
  'edge.a11yDescription.default': '',
}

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
  space: Folder,
  artifact: FileText,
  page: File,
  locked: Lock,
  add: PlusIcon,
  app: AppWindowIcon,
  database: DatabaseIcon,
  plug: PlugIcon,
  globe: GlobeIcon,
  mail: MailIcon,
  phone: PhoneIcon,
  message: MessageSquareIcon,
  ticket: TicketIcon,
  tasks: ListTodoIcon,
}

interface CardData extends Record<string, unknown> {
  spec: FlowNodeSpec
  status: FlowStatus | undefined
  unreached: boolean
  vertical: boolean
  selected: boolean
  laneLabel: string | undefined
  inLane: string | undefined
  onOpen: ((id: string) => void) | undefined
  menu: readonly OverflowMenuItem[] | undefined
  problem: FlowProblem | undefined
  highlighted: boolean
}

interface BackdropData extends Record<string, unknown> {
  lanes: PlacedLane[]
  brackets: PlacedBracket[]
  rails: PlacedRail[]
  specs: ReadonlyMap<string, FlowNodeSpec>
  statuses: FlowDiagramProps['statuses']
  tracked: boolean
  heads: ReadonlySet<string>
  selectedId: string | null | undefined
}

interface SlotData extends Record<string, unknown> {
  spec: FlowNodeSpec
  vertical: boolean
  onInsert: ((id: string) => void) | undefined
  menu: readonly OverflowMenuItem[] | undefined
}

interface HeadData extends Record<string, unknown> {
  spec: FlowNodeSpec
  status: FlowStatus | undefined
  selected: boolean
  selectable: boolean
  menu: readonly OverflowMenuItem[] | undefined
  problem: FlowProblem | undefined
  highlighted: boolean
}

type FlowCard = Node<CardData, 'card'>
type FlowGroup = Node<CardData, 'group'>
type FlowBackdrop = Node<BackdropData, 'lanes'>
type FlowAnchor = Node<Record<string, unknown>, 'anchor'>
type FlowSlot = Node<SlotData, 'slot'>
type FlowHead = Node<HeadData, 'head'>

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

function describe(
  spec: FlowNodeSpec,
  status: FlowStatus | undefined,
  inLane?: string,
  problem?: FlowProblem,
): string {
  return [
    spec.kindLabel,
    spec.title,
    spec.detail,
    status?.label,
    inLane && `in ${inLane}`,
    problem?.label,
  ]
    .filter(Boolean)
    .join(', ')
}

function CardMenu({ spec, items }: { spec: FlowNodeSpec; items: readonly OverflowMenuItem[] }) {
  const label = `More for ${spec.title}`
  return (
    <span className="flow-diagram__menu nopan" data-shape={spec.shape} data-flow-control>
      <OverflowMenu
        label={label}
        items={[...items]}
        trigger={
          <IconButton variant="invisible" size="icon-xs" label={label} tooltip="More actions">
            <EllipsisIcon size={14} aria-hidden />
          </IconButton>
        }
      />
    </span>
  )
}

function ProblemMark({ problem }: { problem: FlowProblem }) {
  return (
    <span className="flow-diagram__problem" title={problem.label} aria-hidden>
      <CircleAlertIcon size={12} aria-hidden />
      {formatNumber(problem.count)}
    </span>
  )
}

function CardBody({ spec, laneLabel }: { spec: FlowNodeSpec; laneLabel: string | undefined }) {
  if (spec.shape === 'pill' || spec.shape === 'end') {
    return (
      <>
        <Mark spec={spec} />
        <span className="flow-diagram__pill-title">{spec.title}</span>
        {laneLabel ? <span className="flow-diagram__kind">{laneLabel}</span> : null}
      </>
    )
  }
  const kind = captionFor(spec.kindLabel, laneLabel)
  return (
    <>
      <Mark spec={spec} />
      <span className="flow-diagram__text">
        {kind ? (
          <span className="flow-diagram__kind" title={kind}>
            {kind}
          </span>
        ) : null}
        <span className="flow-diagram__title">{spec.title}</span>
        {spec.detail ? <span className="flow-diagram__detail">{spec.detail}</span> : null}
      </span>
    </>
  )
}

function CardNode({ data }: NodeProps<FlowCard>) {
  const {
    spec,
    status,
    unreached,
    vertical,
    selected,
    laneLabel,
    inLane,
    onOpen,
    menu,
    problem,
    highlighted,
  } = data
  const classes = ['flow-diagram__node', `flow-diagram__node--${spec.shape}`]
  const label = describe(spec, status, inLane, problem)
  const common = {
    className: classes.join(' '),
    'data-tone': spec.tone,
    'data-unreached': unreached || undefined,
    'data-skipped': status?.skipped || undefined,
    'data-selected': selected || undefined,
    'data-highlighted': highlighted || undefined,
    'data-menu': menu ? true : undefined,
    title: inLane ? `${spec.title}, in ${inLane}` : undefined,
  }
  return (
    <>
      <Handles vertical={vertical} />
      {spec.href ? (
        <a
          {...common}
          href={spec.href}
          aria-label={label}
          aria-current={selected ? 'page' : undefined}
        >
          <CardBody spec={spec} laneLabel={laneLabel} />
        </a>
      ) : spec.openable && onOpen ? (
        <button type="button" {...common} aria-label={label} aria-pressed={selected}>
          <CardBody spec={spec} laneLabel={laneLabel} />
        </button>
      ) : (
        <div {...common} role="group" aria-label={label}>
          <CardBody spec={spec} laneLabel={laneLabel} />
        </div>
      )}
      {menu ? <CardMenu spec={spec} items={menu} /> : null}
      {problem ? <ProblemMark problem={problem} /> : null}
      {status && marksStatus(status) ? <Badge status={status} /> : null}
    </>
  )
}

function GroupTitle({ spec }: { spec: FlowNodeSpec }) {
  const Glyph = GLYPHS[spec.glyph]
  return (
    <>
      <Glyph size={14} aria-hidden />
      <span className="flow-diagram__group-title">{spec.title}</span>
      {spec.detail ? <span className="flow-diagram__group-detail">{spec.detail}</span> : null}
    </>
  )
}

function GroupHead({
  spec,
  label,
  selected,
  selectable,
  menu,
}: {
  spec: FlowNodeSpec
  label: string
  selected: boolean
  selectable: boolean
  menu: readonly OverflowMenuItem[] | undefined
}) {
  return (
    <div className="flow-diagram__group-head">
      {selectable ? (
        <button
          type="button"
          className="flow-diagram__group-select nopan"
          aria-label={label}
          aria-pressed={selected}
        >
          <GroupTitle spec={spec} />
        </button>
      ) : (
        <GroupTitle spec={spec} />
      )}
      {menu ? <CardMenu spec={spec} items={menu} /> : null}
    </div>
  )
}

function GroupNode({ data }: NodeProps<FlowGroup>) {
  const { spec, status, unreached, vertical, selected, onOpen, menu, problem, highlighted } = data
  const selectable = Boolean(spec.openable && onOpen)
  const label = describe(spec, status, undefined, problem)
  return (
    <div
      className="flow-diagram__group"
      data-tone={spec.tone}
      data-unreached={unreached || undefined}
      data-selected={(selectable && selected) || undefined}
      data-highlighted={highlighted || undefined}
      role="group"
      aria-label={label}
    >
      <Handles vertical={vertical} />
      <GroupHead
        spec={spec}
        label={label}
        selected={selected}
        selectable={selectable}
        menu={menu}
      />
      {problem ? <ProblemMark problem={problem} /> : null}
      {status && marksStatus(status) ? <Badge status={status} /> : null}
    </div>
  )
}

function HeadNode({ data }: NodeProps<FlowHead>) {
  const { spec, status, selected, selectable, menu, problem, highlighted } = data
  const label = describe(spec, status, undefined, problem)
  return (
    <div
      className="flow-diagram__bracket-head"
      data-highlighted={highlighted || undefined}
      role="group"
      aria-label={label}
    >
      <GroupHead
        spec={spec}
        label={label}
        selected={selected}
        selectable={selectable}
        menu={menu}
      />
      {problem ? <ProblemMark problem={problem} /> : null}
      {status && marksStatus(status) ? <Badge status={status} /> : null}
    </div>
  )
}

function SlotNode({ data }: NodeProps<FlowSlot>) {
  const { spec, vertical, onInsert, menu } = data
  const button = (
    <IconButton
      variant="invisible"
      size="icon-xs"
      label={spec.title}
      onClick={menu ? undefined : () => onInsert?.(spec.id)}
    >
      <PlusIcon size={14} aria-hidden />
    </IconButton>
  )
  return (
    <>
      <Handles vertical={vertical} />
      <span className="flow-diagram__slot nopan" data-flow-control>
        {menu ? (
          <OverflowMenu label={spec.title} items={[...menu]} align="start" trigger={button} />
        ) : (
          button
        )}
      </span>
    </>
  )
}

function LanesNode({ data }: NodeProps<FlowBackdrop>) {
  const { lanes, brackets, rails, specs, statuses, tracked, heads, selectedId } = data
  return (
    <div className="flow-diagram__lanes">
      {lanes.map((lane, index) => (
        <div
          key={lane.id}
          className="flow-diagram__lane"
          data-first={index === 0 || undefined}
          style={{ top: lane.y, height: lane.height }}
        >
          <span className="flow-diagram__lane-label" title={lane.label}>
            {lane.label}
          </span>
        </div>
      ))}
      {rails.map((rail) => (
        <div
          key={`${rail.group}:${rail.x}`}
          className="flow-diagram__rail"
          style={{ left: rail.x, top: rail.y1, height: rail.y2 - rail.y1 }}
        />
      ))}
      {brackets.map((bracket) => {
        const spec = specs.get(bracket.group)
        const status = statuses?.[bracket.group]
        const headed = heads.has(bracket.group)
        const own = bracket.head && !headed
        return (
          <div
            key={`${bracket.group}:${bracket.y}`}
            className="flow-diagram__bracket"
            data-unreached={(tracked && !status) || undefined}
            data-selected={(headed && selectedId === bracket.group) || undefined}
            role={own && spec ? 'group' : undefined}
            aria-label={own && spec ? describe(spec, status) : undefined}
            aria-hidden={own ? undefined : true}
            style={{
              left: bracket.x,
              top: bracket.y,
              width: bracket.width,
              height: bracket.height,
            }}
          >
            {own && spec ? (
              <GroupHead
                spec={spec}
                label=""
                selected={false}
                selectable={false}
                menu={undefined}
              />
            ) : null}
            {own && status && marksStatus(status) ? <Badge status={status} /> : null}
          </div>
        )
      })}
    </div>
  )
}

function AnchorNode() {
  return (
    <>
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <span className="flow-diagram__anchor" />
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </>
  )
}

interface LinkData extends Record<string, unknown> {
  points: PlacedEdge['points']
  labelAt: PlacedEdge['labelAt']
  title: string | undefined
  reference?: boolean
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
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        style={data?.reference ? { strokeDasharray: '5 4' } : undefined}
      />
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

const NODE_TYPES = {
  card: CardNode,
  group: GroupNode,
  lanes: LanesNode,
  anchor: AnchorNode,
  slot: SlotNode,
  head: HeadNode,
}
const EDGE_TYPES = { link: LinkEdge }
const MIN_ZOOM = 0.3

export interface FlowDiagramProps {
  label: string
  nodes: readonly FlowNodeSpec[]
  edges: readonly FlowEdgeSpec[]
  lanes?: readonly FlowLane[]
  statuses?: Readonly<Record<string, FlowStatus>>
  selectedId?: string | null
  focusSelected?: boolean | 'auto'
  panOnDrag?: boolean
  onOpen?: (id: string) => void
  onInsert?: (slotId: string) => void
  insertMenu?: (slotId: string) => readonly OverflowMenuItem[]
  cardMenu?: (id: string) => readonly OverflowMenuItem[]
  problems?: Readonly<Record<string, FlowProblem>>
  highlighted?: ReadonlySet<string>
  coveredRight?: number
  onBackgroundClick?: () => void
  minHeight?: number
}

interface Overlay {
  statuses: FlowDiagramProps['statuses']
  selectedId: string | null | undefined
  onOpen: FlowDiagramProps['onOpen']
  lanes: FlowDiagramProps['lanes']
  titles: ReadonlyMap<string, string | undefined>
  references?: ReadonlySet<string>
  onInsert?: FlowDiagramProps['onInsert']
  insertMenu?: FlowDiagramProps['insertMenu']
  cardMenu?: FlowDiagramProps['cardMenu']
  problems?: FlowDiagramProps['problems']
  highlighted?: FlowDiagramProps['highlighted']
  reading?: ReadonlyMap<string, number>
}

function filled(
  items: readonly OverflowMenuItem[] | undefined,
): readonly OverflowMenuItem[] | undefined {
  return items && items.length > 0 ? items : undefined
}

function toFlow(
  layout: FlowLayout,
  specs: ReadonlyMap<string, FlowNodeSpec>,
  props: Overlay,
): { nodes: Node[]; edges: Edge[] } {
  const { reading } = props
  const rankOf = (id: string) => reading?.get(id) ?? Number.MAX_SAFE_INTEGER
  const shown = layout.nodes.filter((placed) => placed.anchor || specs.has(placed.id))
  const ordered = reading
    ? shown.sort((a, b) => rankOf(a.id) - rankOf(b.id))
    : shown.sort((a, b) => Number(a.parent !== undefined) - Number(b.parent !== undefined))
  const tracked = props.statuses !== undefined
  const names = new Map((props.lanes ?? []).map((lane) => [lane.id, lane.label]))
  const banded = layout.lanes !== undefined
  const cards: Node[] = ordered.map((placed) => {
    if (placed.anchor) {
      return {
        id: placed.id,
        type: 'anchor',
        position: { x: placed.x, y: placed.y },
        width: placed.width,
        height: placed.height,
        draggable: false,
        selectable: false,
        focusable: false,
        connectable: false,
        deletable: false,
        data: {},
      } satisfies FlowAnchor
    }
    const spec = specs.get(placed.id) as FlowNodeSpec
    if (spec.shape === 'slot') {
      return {
        id: placed.id,
        type: 'slot',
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
          vertical: layout.vertical,
          onInsert: props.onInsert,
          menu: filled(props.insertMenu?.(placed.id)),
        } satisfies SlotData,
      } satisfies FlowSlot
    }
    const status = props.statuses?.[placed.id]
    const inLane = spec.lane ? names.get(spec.lane) : undefined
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
        laneLabel: banded ? undefined : inLane,
        inLane,
        onOpen: props.onOpen,
        menu: filled(props.cardMenu?.(placed.id)),
        problem: props.problems?.[placed.id],
        highlighted: props.highlighted?.has(placed.id) === true,
      } satisfies CardData,
    }
  })
  const heads: FlowHead[] = banded
    ? (layout.brackets ?? []).flatMap((bracket) => {
        const spec = specs.get(bracket.group)
        if (!bracket.head || !spec) return []
        const selectable = Boolean(spec.openable && props.onOpen)
        const menu = filled(props.cardMenu?.(spec.id))
        const problem = props.problems?.[spec.id]
        if (!selectable && !menu && !problem) return []
        return [
          {
            id: `~head:${spec.id}`,
            type: 'head',
            position: { x: bracket.x, y: bracket.y },
            width: bracket.width,
            height: BRACKET_HEADER,
            draggable: false,
            selectable: false,
            focusable: false,
            connectable: false,
            deletable: false,
            data: {
              spec,
              status: props.statuses?.[spec.id],
              selected: props.selectedId === spec.id,
              selectable,
              menu,
              problem,
              highlighted: props.highlighted?.has(spec.id) === true,
            },
          } satisfies FlowHead,
        ]
      })
    : []
  const keyOf = (node: Node) => (node.type === 'head' ? (node as FlowHead).data.spec.id : node.id)
  const front: Node[] =
    heads.length > 0
      ? [...cards, ...heads].sort((a, b) => rankOf(keyOf(a)) - rankOf(keyOf(b)))
      : cards
  const nodes: Node[] = banded
    ? [
        {
          id: '~lanes',
          type: 'lanes',
          position: { x: 0, y: 0 },
          width: layout.width,
          height: layout.height,
          zIndex: -1,
          draggable: false,
          selectable: false,
          focusable: false,
          connectable: false,
          deletable: false,
          data: {
            lanes: layout.lanes ?? [],
            brackets: layout.brackets ?? [],
            rails: layout.rails ?? [],
            specs,
            statuses: props.statuses,
            tracked,
            heads: new Set(heads.map((head) => head.data.spec.id)),
            selectedId: props.selectedId,
          } satisfies BackdropData,
        } satisfies FlowBackdrop,
        ...front,
      ]
    : front
  const edges: Edge[] = layout.edges.map((edge) => ({
    id: edge.id,
    type: 'link',
    source: edge.from,
    target: edge.to,
    label: edge.label,
    focusable: false,
    selectable: false,
    deletable: false,
    data: {
      reference: props.references?.has(edge.id),
      points: edge.points,
      labelAt: edge.labelAt,
      title: props.titles.has(edge.id) ? props.titles.get(edge.id) : edge.title,
    } satisfies LinkData,
    markerEnd:
      specs.get(edge.to)?.shape === 'slot'
        ? undefined
        : { type: MarkerType.ArrowClosed, width: 14, height: 14 },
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
  edges,
  lanes,
  statuses,
  selectedId,
  focusSelected,
  panOnDrag,
  onOpen,
  onInsert,
  insertMenu,
  cardMenu,
  problems,
  highlighted,
  coveredRight = 0,
  onBackgroundClick,
  narrow,
  layout,
  height,
  width,
}: Pick<
  FlowDiagramProps,
  | 'label'
  | 'nodes'
  | 'edges'
  | 'lanes'
  | 'statuses'
  | 'selectedId'
  | 'focusSelected'
  | 'panOnDrag'
  | 'onOpen'
  | 'onInsert'
  | 'insertMenu'
  | 'cardMenu'
  | 'problems'
  | 'highlighted'
  | 'coveredRight'
  | 'onBackgroundClick'
> & {
  height: number
  width: number
  narrow: boolean
  layout: FlowLayout
}) {
  const specs = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes])
  const titles = useMemo(() => edgeTitles(edges), [edges])
  const references = useMemo(
    () => new Set(edges.flatMap((edge, index) => (edge.reference ? [`e${index}`] : []))),
    [edges],
  )
  const reading = useMemo(
    () =>
      cardMenu !== undefined ||
      problems !== undefined ||
      nodes.some((node) => node.shape === 'slot' || (node.shape === 'group' && node.openable))
        ? readingOrder(nodes)
        : undefined,
    [nodes, cardMenu, problems],
  )
  const flow = useMemo(
    () =>
      toFlow(layout, specs, {
        statuses,
        selectedId,
        onOpen,
        lanes,
        titles,
        references,
        onInsert,
        insertMenu,
        cardMenu,
        problems,
        highlighted,
        reading,
      }),
    [
      layout,
      specs,
      statuses,
      selectedId,
      onOpen,
      lanes,
      titles,
      references,
      onInsert,
      insertMenu,
      cardMenu,
      problems,
      highlighted,
      reading,
    ],
  )
  const { fitView, setViewport, getViewport } = useReactFlow()
  const revealRef = useRef(() => {})
  revealRef.current = () => {
    if (coveredRight <= 0 || !selectedId || focusCurrent) return
    const box = absoluteBox(layout, selectedId)
    if (!box) return
    const view = getViewport()
    const left = box.x * view.zoom + view.x
    const right = left + box.width * view.zoom
    const edge = width - coveredRight - REVEAL_GAP
    let shift = right > edge ? edge - right : 0
    if (left + shift < REVEAL_GAP) shift = REVEAL_GAP - left
    if (shift === 0) return
    const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
    void setViewport({ ...view, x: view.x + shift }, { duration: calm ? 0 : 200 })
  }
  const overflowing = narrow && overflowsNarrow(width, layout.width)
  const focusCurrent =
    focusSelected === true ||
    (focusSelected === 'auto' &&
      (narrow ||
        getViewportForBounds(
          { x: 0, y: 0, width: layout.width, height: layout.height },
          width,
          height,
          0,
          1,
          0.1,
        ).zoom < (layout.lanes ? 0.6 : MIN_ZOOM)))
  const focusId = focusCurrent ? (selectedId ?? nodes[0]?.id) : nodes[0]?.id
  useEffect(() => {
    const focus = focusCurrent ? layout.nodes.find((node) => node.id === focusId) : undefined
    if (focus) {
      const zoom = Math.min(1, Math.max(0.65, (width - 32) / Math.max(1, focus.width + 32)))
      void setViewport(
        {
          x: width / 2 - (focus.x + focus.width / 2) * zoom,
          y: Math.min(80, height / 4) - focus.y * zoom,
          zoom,
        },
        { duration: 0 },
      )
    } else if (narrow) void setViewport(narrowViewport(layout, width, focusId), { duration: 0 })
    else
      void fitView({
        padding: 0.1,
        maxZoom: 1,
        minZoom: layout.lanes ? 0.6 : undefined,
        duration: 0,
      }).then(() => revealRef.current())
  }, [fitView, setViewport, layout, height, narrow, width, focusId, focusCurrent])
  const measured = useNodesInitialized()
  useEffect(() => {
    if (measured) revealRef.current()
  }, [coveredRight, selectedId, measured, layout, width])
  return (
    <ReactFlow
      nodes={flow.nodes}
      edges={flow.edges}
      nodeTypes={NODE_TYPES}
      edgeTypes={EDGE_TYPES}
      fitView={!narrow && !focusCurrent}
      fitViewOptions={{ padding: 0.1, maxZoom: 1 }}
      minZoom={MIN_ZOOM}
      maxZoom={1.6}
      nodesDraggable={false}
      nodesConnectable={false}
      nodesFocusable={false}
      edgesFocusable={false}
      elementsSelectable={false}
      disableKeyboardA11y
      ariaLabelConfig={QUIET_DESCRIPTIONS}
      deleteKeyCode={null}
      selectionKeyCode={null}
      multiSelectionKeyCode={null}
      panOnDrag={panOnDrag ?? (focusCurrent || !narrow || overflowing)}
      panOnScroll={false}
      zoomOnScroll={false}
      zoomOnDoubleClick={false}
      preventScrolling={false}
      proOptions={{ hideAttribution: true }}
      onNodeClick={(event, node) => {
        const target = event.target
        if (!(target instanceof Element) || !event.currentTarget.contains(target)) return
        if (target.closest('[data-flow-control]')) return
        const id = node.type === 'head' ? (node as FlowHead).data.spec.id : node.id
        if (specs.get(id)?.openable) onOpen?.(id)
      }}
      onPaneClick={onBackgroundClick}
      aria-label={label}
    >
      <Controls
        showInteractive={false}
        position="bottom-right"
        style={coveredRight > 0 ? { right: coveredRight } : undefined}
      />
    </ReactFlow>
  )
}

const REVEAL_GAP = 24

const FRAME_VARS = {
  '--flow-lane-label-w': `${LANE_LABEL_W}px`,
  '--flow-lane-pad': `${LANE_PAD}px`,
  '--flow-anchor-size': `${ANCHOR_SIZE}px`,
} as CSSProperties

function Frame({ children, height }: { children: ReactNode; height: number }) {
  return (
    <div className="flow-diagram__canvas" style={{ ...FRAME_VARS, height }}>
      {children}
    </div>
  )
}

interface RowMemo {
  key: string
  width: number
}

function rowFor(memo: RowMemo | null, key: string): number | null {
  return memo && memo.key === key ? memo.width : null
}

function absoluteBox(layout: FlowLayout, id: string): { x: number; width: number } | null {
  const byId = new Map(layout.nodes.map((node) => [node.id, node]))
  const node = byId.get(id)
  if (!node) return null
  let x = node.x
  for (let parent = node.parent; parent !== undefined; parent = byId.get(parent)?.parent)
    x += byId.get(parent)?.x ?? 0
  return { x, width: node.width }
}

function frameHeight(layout: FlowLayout, width: number, narrow: boolean): number {
  const fit = Math.min(1, Math.max(width - 24, 1) / Math.max(layout.width, 1))
  const scale = layout.lanes ? Math.max(fit, 0.6) : fit
  return Math.round(
    narrow
      ? Math.min(Math.max(240, layout.height * narrowZoom(width, layout.width) + 56), 1600)
      : Math.min(
          Math.max(260, layout.height * scale + 64),
          layout.vertical ? 1600 : layout.lanes ? 960 : 640,
        ),
  )
}

function wantsBands(
  nodes: readonly FlowNodeSpec[],
  lanes: readonly FlowLane[] | undefined,
): boolean {
  return occupiedLanes(nodes, lanes).size >= 2
}

function Diagram({
  label,
  nodes,
  edges,
  lanes,
  statuses,
  selectedId,
  focusSelected,
  panOnDrag,
  onOpen,
  onInsert,
  insertMenu,
  cardMenu,
  problems,
  highlighted,
  coveredRight,
  onBackgroundClick,
  minHeight = 0,
}: FlowDiagramProps) {
  const hostRef = useRef<HTMLDivElement>(null)
  const width = useWidth(hostRef)
  const widthRef = useRef(width)
  widthRef.current = width
  const narrow = width > 0 && width < NARROW_PX
  const [vertical, setVertical] = useState(false)
  const [drawn, setDrawn] = useState<{
    key: string
    layout: FlowLayout
    nodes: FlowDiagramProps['nodes']
    edges: FlowDiagramProps['edges']
    lanes: FlowDiagramProps['lanes']
  } | null>(null)
  const [failed, setFailed] = useState(false)
  const row = useRef<RowMemo | null>(null)
  const tooBig = nodes.filter((node) => node.shape !== 'slot').length > MAX_FLOW_NODES
  const measured = width > 0
  const key = layoutKey(nodes, edges, lanes)
  const banded = wantsBands(nodes, lanes)
  const latest = useRef({ nodes, edges, lanes })
  latest.current = { nodes, edges, lanes }

  useEffect(() => {
    if (!measured || tooBig) return
    const wanted = nextVertical(vertical, width, rowFor(row.current, key), banded)
    if (wanted !== vertical) setVertical(wanted)
  }, [measured, tooBig, width, vertical, key, banded])

  useEffect(() => {
    if (!measured || tooBig) return
    let stale = false
    setFailed(false)
    const current = latest.current
    layoutFlow(current.nodes, current.edges, vertical, narrow, current.lanes)
      .then((next) => {
        if (stale) return
        if (!vertical) row.current = { key, width: next.width }
        setDrawn({
          key,
          layout: next,
          nodes: current.nodes,
          edges: current.edges,
          lanes: current.lanes,
        })
        const wanted = nextVertical(vertical, widthRef.current, rowFor(row.current, key), banded)
        if (wanted !== vertical) setVertical(wanted)
      })
      .catch(() => {
        if (!stale) setFailed(true)
      })
    return () => {
      stale = true
    }
  }, [measured, tooBig, key, vertical, narrow, banded])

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
  } else if (!drawn) {
    content = <StateView state="loading" message="Drawing the workflow…" />
  } else {
    const { layout } = drawn
    const current = drawn.key === key ? { nodes, edges, lanes } : drawn
    const height = Math.max(minHeight, frameHeight(layout, width, narrow))
    content = (
      <Frame height={height}>
        <Canvas
          key={`${layout.vertical}:${layout.width}:${layout.height}:${height}`}
          label={label}
          nodes={current.nodes}
          edges={current.edges}
          lanes={current.lanes}
          statuses={statuses}
          selectedId={selectedId}
          focusSelected={focusSelected}
          panOnDrag={panOnDrag}
          onOpen={onOpen}
          onInsert={onInsert}
          insertMenu={insertMenu}
          cardMenu={cardMenu}
          problems={problems}
          highlighted={highlighted}
          coveredRight={coveredRight}
          onBackgroundClick={onBackgroundClick}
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
