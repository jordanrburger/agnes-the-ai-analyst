import { Button } from '@keboola/design'
import { ChevronDown, ChevronRight, X } from '@keboola/design/icons'
import { useEffect, useLayoutEffect, useRef, type CSSProperties, type ReactNode } from 'react'
import { BranchItem, BranchList } from './BranchList'
import { IconButton } from './IconButton'
import { ListRow } from './ListRow'
import { StateView } from './StateView'
import {
  CARD_H,
  CARD_W,
  FRAME_HEAD_LINES,
  TOP_MORE_ID,
  anchoredScroll,
  initialScroll,
  layoutOrgChart,
  moreId,
  pathExtent,
  pickAnchor,
  stubCount,
  stubId,
  stubReach,
  type ChartBox,
  type ChartFrame,
  type OrgChartLayout,
  type OrgChartNode,
  type OrgChartTree,
} from './orgChartLayout'
import './OrgChart.css'

export type { OrgChartGroup, OrgChartKind, OrgChartNode, OrgChartTree } from './orgChartLayout'

export interface OrgChartTop {
  moreLabel: string
  loadingLabel: string
  busy: boolean
  error?: string
  onMore: () => void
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
  stubs?: ReadonlyMap<string, string>
  onStub?: (id: string) => void
  top?: OrgChartTop
}

interface Parts {
  props: OrgChartProps
  layout: OrgChartLayout
}

const boxStyle = (box: ChartBox): CSSProperties => ({
  left: box.x,
  top: box.y,
  width: box.w,
  height: box.h,
})

function Card({ node }: { node: OrgChartNode }) {
  const shared = {
    card: true as const,
    size: 'large' as const,
    clamp: 1,
    'data-chart-id': node.id,
    mark: node.avatar,
    title: (
      <span className="org-chart__title">
        <span className="org-chart__name">{node.title}</span>
        {node.badges}
      </span>
    ),
    sub: node.subtitle,
    note: node.note,
    noteTone: node.noteTone,
    tooltip: node.tooltip,
  }
  if (node.href !== undefined) return <ListRow {...shared} href={node.href} />
  return <ListRow {...shared} onClick={node.onOpen} />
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
  return (
    <div className="org-chart__toggle">
      <IconButton
        variant="secondary"
        size="icon-sm"
        tabIndex={-1}
        aria-hidden
        label={node.toggleLabel}
        onMouseDown={(event) => {
          event.preventDefault()
          event.currentTarget
            .closest<HTMLElement>('.branch-list__item')
            ?.querySelector<HTMLElement>('[role="treeitem"]')
            ?.focus({ preventScroll: true })
        }}
        onClick={() => props.onToggle(node.id, !open)}
      >
        {open ? <ChevronDown aria-hidden size={14} /> : <ChevronRight aria-hidden size={14} />}
      </IconButton>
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
  return (
    <BranchItem
      style={box ? { ...boxStyle(box), position: 'absolute' } : undefined}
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
}: {
  itemKey: string
  box: ChartBox | undefined
  level: number
  setSize: number
  posInSet: number
  title: string
  onClick: () => void
}) {
  return (
    <BranchItem tree={{ key: itemKey, level, setSize, posInSet }}>
      <div className="org-chart__node" data-more="" style={box ? boxStyle(box) : undefined}>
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
  if (!node || !box) return null
  const open = node.childCount > 0 && props.isOpen(id)
  const kept = props.stubs?.get(id)
  const stubbed = open && kept !== undefined
  const loaded = props.tree.children.get(id) ?? []
  const shown = stubbed ? (props.tree.nodes.has(kept) ? [kept] : []) : loaded
  const missing = stubbed ? 0 : node.missing
  const extra = stubbed || missing > 0 ? 1 : 0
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
        style={boxStyle(box)}
        data-kind={node.kind ?? 'card'}
        data-lead={id === props.start || undefined}
        data-you={node.current || undefined}
      >
        <Card node={node} />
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
              title={node.stubLabel ?? `+ ${stubCount(node)} more here`}
              onClick={() => props.onStub?.(id)}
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
  return (
    <div
      className="org-chart__frame"
      aria-hidden
      style={{ left: frame.x, top: frame.y, width: frame.w, height: frame.h }}
    >
      <div
        className="org-chart__frame-head"
        style={{ height: frame.head, '--org-chart-head-lines': FRAME_HEAD_LINES } as CSSProperties}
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

export function OrgChart(props: OrgChartProps) {
  const { tree, active, resetKey, top } = props
  const layout = layoutOrgChart({
    tree,
    isOpen: props.isOpen,
    hasMoreAtTop: top !== undefined,
    stubs: props.stubs,
  })
  const parts: Parts = { props, layout }
  const size = tree.roots.length + (top ? 1 : 0)
  const scroller = useRef<HTMLDivElement>(null)
  const centred = useRef<string | undefined>(undefined)
  const last = useRef<{ layout: OrgChartLayout; left: number; top: number } | undefined>(undefined)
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
  useEffect(() => {
    const box = scroller.current
    if (
      !box ||
      box.clientWidth === 0 ||
      targetX === undefined ||
      targetY === undefined ||
      centred.current === resetKey
    )
      return
    centred.current = resetKey
    box.scrollTo(
      initialScroll(
        {
          target: { x: targetX, y: targetY, w: CARD_W, h: CARD_H },
          parent:
            parentX !== undefined && parentY !== undefined
              ? { x: parentX, y: parentY, w: CARD_W, h: CARD_H }
              : undefined,
          pathMin,
          pathMax,
          reachMax,
          centre,
        },
        { width: box.clientWidth, height: box.clientHeight },
      ),
    )
  }, [resetKey, targetX, targetY, parentX, parentY, pathMin, pathMax, reachMax, centre])
  useLayoutEffect(() => {
    const box = scroller.current
    const before = last.current
    last.current = { layout, left: box?.scrollLeft ?? 0, top: box?.scrollTop ?? 0 }
    if (!box || !before || before.layout === layout || centred.current !== resetKey) return
    if (box.clientWidth === 0) return
    const view = { width: box.clientWidth, height: box.clientHeight }
    const focused = document.activeElement?.closest<HTMLElement>('[data-chart-id]')
    const id = pickAnchor(before.layout, before, view, focused?.dataset.chartId)
    const from = id ? before.layout.byId.get(id) : undefined
    const to = id ? layout.byId.get(id) : undefined
    if (!from || !to || (from.x === to.x && from.y === to.y)) return
    last.current = { layout, ...anchoredScroll(from, to, before) }
    box.scrollTo(last.current)
  })
  const topBox = layout.byId.get(TOP_MORE_ID)
  return (
    <div className="org-chart">
      <div
        ref={scroller}
        className="org-chart__scroll"
        tabIndex={-1}
        onScroll={(event) => {
          if (last.current)
            last.current = {
              ...last.current,
              left: event.currentTarget.scrollLeft,
              top: event.currentTarget.scrollTop,
            }
        }}
      >
        <div className="org-chart__canvas" style={{ width: layout.width, height: layout.height }}>
          <svg
            className="org-chart__links"
            width={layout.width}
            height={layout.height}
            aria-hidden
            focusable="false"
          >
            {layout.links.map((link) => {
              const bend = link.y1 + (link.y2 - link.y1) / 2
              return (
                <path
                  key={link.to}
                  d={`M${link.x1} ${link.y1}V${bend}H${link.x2}V${link.y2}`}
                  data-ink={props.path.has(link.to) || undefined}
                />
              )
            })}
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
        </div>
      </div>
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
  display,
}: {
  chip: ReactNode
  onExpandAll: () => void
  onCollapseAll: () => void
  display?: ReactNode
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
      {display}
    </div>
  )
}
