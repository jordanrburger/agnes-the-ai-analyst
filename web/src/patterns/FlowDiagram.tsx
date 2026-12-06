import { createPortal } from 'react-dom'
import {
  BaseEdge,
  EdgeLabelRenderer,
  Handle,
  MarkerType,
  MiniMap,
  NodeToolbar,
  Position,
  ReactFlow,
  ReactFlowProvider,
  getSmoothStepPath,
  getViewportForBounds,
  useReactFlow,
  useStore,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {
  BanIcon,
  CheckIcon,
  CircleAlertIcon,
  LoaderCircleIcon,
  OctagonAlertIcon,
  TriangleAlertIcon,
  XIcon,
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
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentType,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { AgentAvatar } from './AgentAvatar'
import { IconButton } from './IconButton'
import { identityByName } from './identityColors'
import { LogoOrMonogram } from './LogoOrMonogram'
import { formatNumber } from './numberFormat'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { StateView } from './StateView'
import { StatusMark } from './StatusMark'
import { DONE_WORD, STATUS_WORDS } from './statusWords'
import {
  FIT_PADDING,
  MAX_FLOW_NODES,
  NARROW_PX,
  absolutize,
  cardSide,
  cardTypeVars,
  dropZones,
  frameHeight,
  edgeTitles,
  handleAt,
  insertPoint,
  isDot,
  laneZoom,
  FIT_FLOOR,
  MAP_HEIGHT,
  MAP_WIDTH,
  readableFit,
  laneFit,
  scrollToShow,
  MAX_FRAME,
  layoutFlow,
  layoutKey,
  marksStatus,
  narrowViewport,
  nearestDrop,
  nodeSize,
  overflowsNarrow,
  nextVertical,
  readingOrder,
  roundedPath,
  supportsLaneRows,
  usedLanes,
  wrapWidth,
  type DropZone,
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
  movable: boolean
  compact: boolean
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

interface LaneData extends Record<string, unknown> {
  lane: FlowLane | undefined
  paint: CSSProperties | undefined
  labelWidth: number
  compact: boolean
  narrow: boolean
}

type FlowLaneNode = Node<LaneData, 'lane'>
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

interface DropView {
  source: string
  targets: ReadonlySet<string>
  active: string | null
}

const DropContext = createContext<DropView | null>(null)

type DropMark = 'active' | 'target' | 'off' | undefined

function useDropMark(id: string | undefined): DropMark {
  const drop = useContext(DropContext)
  if (!drop) return undefined
  if (id === undefined || !drop.targets.has(id)) return 'off'
  return drop.active === id ? 'active' : 'target'
}

function useDragged(id: string): boolean {
  return useContext(DropContext)?.source === id
}

const FINE_POINTER = '(hover: hover) and (pointer: fine)'

function useFinePointer(): boolean {
  const [fine, setFine] = useState(() => window.matchMedia?.(FINE_POINTER).matches === true)
  useEffect(() => {
    const query = window.matchMedia?.(FINE_POINTER)
    if (!query) return
    const update = () => setFine(query.matches)
    update()
    query.addEventListener?.('change', update)
    return () => query.removeEventListener?.('change', update)
  }, [])
  return fine
}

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
    spec.note,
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

export type RunState =
  | 'done'
  | 'running'
  | 'waiting'
  | 'failed'
  | 'needs'
  | 'stopped'
  | 'rejected'
  | 'pending'
  | 'plain'

export function runStateOf(status: FlowStatus | undefined): RunState {
  if (!status || status.skipped) return 'pending'
  if (status.finished) return 'done'
  if (status.rejected) return 'rejected'
  switch (status.tone) {
    case 'failed':
      return 'failed'
    case 'needs-you':
    case 'stuck':
      return 'needs'
    case 'running':
      return 'running'
    case 'waiting':
      return 'waiting'
    default:
      return 'stopped'
  }
}

const STATE_GLYPH: Partial<
  Record<RunState, ComponentType<{ size?: number; 'aria-hidden'?: boolean; className?: string }>>
> = {
  done: CheckIcon,
  failed: XIcon,
  needs: TriangleAlertIcon,
  waiting: ClockIcon,
  stopped: OctagonAlertIcon,
  rejected: BanIcon,
}

function CompactBody({ spec, state }: { spec: FlowNodeSpec; state: RunState }) {
  if (state === 'running') {
    return (
      <>
        <span className="flow-diagram__chip-mark">
          <LoaderCircleIcon size={13} aria-hidden className="flow-diagram__spin" />
        </span>
        <span className="flow-diagram__chip-title">{spec.title}</span>
      </>
    )
  }
  const Glyph = STATE_GLYPH[state] ?? GLYPHS[spec.glyph]
  return (
    <>
      <span className="flow-diagram__chip-mark">
        <Glyph size={13} aria-hidden />
      </span>
      <span className="flow-diagram__chip-title">{spec.title}</span>
    </>
  )
}

function DotBody({ spec }: { spec: FlowNodeSpec }) {
  if (spec.shape === 'end') return null
  const Glyph = GLYPHS[spec.glyph]
  return <Glyph size={12} aria-hidden />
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
        {spec.note ? (
          <span
            className="flow-diagram__note"
            data-flow-note={spec.noteTarget ? true : undefined}
            title={spec.note}
          >
            {spec.note}
          </span>
        ) : null}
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
    movable,
    compact,
  } = data
  const dragged = useDragged(spec.id)
  const dot = compact && isDot(spec)
  const classes = [
    'flow-diagram__node',
    `flow-diagram__node--${spec.shape}`,
    compact ? (dot ? 'flow-diagram__dot' : 'flow-diagram__chip') : null,
  ].filter(Boolean)
  const state = compact ? (unreached || status ? runStateOf(status) : 'plain') : undefined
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
    'data-movable': movable || undefined,
    'data-dragged': dragged || undefined,
    'data-state': state,
    title: compact
      ? [spec.title, status?.label, inLane && `in ${inLane}`].filter(Boolean).join(' · ')
      : inLane
        ? `${spec.title}, in ${inLane}`
        : undefined,
  }
  const body = !compact ? (
    <CardBody spec={spec} />
  ) : dot ? (
    <DotBody spec={spec} />
  ) : (
    <CompactBody spec={spec} state={state ?? 'pending'} />
  )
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
          {body}
        </a>
      ) : spec.openable && onOpen ? (
        <button type="button" {...common} aria-label={label} aria-pressed={selected}>
          {body}
        </button>
      ) : (
        <div {...common} role="group" aria-label={label}>
          {body}
        </div>
      )}
      {menu ? <CardMenu spec={spec} items={menu} /> : null}
      {problem ? <ProblemMark problem={problem} /> : null}
      {!compact && status && marksStatus(status) ? <Badge status={status} /> : null}
    </>
  )
}

function GroupTitle({ spec }: { spec: FlowNodeSpec }) {
  const Glyph = GLYPHS[spec.glyph]
  const detail = useRef<HTMLSpanElement>(null)
  const [cut, setCut] = useState(false)
  useLayoutEffect(() => {
    const el = detail.current
    if (!el) return
    const measure = () => setCut(el.scrollWidth > el.clientWidth + 1)
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const watch = new ResizeObserver(measure)
    watch.observe(el)
    return () => watch.disconnect()
  }, [spec.detail, spec.title])
  return (
    <>
      <Glyph size={14} aria-hidden />
      <span className="flow-diagram__group-title" title={spec.title}>
        {spec.title}
      </span>
      {spec.detail ? (
        <span
          ref={detail}
          className="flow-diagram__group-detail"
          data-cut={cut || undefined}
          title={`${spec.title} · ${spec.detail}`}
        >
          {spec.detail}
        </span>
      ) : null}
    </>
  )
}

function GroupHead({
  spec,
  label,
  selected,
  selectable,
  movable,
  menu,
}: {
  spec: FlowNodeSpec
  label: string
  selected: boolean
  selectable: boolean
  movable: boolean
  menu: readonly OverflowMenuItem[] | undefined
}) {
  return (
    <div
      className={movable ? 'flow-diagram__group-head nopan' : 'flow-diagram__group-head'}
      data-movable={movable || undefined}
    >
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
  const dragged = useDragged(spec.id)
  const selectable = Boolean(spec.openable && onOpen)
  const label = describe(spec, status, undefined, problem)
  return (
    <div
      className="flow-diagram__group"
      data-tone={spec.tone}
      data-unreached={unreached || undefined}
      data-selected={(selectable && selected) || undefined}
      data-highlighted={highlighted || undefined}
      data-dragged={dragged || undefined}
      role="group"
      aria-label={label}
    >
      <Handles vertical={vertical} />
      <GroupHead
        spec={spec}
        label={label}
        selected={selected}
        selectable={selectable}
        movable={data.movable}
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
  const drop = useDropMark(spec.id)
  return (
    <>
      <Handles vertical={vertical} />
      <span
        className="flow-diagram__slot nopan"
        data-flow-control
        data-drop={drop}
        data-scope={spec.scope}
      >
        <InsertButton id={spec.id} label={spec.title} onInsert={onInsert} menu={menu} />
      </span>
    </>
  )
}

function InsertNode({ data }: NodeProps<FlowInsertNode>) {
  const { edge, insert, onInsert, menu } = data
  const hover = useContext(HoverContext)
  const drop = useDropMark(insert.id)
  return (
    <span
      className="flow-diagram__insert nopan"
      data-flow-control
      data-drop={drop}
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
  name?: string
  reference?: boolean
  insert?: boolean
  picked?: boolean
  drop?: string
  state?: RunState
}

const STATE_STROKE: Partial<Record<RunState, string>> = {
  running: 'var(--ds-accent-info-ink)',
  failed: 'var(--ds-accent-danger-ink)',
  needs: 'var(--ds-accent-warn-ink)',
  stopped: 'var(--ds-text-secondary)',
  pending: 'var(--ds-text-muted)',
}

const DROP_STROKE: Record<Exclude<DropMark, undefined>, CSSProperties> = {
  active: { stroke: 'var(--ds-state-selected-line)', strokeWidth: 3.2 },
  target: { stroke: 'var(--ds-state-selected-line)', strokeWidth: 2 },
  off: { opacity: 0.35 },
}

const PICKED_STROKE: CSSProperties = {
  stroke: 'var(--ds-state-selected-line)',
  strokeWidth: 2.5,
}

function LinkEdge(props: EdgeProps<Edge<LinkData, 'link'>>) {
  const { id, data, markerEnd, label } = props
  const hover = useContext(HoverContext)
  const drop = useDropMark(data?.drop)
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
          ...(data?.state && STATE_STROKE[data.state] ? { stroke: STATE_STROKE[data.state] } : {}),
          ...(data?.state === 'pending' ? { strokeDasharray: '4 4' } : {}),
          ...(data?.reference ? { strokeDasharray: '5 4' } : {}),
          ...(shown && !drop ? { stroke: 'var(--ds-text-secondary)' } : {}),
          ...(data?.picked && !drop
            ? data.state
              ? { strokeWidth: PICKED_STROKE.strokeWidth }
              : PICKED_STROKE
            : {}),
          ...(drop ? DROP_STROKE[drop] : {}),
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
            role="note"
            aria-label={data?.name ?? (typeof label === 'string' ? label : undefined)}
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

function LaneNode({ data }: NodeProps<FlowLaneNode>) {
  const { lane, paint, labelWidth, compact, narrow } = data
  const follow = useStore((state) =>
    Math.max(0, BAND_OVERHANG - state.transform[0] / state.transform[2]),
  )
  const pinned = narrow ? BAND_OVERHANG : follow
  return (
    <div
      className={compact ? 'flow-diagram__lane flow-diagram__chip-lane' : 'flow-diagram__lane'}
      style={paint}
      data-lane-id={lane?.id}
      aria-hidden
    >
      <div
        className="flow-diagram__lane-label"
        style={{ width: labelWidth, transform: pinned > 0 ? `translateX(${pinned}px)` : undefined }}
        data-pinned={pinned > BAND_OVERHANG ? 'true' : undefined}
        data-narrow={narrow || undefined}
        title={narrow ? lane?.label : undefined}
      >
        {lane?.avatar ? (
          <AgentAvatar seed={lane.avatar} size={24} />
        ) : compact ? (
          <LegendMark glyph={lane?.glyph} large />
        ) : (
          <LegendMark glyph={lane?.glyph} />
        )}
        {narrow ? null : (
          <span className="flow-diagram__lane-text">
            <span className="flow-diagram__lane-name" title={lane?.label}>
              {lane?.label}
            </span>
            {lane?.subtitle ? (
              <span className="flow-diagram__lane-subtitle" title={lane.subtitle}>
                {lane.subtitle}
              </span>
            ) : null}
          </span>
        )}
      </div>
    </div>
  )
}

const NODE_TYPES = {
  lane: LaneNode,
  card: CardNode,
  group: GroupNode,
  slot: SlotNode,
  insert: InsertNode,
}
const EDGE_TYPES = { link: LinkEdge }
const MIN_ZOOM = 0.3
const BAND_OVERHANG = 48

export interface FlowSelectedCard {
  label: string
  render: () => ReactNode
  onClose: () => void
}

export interface FlowDiagramProps {
  label: string
  nodes: readonly FlowNodeSpec[]
  edges: readonly FlowEdgeSpec[]
  lanes?: readonly FlowLane[]
  wrap?: boolean
  stack?: boolean
  statuses?: Readonly<Record<string, FlowStatus>>
  selectedId?: string | null
  selectedCard?: FlowSelectedCard
  focusSelected?: boolean | 'auto'
  startAt?: string
  panOnDrag?: boolean
  onOpen?: (id: string) => void
  onInsert?: (slotId: string) => void
  insertMenu?: (slotId: string) => readonly OverflowMenuItem[]
  cardMenu?: (id: string) => readonly OverflowMenuItem[]
  moveTargets?: (id: string) => readonly string[]
  onMove?: (id: string, slotId: string) => void
  problems?: Readonly<Record<string, FlowProblem>>
  highlighted?: ReadonlySet<string>
  highlightedEdges?: ReadonlySet<number>
  coveredRight?: number
  onBackgroundClick?: () => void
  minHeight?: number
  preview?: boolean
  laneRows?: boolean
  legendSlot?: ReactNode
  compact?: boolean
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
  highlightedEdges?: FlowDiagramProps['highlightedEdges']
  reading?: ReadonlyMap<string, number>
  movable?: ReadonlyMap<string, readonly string[]>
  compact?: boolean
  narrow?: boolean
  bandWidth?: number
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
  const byLane = new Map((props.lanes ?? []).map((lane) => [lane.id, lane]))
  const view = props.bandWidth ?? layout.width
  const bandSpan = Math.max(layout.width, view / laneZoom(layout, view)) + CARD_WIDTH
  const bands: Node[] = (layout.lanes ?? []).map(
    (band) =>
      ({
        id: `~lane:${band.id}`,
        type: 'lane',
        position: { x: -BAND_OVERHANG, y: band.y },
        width: bandSpan + 2 * BAND_OVERHANG,
        height: band.height,
        zIndex: 1,
        style: { pointerEvents: 'none' },
        draggable: false,
        selectable: false,
        focusable: false,
        connectable: false,
        deletable: false,
        data: {
          lane: byLane.get(band.id),
          paint: paints.get(band.id),
          labelWidth: layout.labelWidth ?? 0,
          compact: props.compact === true,
          narrow: props.narrow === true,
        } satisfies LaneData,
      }) satisfies FlowLaneNode,
  )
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
    const movable = props.movable?.has(placed.id) === true
    return {
      id: placed.id,
      type: placed.group ? 'group' : 'card',
      className: movable && !placed.group ? 'nopan' : undefined,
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
        movable,
        compact: props.compact === true,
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
  const nodes: Node[] = [
    ...bands,
    ...(points.length > 0 ? [...cards, ...points].sort((a, b) => keyOf(a) - keyOf(b)) : cards),
  ]
  const edgeState = (to: string): RunState | undefined => {
    if (!props.compact || !tracked) return undefined
    if (specs.get(to)?.shape === 'end') {
      const into = layout.edges.filter((e) => e.to === to).map((e) => props.statuses?.[e.from])
      return into.every((status) => status?.finished) ? 'done' : 'pending'
    }
    return runStateOf(props.statuses?.[to])
  }
  const edges: Edge[] = layout.edges.map((edge, index) => ({
    id: edge.id,
    type: 'link',
    source: edge.from,
    target: edge.to,
    hidden: !specs.has(edge.from) || !specs.has(edge.to),
    label: edge.label,
    ariaLabel: `From ${specs.get(edge.from)?.title ?? edge.from} to ${specs.get(edge.to)?.title ?? edge.to}`,
    focusable: false,
    selectable: false,
    deletable: false,
    data: {
      reference: props.references?.has(edge.id),
      points: edge.points,
      labelAt: edge.labelAt,
      title: props.titles.get(edge.id) ?? edge.title,
      name: edgeSpecs[index]?.label,
      insert: inserts.has(edge.id),
      picked: props.highlightedEdges?.has(index) === true,
      drop:
        edgeSpecs[index]?.insert?.id ??
        (specs.get(edge.to)?.shape === 'slot' ? edge.to : undefined),
      state: edgeState(edge.to),
    } satisfies LinkData,
    markerEnd:
      specs.get(edge.to)?.shape === 'slot'
        ? undefined
        : {
            type: MarkerType.ArrowClosed,
            width: 14,
            height: 14,
            ...(STATE_STROKE[edgeState(edge.to) as RunState]
              ? { color: STATE_STROKE[edgeState(edge.to) as RunState] }
              : {}),
          },
  }))
  return { nodes, edges }
}

const DRAG_START = 5
const DROP_REACH = 28
const GHOST_OFFSET = 14

interface DragView extends DropView {
  width: number
  height: number
}

interface Press {
  id: string
  pointerId: number
  x: number
  y: number
  zoom: number
  at: Point
  zones: DropZone[] | null
  active: string | null
}

function ghostTransform(press: Press): string {
  return `translate(${press.at.x}px, ${press.at.y}px) scale(${press.zoom})`
}

function ghostSize(spec: FlowNodeSpec, layout: FlowLayout): { width: number; height: number } {
  if (spec.shape === 'group') {
    const [width, height] = nodeSize({ shape: 'card', detail: spec.detail }, false)
    return { width, height }
  }
  const placed = layout.nodes.find((node) => node.id === spec.id)
  return { width: placed?.width ?? 0, height: placed?.height ?? 0 }
}

function useCardDrag({
  movable,
  specs,
  layout,
  edges,
  onMove,
}: {
  movable: ReadonlyMap<string, readonly string[]>
  specs: ReadonlyMap<string, FlowNodeSpec>
  layout: FlowLayout
  edges: readonly FlowEdgeSpec[]
  onMove: FlowDiagramProps['onMove']
}) {
  const { screenToFlowPosition, getViewport } = useReactFlow()
  const [drag, setDrag] = useState<DragView | null>(null)
  const press = useRef<Press | null>(null)
  const release = useRef<(() => void) | null>(null)
  const dragged = useRef(false)
  const ghost = useRef<HTMLDivElement | null>(null)
  const latest = useRef({ movable, specs, layout, edges, onMove })
  latest.current = { movable, specs, layout, edges, onMove }
  useEffect(() => () => release.current?.(), [layout])

  const onPointerDownCapture = (event: React.PointerEvent<HTMLDivElement>) => {
    dragged.current = false
    release.current?.()
    const { movable: now, specs: known, layout: drawn } = latest.current
    if (now.size === 0 || event.button !== 0 || event.pointerType === 'touch') return
    const target = event.target
    if (!(target instanceof Element) || target.closest('[data-flow-control]')) return
    const node = target.closest<HTMLElement>('.react-flow__node')
    const id = node?.dataset.id
    const spec = id === undefined ? undefined : known.get(id)
    if (!node || id === undefined || !spec || !now.has(id)) return
    if (spec.shape === 'group' && !target.closest('.flow-diagram__group-head')) return
    const frame = event.currentTarget
    const size = ghostSize(spec, drawn)
    const current: Press = {
      id,
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      zoom: getViewport().zoom,
      at: { x: 0, y: 0 },
      zones: null,
      active: null,
    }
    press.current = current
    let done = false
    const finish = (commit: boolean) => {
      if (done) return
      done = true
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', cancel)
      window.removeEventListener('blur', cancel)
      window.removeEventListener('keydown', key, true)
      release.current = null
      press.current = null
      if (!current.zones) return
      dragged.current = true
      setDrag(null)
      if (commit && current.active !== null) latest.current.onMove?.(current.id, current.active)
    }
    const move = (moved: PointerEvent) => {
      if (moved.pointerId !== current.pointerId) return
      if (!current.zones) {
        if (Math.hypot(moved.clientX - current.x, moved.clientY - current.y) < DRAG_START) return
        const targets = new Set(latest.current.movable.get(current.id))
        current.zones = dropZones(latest.current.layout, latest.current.edges, targets)
        setDrag({ source: current.id, targets, active: null, ...size })
      }
      moved.preventDefault()
      const rect = frame.getBoundingClientRect()
      current.at = {
        x: moved.clientX - rect.left + GHOST_OFFSET,
        y: moved.clientY - rect.top + GHOST_OFFSET,
      }
      if (ghost.current) ghost.current.style.transform = ghostTransform(current)
      const over = moved.target instanceof Node && frame.contains(moved.target)
      const active = over
        ? nearestDrop(
            current.zones,
            screenToFlowPosition({ x: moved.clientX, y: moved.clientY }),
            DROP_REACH / getViewport().zoom,
          )
        : null
      if (active === current.active) return
      current.active = active
      setDrag((shown) => (shown ? { ...shown, active } : shown))
    }
    const up = (lifted: PointerEvent) => {
      if (lifted.pointerId === current.pointerId) finish(true)
    }
    const cancel = () => finish(false)
    const key = (pressed: KeyboardEvent) => {
      if (pressed.key !== 'Escape' || !current.zones) return
      pressed.preventDefault()
      pressed.stopPropagation()
      finish(false)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', cancel)
    window.addEventListener('blur', cancel)
    window.addEventListener('keydown', key, true)
    release.current = cancel
  }

  const ghostRef = (element: HTMLDivElement | null) => {
    ghost.current = element
    if (element && press.current) element.style.transform = ghostTransform(press.current)
  }

  const consume = (): boolean => {
    const was = dragged.current
    dragged.current = false
    return was
  }

  return { drag, ghostRef, onPointerDownCapture, consume }
}

function DragGhost({
  drag,
  spec,
  paint,
  ghostRef,
}: {
  drag: DragView
  spec: FlowNodeSpec
  paint: CSSProperties | undefined
  ghostRef: (element: HTMLDivElement | null) => void
}) {
  const card: FlowNodeSpec =
    spec.shape === 'group'
      ? { ...spec, shape: 'card', kindLabel: undefined, note: undefined }
      : spec
  const size: CSSProperties = { width: drag.width, height: drag.height }
  return (
    <div ref={ghostRef} className="flow-diagram__ghost" aria-hidden style={size}>
      <div
        className={`flow-diagram__node flow-diagram__node--${card.shape}`}
        data-tone={card.tone}
        data-lane={paint ? card.lane : undefined}
        style={paint}
      >
        <CardBody spec={card} />
      </div>
    </div>
  )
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
  selectedCard,
  focusSelected,
  startAt,
  panOnDrag,
  onOpen,
  onInsert,
  insertMenu,
  cardMenu,
  moveTargets,
  onMove,
  problems,
  highlighted,
  highlightedEdges,
  coveredRight = 0,
  onBackgroundClick,
  preview = false,
  compact = false,
  onCardRoom,
  narrow,
  layout,
  height,
  width: frameWidth,
}: Pick<
  FlowDiagramProps,
  | 'label'
  | 'nodes'
  | 'edges'
  | 'lanes'
  | 'statuses'
  | 'selectedId'
  | 'selectedCard'
  | 'focusSelected'
  | 'startAt'
  | 'panOnDrag'
  | 'onOpen'
  | 'onInsert'
  | 'insertMenu'
  | 'cardMenu'
  | 'moveTargets'
  | 'onMove'
  | 'problems'
  | 'highlighted'
  | 'highlightedEdges'
  | 'coveredRight'
  | 'onBackgroundClick'
  | 'preview'
  | 'compact'
> & {
  height: number
  width: number
  narrow: boolean
  layout: FlowLayout
  onCardRoom?: (room: number) => void
}) {
  const controlled = compact && !preview && !narrow && !fitsPinned(layout, frameWidth)
  const baseWidth = frameWidth - CONTROLS_GUTTER
  const showMap =
    controlled &&
    (layout.lanes !== undefined ||
      (layout.height > MAP_MIN_HEIGHT &&
        (layout.width * laneZoom(layout, baseWidth) > baseWidth || layout.height > MAX_FRAME)))
  const gutter = !controlled ? 0 : showMap ? MAP_GUTTER : CONTROLS_GUTTER
  const [zoomHost, setZoomHost] = useState<HTMLDivElement | null>(null)
  const width = frameWidth - gutter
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
  const fine = useFinePointer()
  const movable = useMemo(() => {
    const out = new Map<string, readonly string[]>()
    if (!moveTargets || !onMove || !cardMenu || !fine || narrow) return out
    for (const node of nodes) {
      if (node.shape === 'slot') continue
      const targets = moveTargets(node.id)
      if (targets.length > 0) out.set(node.id, targets)
    }
    return out
  }, [moveTargets, onMove, cardMenu, fine, narrow, nodes])
  const paints = useMemo(() => lanePaint(lanes), [lanes])
  const mover = useCardDrag({ movable, specs, layout, edges, onMove })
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
        highlightedEdges,
        reading,
        movable,
        compact,
        narrow,
        bandWidth: width,
      }),
    [
      compact,
      narrow,
      width,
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
      highlightedEdges,
      reading,
      movable,
    ],
  )
  const { fitView, setViewport, getViewport, zoomIn, zoomOut } = useReactFlow()
  const zoomFloor = layout.lanes && compact ? FIT_FLOOR : MIN_ZOOM
  const atFloor = useStore((state) => state.transform[2] <= zoomFloor + 0.001)
  const wider = layout.width * laneZoom(layout, width) > width
  const fadeRoom = gutter > 0 && wider ? FADE_WIDTH : 0
  const fitRef = useRef<(wide?: boolean) => Promise<unknown>>(() => Promise.resolve())
  const fitLanes = (wide = false) => {
    const inset = layout.lanes ? (layout.labelWidth ?? 0) : 0
    const roots = layout.nodes.filter((node) => !node.parent)
    if (roots.length === 0 || (!layout.lanes && !wide))
      return fitView({ padding: FIT_PADDING, maxZoom: 1, duration: 0 })
    const left = Math.min(...roots.map((node) => node.x))
    const right = Math.max(...roots.map((node) => node.x + node.width))
    const bounds = {
      x: left - inset,
      y: 0,
      width: right - left + inset,
      height: layout.height,
    }
    if (layout.lanes) return setViewport(laneFit(bounds, width, height), { duration: 0 })
    if (wide) return setViewport(readableFit(bounds, width, height), { duration: 0 })
    return fitView({ padding: FIT_PADDING, maxZoom: 1, duration: 0 })
  }
  fitRef.current = fitLanes
  const revealRef = useRef(() => {})
  revealRef.current = () => {
    if (!selectedId || focusCurrent) return
    const box = absoluteBox(layout, selectedId)
    if (!box) return
    const view = getViewport()
    const left = box.x * view.zoom + view.x
    const right = left + box.width * view.zoom
    const edge = width - coveredRight - REVEAL_GAP - fadeRoom
    const start = (layout.lanes ? (layout.labelWidth ?? 0) * view.zoom : 0) + REVEAL_GAP
    let shift = right > edge ? edge - right : 0
    if (left + shift < start) shift = start - left
    if (shift === 0) return
    beforeReveal.current ??= view
    const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
    void setViewport({ ...view, x: view.x + shift }, { duration: calm ? 0 : 200 })
  }
  const beforeReveal = useRef<{ x: number; y: number; zoom: number } | null>(null)
  useEffect(() => {
    if (selectedId || !beforeReveal.current) return
    const back = beforeReveal.current
    beforeReveal.current = null
    const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
    void setViewport(back, { duration: calm ? 0 : 200 })
  }, [selectedId, setViewport])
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
  const focusId = focusCurrent ? (selectedId ?? startAt ?? nodes[0]?.id) : (startAt ?? nodes[0]?.id)
  const pinned = compact && !narrow
  const floating = pinned && fitsPinned(layout, width)
  const heightRef = useRef(height)
  heightRef.current = height
  const settledHeight = compact ? 0 : height
  useEffect(() => {
    const height = heightRef.current
    const focus = focusCurrent ? layout.nodes.find((node) => node.id === focusId) : undefined
    if (pinned) {
      const base = pinnedViewport(layout, width)
      const target = !floating && startAt ? absoluteBox(layout, startAt) : undefined
      const edge = width - REVEAL_GAP - fadeRoom
      const reach = target ? target.x + target.width : 0
      const view =
        layout.lanes && target && reach * base.zoom > edge
          ? { x: 0, y: 0, zoom: Math.min(base.zoom, Math.max(FIT_FLOOR, edge / reach)) }
          : layout.lanes
            ? base
            : target && (target.x + target.width) * base.zoom + base.x > edge
              ? { ...base, x: base.x + edge - (target.x + target.width) * base.zoom - base.x }
              : base
      void setViewport(view, { duration: 0 }).then(() => revealRef.current())
    } else if (focus) {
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
    else void fitRef.current().then(() => revealRef.current())
  }, [
    fitView,
    setViewport,
    layout,
    fadeRoom,
    settledHeight,
    narrow,
    width,
    focusId,
    focusCurrent,
    pinned,
    floating,
    startAt,
  ])
  useEffect(() => {
    revealRef.current()
  }, [coveredRight, selectedId, layout, width])
  const ghost = mover.drag ? specs.get(mover.drag.source) : undefined
  return (
    <HoverContext.Provider value={hover}>
      <DropContext.Provider value={mover.drag}>
        <ReactFlow
          nodes={flow.nodes}
          edges={flow.edges}
          nodeTypes={NODE_TYPES}
          edgeTypes={EDGE_TYPES}
          fitView={!layout.lanes && !narrow && !focusCurrent && !pinned}
          fitViewOptions={{ padding: FIT_PADDING, maxZoom: 1 }}
          minZoom={layout.lanes && compact ? FIT_FLOOR : MIN_ZOOM}
          maxZoom={1.6}
          className={gutter > 0 ? 'flow-diagram__pane' : undefined}
          style={gutter > 0 ? ({ '--flow-gutter': `${gutter}px` } as CSSProperties) : undefined}
          translateExtent={
            layout.lanes
              ? [
                  [-BAND_OVERHANG, -BAND_OVERHANG],
                  [
                    layout.width + BAND_OVERHANG + (gutter > 0 ? CARD_WIDTH : 0),
                    Math.max(layout.height, compact ? height / FIT_FLOOR : 0) + BAND_OVERHANG,
                  ],
                ]
              : undefined
          }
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
          panOnDrag={floating ? false : (panOnDrag ?? (focusCurrent || !narrow || overflowing))}
          panOnScroll={false}
          zoomOnPinch={!floating}
          zoomOnScroll={false}
          zoomOnDoubleClick={false}
          preventScrolling={false}
          proOptions={{ hideAttribution: true }}
          data-dragging={mover.drag ? true : undefined}
          onPointerDownCapture={mover.onPointerDownCapture}
          onNodeClick={(event, node) => {
            if (mover.consume()) return
            const target = event.target
            if (!(target instanceof Element) || !event.currentTarget.contains(target)) return
            if (target.closest('[data-flow-control]')) return
            const spec = specs.get(node.id)
            if (spec?.noteTarget && target.closest('[data-flow-note]')) {
              onOpen?.(spec.noteTarget)
              return
            }
            if (spec?.openable) onOpen?.(node.id)
          }}
          onPaneClick={
            onBackgroundClick
              ? () => {
                  if (!mover.consume()) onBackgroundClick()
                }
              : undefined
          }
          aria-label={label}
        >
          {showMap && zoomHost
            ? createPortal(
                <MiniMap
                  className="flow-diagram__minimap"
                  pannable
                  zoomable
                  ariaLabel="Overview of the whole diagram"
                  nodeBorderRadius={3}
                  nodeColor={miniMapColor}
                  nodeStrokeColor={miniMapColor}
                  maskStrokeColor="var(--ds-text-primary)"
                  maskStrokeWidth={2}
                  style={{ width: MAP_WIDTH, height: MAP_HEIGHT }}
                />,
                zoomHost,
              )
            : null}
          {selectedCard && selectedId && specs.has(selectedId) ? (
            <SelectedCardView
              nodeId={selectedId}
              card={selectedCard}
              coveredRight={coveredRight}
              onRoom={compact ? onCardRoom : undefined}
              still={floating}
              align={
                floating ? cardAlign(layout, selectedId, width) : layout.lanes ? 'start' : 'center'
              }
            />
          ) : null}
        </ReactFlow>
        {gutter > 0 ? (
          <div
            ref={setZoomHost}
            className={
              gutter === MAP_GUTTER
                ? 'flow-diagram__zoom flow-diagram__zoom--map'
                : 'flow-diagram__zoom'
            }
            data-flow-control
          >
            <IconButton
              variant="invisible"
              label="Zoom in"
              onClick={() => void zoomIn({ duration: 150 })}
            >
              <PlusIcon size={16} />
            </IconButton>
            <IconButton
              variant="invisible"
              label={atFloor ? 'Zoom out: already at the smallest readable size' : 'Zoom out'}
              disabled={atFloor}
              onClick={() => void zoomOut({ duration: 150 })}
            >
              <span aria-hidden>−</span>
            </IconButton>
            <IconButton
              variant="invisible"
              label="Fit the diagram"
              onClick={() => void fitLanes(compact)}
            >
              <span aria-hidden>Fit</span>
            </IconButton>
          </div>
        ) : null}
        {gutter > 0 && wider ? <div className="flow-diagram__fade" aria-hidden /> : null}
        {mover.drag && ghost ? (
          <DragGhost
            drag={mover.drag}
            spec={ghost}
            paint={ghost.lane && ghost.shape !== 'group' ? paints.get(ghost.lane) : undefined}
            ghostRef={mover.ghostRef}
          />
        ) : null}
      </DropContext.Provider>
    </HoverContext.Provider>
  )
}

function cardAlign(layout: FlowLayout, id: string, width: number): 'start' | 'center' | 'end' {
  const node = absolutize(layout.nodes).find((placed) => placed.id === id)
  if (!node) return 'start'
  const view = pinnedViewport(layout, width)
  const left = view.x + node.x * view.zoom
  return cardSide(left, left + node.width * view.zoom, width, CARD_WIDTH, CARD_EDGE)
}

function fitsPinned(layout: FlowLayout, width: number): boolean {
  if (!layout.lanes && layout.height + 2 * PINNED_PAD > MAX_FRAME) return false
  return layout.width <= (layout.lanes ? width : width - 2 * PINNED_PAD)
}

function pinnedViewport(layout: FlowLayout, width: number): { x: number; y: number; zoom: number } {
  if (layout.lanes) return { x: 0, y: 0, zoom: laneZoom(layout, width) }
  const zoom = Math.min(1, (width - 2 * PINNED_PAD) / Math.max(1, layout.width))
  return { x: (width - layout.width * zoom) / 2, y: PINNED_PAD, zoom }
}

const SCROLL_KEYS = new Set(['PageUp', 'PageDown', 'Home', 'End', 'ArrowUp', 'ArrowDown', ' '])
const TYPED_MS = 600
const PAGE_TOP = 96
const SETTLE_MS = 800
const SETTLE_MAX_MS = 3000

function scrollParent(el: HTMLElement): HTMLElement | null {
  for (let at = el.parentElement; at && at !== document.body; at = at.parentElement) {
    const style = getComputedStyle(at)
    if (/(auto|scroll)/.test(style.overflowY) && at.scrollHeight > at.clientHeight) return at
  }
  return null
}

function editable(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))
  )
}

const REVEAL_GAP = 24
const FADE_WIDTH = 36
const CONTROLS_ROOM = 40
const CONTROLS_GUTTER = 48
const MAP_GUTTER = 144
const MAP_MIN_HEIGHT = 220
const miniMapColor = (node: Node): string =>
  node.type === 'lane' ? 'var(--ds-border)' : 'var(--ds-text-secondary)'
const CARD_OFFSET = 10
const CARD_WIDTH = 440
const CARD_MIN = 240
const CARD_EDGE = 16
const PINNED_PAD = 20
const OPEN_LAYER =
  '[data-radix-popper-content-wrapper], [role="alertdialog"], [role="dialog"], [role="menu"]'
const OTHER_LAYER = `${OPEN_LAYER}, [role="listbox"]`

function shown(el: Element): boolean {
  if (el.closest('[hidden], [aria-hidden="true"], [inert]')) return false
  if (typeof el.checkVisibility === 'function') return el.checkVisibility()
  return el.getClientRects().length > 0
}

function SelectedCardView({
  nodeId,
  card,
  coveredRight,
  onRoom,
  still = false,
  align = 'center',
}: {
  nodeId: string
  card: FlowSelectedCard
  coveredRight: number
  onRoom?: (room: number) => void
  still?: boolean
  align?: 'start' | 'center' | 'end'
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [cardEl, setCardEl] = useState<HTMLDivElement | null>(null)
  const attach = useCallback((node: HTMLDivElement | null) => {
    ref.current = node
    setCardEl(node)
  }, [])
  useEffect(() => {
    const el = cardEl
    const host = el?.closest('.react-flow')
    if (!el || !host || !onRoom) return
    let frame = 0
    let tries = 0
    const measure = () => {
      const anchor = host
        .querySelector<HTMLElement>(`.react-flow__node[data-id="${CSS.escape(nodeId)}"]`)
        ?.getBoundingClientRect()
      if (!anchor || anchor.height === 0) {
        if (tries++ < 30) frame = requestAnimationFrame(measure)
        return
      }
      const top = host.getBoundingClientRect().top
      onRoom(Math.ceil(anchor.bottom - top + CARD_OFFSET + el.offsetHeight + REVEAL_GAP))
    }
    measure()
    const watch = new ResizeObserver(() => {
      tries = 0
      measure()
    })
    watch.observe(el)
    return () => {
      cancelAnimationFrame(frame)
      watch.disconnect()
    }
  }, [nodeId, onRoom, cardEl])
  const { getViewport, setViewport } = useReactFlow()
  const closeRef = useRef(card.onClose)
  closeRef.current = card.onClose
  const close = useCallback(() => {
    const host = ref.current?.closest('.react-flow')
    const node = host?.querySelector<HTMLElement>(
      `.react-flow__node[data-id="${CSS.escape(nodeId)}"] .flow-diagram__node`,
    )
    closeRef.current()
    node?.focus()
  }, [nodeId])
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      const own = ref.current
      const target = event.target instanceof Element ? event.target : null
      const layer = target?.closest(OTHER_LAYER)
      if (layer && layer !== own) return
      const open = Array.from(document.querySelectorAll(OPEN_LAYER)).some(
        (el) => el !== own && shown(el),
      )
      if (open) return
      event.preventDefault()
      close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [close])
  useEffect(() => {
    ref.current?.focus({ preventScroll: true })
  }, [nodeId])
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const opened = performance.now()
    let seen = opened
    const bringIn = () => {
      const now = performance.now()
      if (now - seen > SETTLE_MS || now - opened > SETTLE_MAX_MS) return
      const card = el.getBoundingClientRect()
      const footer = el.querySelector<HTMLElement>('[data-card-footer]')?.getBoundingClientRect()
      const scroller = scrollParent(el)
      const viewBottom = scroller ? scroller.getBoundingClientRect().bottom : window.innerHeight
      const delta = scrollToShow({
        cardTop: card.top,
        footerBottom: (footer ?? card).bottom,
        viewBottom: Math.min(viewBottom, window.innerHeight),
        gap: REVEAL_GAP,
        keepTop: PAGE_TOP / 2,
      })
      if (delta <= 0) return
      if (scroller) scroller.scrollTop += delta
      else window.scrollBy({ top: delta, behavior: 'auto' })
    }
    const frame = requestAnimationFrame(bringIn)
    const watch = new ResizeObserver(() => {
      seen = performance.now()
      requestAnimationFrame(bringIn)
    })
    watch.observe(el)
    return () => {
      cancelAnimationFrame(frame)
      watch.disconnect()
    }
  }, [nodeId])
  useEffect(() => {
    const el = ref.current
    if (!el) return
    let typed = -Infinity
    const onType = (event: Event) => {
      if (editable(event.target) && !SCROLL_KEYS.has((event as KeyboardEvent).key ?? ''))
        typed = performance.now()
    }
    const onScroll = () => {
      if (performance.now() - typed > TYPED_MS) return
      const focused = document.activeElement
      if (!(focused instanceof HTMLElement) || focused === el || !el.contains(focused)) return
      if (!editable(focused)) return
      const box = focused.getBoundingClientRect()
      const area = el.getBoundingClientRect()
      if (box.top >= area.top && box.bottom <= area.bottom) return
      const shift = box.top < area.top ? box.top - area.top : box.bottom - area.bottom
      el.scrollTo({ top: el.scrollTop + shift, behavior: 'instant' })
    }
    el.addEventListener('keydown', onType)
    el.addEventListener('input', onType)
    el.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      el.removeEventListener('keydown', onType)
      el.removeEventListener('input', onType)
      el.removeEventListener('scroll', onScroll)
    }
  }, [nodeId])
  useEffect(() => {
    if (!still) return
    const outside = (node: EventTarget | null): boolean => {
      const target = node instanceof Element ? node : null
      if (!target || !target.isConnected || ref.current?.contains(target)) return false
      return !target.closest('.react-flow') && !target.closest(OTHER_LAYER)
    }
    let pressedOutside = false
    const onPress = (event: PointerEvent) => {
      pressedOutside = outside(event.target)
    }
    const onOutside = (event: MouseEvent) => {
      const close = pressedOutside && outside(event.target)
      pressedOutside = false
      if (close) closeRef.current()
    }
    document.addEventListener('pointerdown', onPress, true)
    document.addEventListener('click', onOutside)
    return () => {
      document.removeEventListener('pointerdown', onPress, true)
      document.removeEventListener('click', onOutside)
    }
  }, [still])
  useEffect(() => {
    const el = cardEl
    if (!el || still) return
    let done = false
    const reveal = () => {
      const host = el.closest('.react-flow')
      if (done || !host) return
      const area = host.getBoundingClientRect()
      const labels = host.querySelector('.flow-diagram__lane-label')?.getBoundingClientRect()
      const fit = Math.max(
        CARD_MIN,
        Math.floor(area.width - coveredRight - (labels?.width ?? 0) - 2 * REVEAL_GAP),
      )
      el.style.maxWidth = fit < CARD_WIDTH ? `${fit}px` : ''
      const box = el.getBoundingClientRect()
      if (box.width === 0 && box.height === 0) return
      done = true
      const spare = area.width - coveredRight - box.width
      const reserve = Math.max(0, Math.min(CONTROLS_ROOM, spare - 2 * REVEAL_GAP))
      const side = Math.max(0, Math.min(REVEAL_GAP, (spare - reserve) / 2))
      const right = area.right - coveredRight - reserve - side
      let dx = box.right > right ? right - box.right : 0
      if (box.left + dx < area.left + side) dx = area.left + side - box.left
      const bottom = area.bottom - REVEAL_GAP
      const anchor = host
        .querySelector<HTMLElement>(`.react-flow__node[data-id="${CSS.escape(nodeId)}"]`)
        ?.getBoundingClientRect()
      const lowest = anchor ? area.top + REVEAL_GAP - anchor.top : 0
      const dy =
        !onRoom && box.bottom > bottom ? Math.max(bottom - box.bottom, Math.min(0, lowest)) : 0
      const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
      if (dx === 0 && dy === 0) return
      const view = getViewport()
      void setViewport({ ...view, x: view.x + dx, y: view.y + dy }, { duration: calm ? 0 : 200 })
    }
    const frame = requestAnimationFrame(reveal)
    const again = [SETTLE_MS / 2, SETTLE_MS].map((wait) =>
      window.setTimeout(() => {
        done = false
        reveal()
      }, wait),
    )
    const watch = new ResizeObserver(() => requestAnimationFrame(reveal))
    watch.observe(el)
    return () => {
      cancelAnimationFrame(frame)
      again.forEach((timer) => window.clearTimeout(timer))
      watch.disconnect()
    }
  }, [nodeId, coveredRight, getViewport, setViewport, onRoom, still, cardEl])
  return (
    <NodeToolbar
      nodeId={nodeId}
      isVisible
      position={Position.Bottom}
      offset={CARD_OFFSET}
      align={align}
    >
      <div
        ref={attach}
        className="flow-diagram__card nodrag nopan nowheel"
        data-grows={onRoom ? true : undefined}
        role="dialog"
        aria-label={card.label}
        tabIndex={-1}
        onClick={(event) => event.stopPropagation()}
      >
        {card.render()}
      </div>
    </NodeToolbar>
  )
}

const CARD_VARS = cardTypeVars() as CSSProperties

function Frame({
  children,
  height,
  banded = false,
  floating = false,
}: {
  children: ReactNode
  height: number
  banded?: boolean
  floating?: boolean
}) {
  return (
    <div
      className="flow-diagram__canvas"
      data-banded={banded || undefined}
      data-floating={floating || undefined}
      style={{ ...CARD_VARS, height }}
    >
      {children}
    </div>
  )
}

function LegendMark({ glyph, large = false }: { glyph: FlowGlyph | undefined; large?: boolean }) {
  if (!glyph) return <span className="flow-diagram__swatch" />
  const Glyph = GLYPHS[glyph]
  return (
    <span className="flow-diagram__legend-tile" data-large={large || undefined}>
      <Glyph size={large ? 14 : 12} aria-hidden />
    </span>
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
          <LegendMark glyph={lane.glyph} />
          {lane.label}
        </span>
      ))}
    </div>
  )
}

const REJECTED_WORD = 'Rejected'

const STATE_KEY: readonly (readonly [RunState, string])[] = [
  ['done', DONE_WORD],
  ['running', STATUS_WORDS.running],
  ['failed', STATUS_WORDS.failed],
  ['needs', STATUS_WORDS['needs-you']],
  ['waiting', STATUS_WORDS.waiting],
  ['stopped', STATUS_WORDS.stopped],
  ['rejected', REJECTED_WORD],
  ['pending', STATUS_WORDS.scheduled],
]

function StateLegend({
  nodes,
  statuses,
}: {
  nodes: readonly FlowNodeSpec[]
  statuses: Readonly<Record<string, FlowStatus>>
}) {
  const present = new Set<RunState>()
  const skipped = new Set<string>()
  let rejectedWord: string = REJECTED_WORD
  const waitingWords = new Set<string>()
  for (const node of nodes) {
    if (!['card', 'gate', 'stack'].includes(node.shape)) continue
    const status = statuses[node.id]
    present.add(runStateOf(status))
    if (status?.skipped) skipped.add(status.label)
    if (status?.rejected) rejectedWord = status.label
    if (status && runStateOf(status) === 'waiting') waitingWords.add(status.label)
  }
  const waitingWord = waitingWords.size === 1 ? [...waitingWords][0]! : STATUS_WORDS.waiting
  const shown = STATE_KEY.filter(([state]) => present.has(state))
  const pendingWord = skipped.has("Didn't run") ? "Didn't run" : STATUS_WORDS.scheduled
  return (
    <div className="flow-diagram__states" aria-hidden>
      {shown.map(([state, word]) => (
        <span key={state} className="flow-diagram__state" data-state={state}>
          <span className="flow-diagram__state-swatch" />
          {state === 'pending'
            ? pendingWord
            : state === 'rejected'
              ? rejectedWord
              : state === 'waiting'
                ? waitingWord
                : word}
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

function Diagram({
  label,
  nodes,
  edges,
  lanes,
  wrap = false,
  statuses,
  selectedId,
  selectedCard,
  focusSelected,
  startAt,
  panOnDrag,
  onOpen,
  onInsert,
  insertMenu,
  cardMenu,
  moveTargets,
  onMove,
  problems,
  highlighted,
  highlightedEdges,
  coveredRight,
  onBackgroundClick,
  minHeight = 0,
  stack = false,
  preview = false,
  laneRows = false,
  legendSlot,
  compact = false,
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
  const [cardRoom, setCardRoom] = useState(0)
  useEffect(() => setCardRoom(0), [selectedId])
  const row = useRef<RowMemo | null>(null)
  const tooBig = nodes.filter((node) => node.shape !== 'slot').length > MAX_FLOW_NODES
  const measured = width > 0
  const target = wrap && !narrow && measured ? wrapWidth(width) : undefined
  const rowOrder = useMemo(
    () =>
      laneRows && !preview && supportsLaneRows(nodes)
        ? usedLanes(nodes, lanes).map((lane) => lane.id)
        : [],
    [laneRows, preview, nodes, lanes],
  )
  const rowed = rowOrder.length > 0
  const key = `${
    rowed
      ? `${layoutKey(nodes, edges)}#rows:${rowOrder.join(',')}:${nodes.map((n) => n.lane ?? '').join(',')}`
      : `${layoutKey(nodes, edges)}#${target ?? ''}`
  }${compact ? '#compact' : ''}`
  const latest = useRef({ nodes, edges, lanes, rowOrder })
  latest.current = { nodes, edges, lanes, rowOrder }

  useEffect(() => {
    if (!measured || tooBig) return
    const wanted = rowed
      ? false
      : stack || nextVertical(vertical, width, rowFor(row.current, key), wrap)
    if (wanted !== vertical) setVertical(wanted)
  }, [measured, tooBig, width, vertical, key, wrap, stack, rowed])

  useEffect(() => {
    if (!measured || tooBig) return
    let stale = false
    setFailed(false)
    const current = latest.current
    layoutFlow(
      current.nodes,
      current.edges,
      vertical,
      narrow,
      vertical || target === undefined ? undefined : widthRef.current,
      current.rowOrder,
      compact,
    )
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
        const wanted =
          current.rowOrder.length > 0
            ? false
            : stack || nextVertical(vertical, widthRef.current, rowFor(row.current, key), wrap)
        if (wanted !== vertical) setVertical(wanted)
      })
      .catch((error: unknown) => {
        if (stale) return
        console.error('The workflow diagram could not be laid out', error)
        setFailed(true)
      })
    return () => {
      stale = true
    }
  }, [measured, tooBig, key, vertical, narrow, wrap, target, stack, compact])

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
    const banded = compact && layout.lanes !== undefined && !narrow
    const floating = compact && !narrow && fitsPinned(layout, width)
    const height = Math.max(
      minHeight,
      frameHeight(layout, width, narrow, compact),
      compact && selectedCard && selectedId ? cardRoom : 0,
    )
    content = (
      <Frame height={height} banded={banded} floating={floating}>
        <Canvas
          key={
            compact
              ? `${layout.vertical}:compact`
              : `${layout.vertical}:${layout.width}:${layout.height}:${height}`
          }
          label={label}
          nodes={current.nodes}
          edges={current.edges}
          lanes={current.lanes}
          statuses={statuses}
          selectedId={selectedId}
          selectedCard={selectedCard}
          focusSelected={focusSelected}
          startAt={startAt}
          panOnDrag={panOnDrag}
          onOpen={onOpen}
          onInsert={onInsert}
          insertMenu={insertMenu}
          cardMenu={cardMenu}
          moveTargets={moveTargets}
          onMove={onMove}
          problems={problems}
          highlighted={highlighted}
          highlightedEdges={highlightedEdges}
          coveredRight={coveredRight}
          onBackgroundClick={onBackgroundClick}
          preview={preview}
          compact={compact}
          onCardRoom={setCardRoom}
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
      {drawn && !tooBig && !failed && !preview ? (
        <div className="flow-diagram__bar">
          {drawn.layout.lanes || compact ? null : <Legend lanes={usedLanes(drawn.nodes, lanes)} />}
          {legendSlot}
          {compact && statuses ? <StateLegend nodes={drawn.nodes} statuses={statuses} /> : null}
        </div>
      ) : tooBig && legendSlot && !preview ? (
        <div className="flow-diagram__bar">{legendSlot}</div>
      ) : null}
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
