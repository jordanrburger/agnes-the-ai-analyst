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
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { IconButton } from './IconButton'
import { identityByName } from './identityColors'
import { LogoOrMonogram } from './LogoOrMonogram'
import { formatNumber } from './numberFormat'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { StateView } from './StateView'
import { StatusMark } from './StatusMark'
import {
  FIT_PADDING,
  MAX_FLOW_NODES,
  MAX_FRAME,
  NARROW_PX,
  absolutize,
  cardTypeVars,
  edgeTitles,
  insertPoint,
  layoutFlow,
  layoutKey,
  marksStatus,
  narrowViewport,
  narrowZoom,
  overflowsNarrow,
  nextVertical,
  readingOrder,
  roundedPath,
  usedLanes,
  wrapWidth,
  type FlowEdgeSpec,
  type FlowGlyph,
  type FlowInsert,
  type FlowLane,
  type FlowLayout,
  type FlowNodeSpec,
  type FlowProblem,
  type FlowStatus,
  type PlacedEdge,
  type Point,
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
  inLane: string | undefined
  paint: CSSProperties | undefined
  onOpen: ((id: string) => void) | undefined
  menu: readonly OverflowMenuItem[] | undefined
  problem: FlowProblem | undefined
  highlighted: boolean
}

interface SlotData extends Record<string, unknown> {
  spec: FlowNodeSpec
  vertical: boolean
  onInsert: ((id: string) => void) | undefined
  menu: readonly OverflowMenuItem[] | undefined
}

interface InsertData extends Record<string, unknown> {
  edge: string
  insert: FlowInsert
  onInsert: ((id: string) => void) | undefined
  menu: readonly OverflowMenuItem[] | undefined
}

type FlowCard = Node<CardData, 'card'>
type FlowGroup = Node<CardData, 'group'>
type FlowSlot = Node<SlotData, 'slot'>
type FlowInsertNode = Node<InsertData, 'insert'>

interface EdgeHover {
  shown: string | null
  enter: (edge: string) => void
  leave: (edge: string) => void
}

const HOVER_GRACE = 160
const INSERT_SIZE = 24

const NO_HOVER: EdgeHover = { shown: null, enter: () => {}, leave: () => {} }
const HoverContext = createContext<EdgeHover>(NO_HOVER)

function useEdgeHover(): EdgeHover {
  const [shown, setShown] = useState<string | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  return useMemo(
    () => ({
      shown,
      enter: (edge: string) => {
        clearTimeout(timer.current)
        setShown(edge)
      },
      leave: (edge: string) => {
        clearTimeout(timer.current)
        timer.current = setTimeout(
          () => setShown((now) => (now === edge ? null : now)),
          HOVER_GRACE,
        )
      },
    }),
    [shown],
  )
}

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

function CardBody({ spec }: { spec: FlowNodeSpec }) {
  if (spec.shape === 'pill' || spec.shape === 'end') {
    return (
      <>
        <Mark spec={spec} />
        <span className="flow-diagram__pill-title">{spec.title}</span>
      </>
    )
  }
  const kind = spec.kindLabel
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
    inLane,
    paint,
    onOpen,
    menu,
    problem,
    highlighted,
  } = data
  const classes = ['flow-diagram__node', `flow-diagram__node--${spec.shape}`]
  const label = describe(spec, status, inLane, problem)
  const common = {
    className: classes.join(' '),
    style: paint,
    'data-tone': spec.tone,
    'data-lane': paint ? spec.lane : undefined,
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
          <CardBody spec={spec} />
        </a>
      ) : spec.openable && onOpen ? (
        <button type="button" {...common} aria-label={label} aria-pressed={selected}>
          <CardBody spec={spec} />
        </button>
      ) : (
        <div {...common} role="group" aria-label={label}>
          <CardBody spec={spec} />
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

function InsertButton({
  id,
  label,
  onInsert,
  menu,
}: {
  id: string
  label: string
  onInsert: ((id: string) => void) | undefined
  menu: readonly OverflowMenuItem[] | undefined
}) {
  const button = (
    <IconButton
      variant="invisible"
      size="icon-xs"
      label={label}
      onClick={menu ? undefined : () => onInsert?.(id)}
    >
      <PlusIcon size={14} aria-hidden />
    </IconButton>
  )
  return menu ? (
    <OverflowMenu label={label} items={[...menu]} align="start" trigger={button} />
  ) : (
    button
  )
}

function SlotNode({ data }: NodeProps<FlowSlot>) {
  const { spec, vertical, onInsert, menu } = data
  return (
    <>
      <Handles vertical={vertical} />
      <span className="flow-diagram__slot nopan" data-flow-control>
        <InsertButton id={spec.id} label={spec.title} onInsert={onInsert} menu={menu} />
      </span>
    </>
  )
}

function InsertNode({ data }: NodeProps<FlowInsertNode>) {
  const { edge, insert, onInsert, menu } = data
  const hover = useContext(HoverContext)
  return (
    <span
      className="flow-diagram__insert nopan"
      data-flow-control
      data-shown={hover.shown === edge || undefined}
      onPointerEnter={() => hover.enter(edge)}
      onPointerLeave={() => hover.leave(edge)}
    >
      <InsertButton id={insert.id} label={insert.label} onInsert={onInsert} menu={menu} />
    </span>
  )
}

interface LinkData extends Record<string, unknown> {
  points: PlacedEdge['points']
  labelAt: PlacedEdge['labelAt']
  title: string | undefined
  reference?: boolean
  insert?: boolean
}

function LinkEdge(props: EdgeProps<Edge<LinkData, 'link'>>) {
  const { id, data, markerEnd, label } = props
  const hover = useContext(HoverContext)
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
  const shown = data?.insert === true && hover.shown === id
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        style={{
          ...(data?.reference ? { strokeDasharray: '5 4' } : {}),
          ...(shown ? { stroke: 'var(--ds-text-secondary)' } : {}),
        }}
      />
      {data?.insert ? (
        <path
          d={path}
          className="flow-diagram__edge-hit"
          onPointerEnter={() => hover.enter(id)}
          onPointerLeave={() => hover.leave(id)}
        />
      ) : null}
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
  slot: SlotNode,
  insert: InsertNode,
}
const EDGE_TYPES = { link: LinkEdge }
const MIN_ZOOM = 0.3

export interface FlowDiagramProps {
  label: string
  nodes: readonly FlowNodeSpec[]
  edges: readonly FlowEdgeSpec[]
  lanes?: readonly FlowLane[]
  wrap?: boolean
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

function lanePaint(lanes: readonly FlowLane[] | undefined): Map<string, CSSProperties> {
  const out = new Map<string, CSSProperties>()
  for (const lane of lanes ?? []) {
    const color = lane.color ? identityByName(lane.color) : undefined
    if (color)
      out.set(lane.id, {
        '--lane-main': color.main,
        '--lane-ink': color.ink,
        '--lane-ink-dark': color.inkDark,
      } as CSSProperties)
  }
  return out
}

function handleAt(
  box: { x: number; y: number; width: number; height: number },
  out: boolean,
  vertical: boolean,
): Point {
  if (vertical) return { x: box.x + box.width / 2, y: out ? box.y + box.height : box.y }
  return { x: out ? box.x + box.width : box.x, y: box.y + box.height / 2 }
}

function insertCentre(
  edge: PlacedEdge,
  boxes: ReadonlyMap<string, { x: number; y: number; width: number; height: number }>,
  vertical: boolean,
): Point | null {
  if (edge.points.length >= 2)
    return insertPoint(
      edge.points,
      edge.label && edge.labelAt ? { at: edge.labelAt, text: edge.label } : null,
    )
  const from = boxes.get(edge.from)
  const to = boxes.get(edge.to)
  if (!from || !to) return null
  const source = handleAt(from, true, vertical)
  const target = handleAt(to, false, vertical)
  const [, x, y] = getSmoothStepPath({
    sourceX: source.x,
    sourceY: source.y,
    targetX: target.x,
    targetY: target.y,
    sourcePosition: vertical ? Position.Bottom : Position.Right,
    targetPosition: vertical ? Position.Top : Position.Left,
    borderRadius: 12,
    offset: 18,
  })
  return { x, y }
}

function toFlow(
  layout: FlowLayout,
  specs: ReadonlyMap<string, FlowNodeSpec>,
  edgeSpecs: readonly FlowEdgeSpec[],
  props: Overlay,
): { nodes: Node[]; edges: Edge[] } {
  const { reading } = props
  const rankOf = (id: string) => reading?.get(id) ?? Number.MAX_SAFE_INTEGER
  const shown = layout.nodes.filter((placed) => specs.has(placed.id))
  const ordered = reading
    ? shown.sort((a, b) => rankOf(a.id) - rankOf(b.id))
    : shown.sort((a, b) => Number(a.parent !== undefined) - Number(b.parent !== undefined))
  const tracked = props.statuses !== undefined
  const names = new Map((props.lanes ?? []).map((lane) => [lane.id, lane.label]))
  const paints = lanePaint(props.lanes)
  const cards: Node[] = ordered.map((placed) => {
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
        inLane,
        paint: spec.lane && !placed.group ? paints.get(spec.lane) : undefined,
        onOpen: props.onOpen,
        menu: filled(props.cardMenu?.(placed.id)),
        problem: props.problems?.[placed.id],
        highlighted: props.highlighted?.has(placed.id) === true,
      } satisfies CardData,
    }
  })
  const editing = props.onInsert !== undefined || props.insertMenu !== undefined
  const boxes = new Map(absolutize(layout.nodes).map((node) => [node.id, node]))
  const inserts = new Set<string>()
  const points: Node[] = editing
    ? layout.edges.flatMap((edge, index) => {
        const insert = edgeSpecs[index]?.insert
        const at = insert ? insertCentre(edge, boxes, layout.vertical) : null
        if (!insert || !at) return []
        inserts.add(edge.id)
        return [
          {
            id: `~insert:${edge.id}`,
            type: 'insert',
            position: { x: at.x - INSERT_SIZE / 2, y: at.y - INSERT_SIZE / 2 },
            width: INSERT_SIZE,
            height: INSERT_SIZE,
            zIndex: 1000,
            draggable: false,
            selectable: false,
            focusable: false,
            connectable: false,
            deletable: false,
            data: {
              edge: edge.id,
              insert,
              onInsert: props.onInsert,
              menu: filled(props.insertMenu?.(insert.id)),
            } satisfies InsertData,
          } satisfies FlowInsertNode,
        ]
      })
    : []
  const sourceOf = new Map(layout.edges.map((edge) => [`~insert:${edge.id}`, edge.from]))
  const keyOf = (node: Node) => {
    const from = sourceOf.get(node.id)
    return from === undefined ? rankOf(node.id) : rankOf(from) + 0.5
  }
  const nodes: Node[] =
    points.length > 0 ? [...cards, ...points].sort((a, b) => keyOf(a) - keyOf(b)) : cards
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
      insert: inserts.has(edge.id),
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
      edges.some((edge) => edge.insert) ||
      nodes.some((node) => node.shape === 'slot' || (node.shape === 'group' && node.openable))
        ? readingOrder(nodes)
        : undefined,
    [nodes, edges, cardMenu, problems],
  )
  const hover = useEdgeHover()
  const flow = useMemo(
    () =>
      toFlow(layout, specs, edges, {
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
      edges,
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
          FIT_PADDING,
        ).zoom < MIN_ZOOM))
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
      void fitView({ padding: FIT_PADDING, maxZoom: 1, duration: 0 }).then(() =>
        revealRef.current(),
      )
  }, [fitView, setViewport, layout, height, narrow, width, focusId, focusCurrent])
  const measured = useNodesInitialized()
  useEffect(() => {
    if (measured) revealRef.current()
  }, [coveredRight, selectedId, measured, layout, width])
  return (
    <HoverContext.Provider value={hover}>
      <ReactFlow
        nodes={flow.nodes}
        edges={flow.edges}
        nodeTypes={NODE_TYPES}
        edgeTypes={EDGE_TYPES}
        fitView={!narrow && !focusCurrent}
        fitViewOptions={{ padding: FIT_PADDING, maxZoom: 1 }}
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
          if (specs.get(node.id)?.openable) onOpen?.(node.id)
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
    </HoverContext.Provider>
  )
}

const REVEAL_GAP = 24

const CARD_VARS = cardTypeVars() as CSSProperties

function Frame({ children, height }: { children: ReactNode; height: number }) {
  return (
    <div className="flow-diagram__canvas" style={{ ...CARD_VARS, height }}>
      {children}
    </div>
  )
}

function Legend({ lanes }: { lanes: readonly FlowLane[] }) {
  const paints = lanePaint(lanes)
  const shown = lanes.filter((lane) => paints.has(lane.id))
  if (shown.length === 0) return null
  return (
    <div className="flow-diagram__legend" aria-hidden>
      {shown.map((lane) => (
        <span key={lane.id} className="flow-diagram__legend-item" style={paints.get(lane.id)}>
          <span className="flow-diagram__swatch" />
          {lane.label}
        </span>
      ))}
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
  return Math.round(
    narrow
      ? Math.min(Math.max(240, layout.height * narrowZoom(width, layout.width) + 56), MAX_FRAME)
      : Math.min(
          Math.max(260, layout.height * fit + 64),
          layout.vertical || layout.wrapped ? MAX_FRAME : 640,
        ),
  )
}

function Diagram({
  label,
  nodes,
  edges,
  lanes,
  wrap = false,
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
  const target = wrap && !narrow && measured ? wrapWidth(width) : undefined
  const key = `${layoutKey(nodes, edges)}#${target ?? ''}`
  const latest = useRef({ nodes, edges, lanes })
  latest.current = { nodes, edges, lanes }

  useEffect(() => {
    if (!measured || tooBig) return
    const wanted = nextVertical(vertical, width, rowFor(row.current, key), wrap)
    if (wanted !== vertical) setVertical(wanted)
  }, [measured, tooBig, width, vertical, key, wrap])

  useEffect(() => {
    if (!measured || tooBig) return
    let stale = false
    setFailed(false)
    const current = latest.current
    layoutFlow(current.nodes, current.edges, vertical, narrow, vertical ? undefined : target)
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
        const wanted = nextVertical(vertical, widthRef.current, rowFor(row.current, key), wrap)
        if (wanted !== vertical) setVertical(wanted)
      })
      .catch(() => {
        if (!stale) setFailed(true)
      })
    return () => {
      stale = true
    }
  }, [measured, tooBig, key, vertical, narrow, wrap, target])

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
      {drawn && !tooBig && !failed ? <Legend lanes={usedLanes(drawn.nodes, lanes)} /> : null}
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
