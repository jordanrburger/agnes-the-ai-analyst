import { Button } from '@keboola/design'
import { ChevronDown, ChevronRight, X } from '@keboola/design/icons'
import { useEffect, useRef, type CSSProperties } from 'react'
import { BranchItem, BranchList, IconButton, ListRow, StateView, StatusMark } from '../../patterns'
import { DisplayMenu } from '../../patterns/DisplayMenu'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'
import { AgentBadge } from './PeopleTable'
import { Mark, accountable, nodeHref, type LinesTreeProps } from './LinesTree'
import {
  linesMissing,
  linesName,
  needsWord,
  personName,
  personStatusLabel,
  type LinesNode,
} from './model'
import {
  CARD_H,
  CARD_W,
  DEFAULT_LEVELS,
  MAX_LEVELS,
  MIN_LEVELS,
  FRAME_HEAD_LINES,
  TOP_MORE_ID,
  initialScroll,
  layoutOrgChart,
  moreId,
  pathExtent,
  stubReach,
  stubCount,
  stubId,
  type ChartBox,
  type ChartFrame,
  type OrgChartLayout,
} from './orgChartLayout'

export interface OrgChartProps extends LinesTreeProps {
  stubs?: ReadonlyMap<string, string>
  onStub: (node: LinesNode) => void
  lead?: string
  resetKey: string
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

function chartSub(node: LinesNode): string | undefined {
  if (node.kind === 'agent') {
    const owner = accountable(node)
    const answers = owner ? `answers: ${personName(owner)}` : (node.title ?? undefined)
    return node.agent?.leads_unit ? ['Agent-led', answers].filter(Boolean).join(' · ') : answers
  }
  const parts = [node.title, node.unit].filter((part): part is string => Boolean(part))
  return parts.length > 0 ? parts.join(' · ') : undefined
}

function chartCounts(node: LinesNode): string | null {
  if (node.children_count === 0) return null
  const direct = pluralize(
    node.children_count,
    node.kind === 'agent' ? 'agent' : 'report',
    node.kind === 'agent' ? 'agents' : 'reports',
  )
  return node.descendants_count > node.children_count
    ? `${direct} · ${formatNumber(node.descendants_count)} in all`
    : direct
}

function chartNote(node: LinesNode, open: boolean): string | undefined {
  const status = personStatusLabel(node)
  if (status) return status
  const count = chartCounts(node)
  if (!count) return undefined
  return open ? count : `+ ${count}`
}

function ChartTitle({ node, you }: { node: LinesNode; you: boolean }) {
  const name = linesName(node)
  const word =
    node.kind === 'agent' ? needsWord(node.agent?.needs ?? null, accountable(node)) : null
  return (
    <span className="org-chart__title">
      <span className="org-chart__name">{you ? `${name} (you)` : name}</span>
      {node.kind === 'agent' && !node.agent?.leads_unit && <AgentBadge />}
      {word && <StatusMark quiet tone="needs-you" label={word} />}
    </span>
  )
}

function Card({ node, open, parts }: { node: LinesNode; open: boolean; parts: Parts }) {
  const { props } = parts
  const note = chartNote(node, open)
  const status = personStatusLabel(node)
  const sub = chartSub(node)
  return (
    <ListRow
      card
      size="large"
      clamp={1}
      href={nodeHref(node)}
      data-lines-id={node.id}
      mark={<Mark node={node} />}
      title={<ChartTitle node={node} you={node.id === props.you} />}
      sub={sub}
      note={note}
      noteTone={status ? 'warning' : undefined}
      tooltip={[linesName(node), sub, note].filter(Boolean).join(' · ')}
    />
  )
}

function Toggle({ node, open, props }: { node: LinesNode; open: boolean; props: OrgChartProps }) {
  const name = linesName(node)
  return (
    <div className="org-chart__toggle">
      <IconButton
        variant="secondary"
        size="icon-sm"
        tabIndex={-1}
        aria-hidden
        label={`Who is under ${name}`}
        onMouseDown={(event) => {
          event.preventDefault()
          event.currentTarget
            .closest<HTMLElement>('.branch-list__item')
            ?.querySelector<HTMLElement>('[role="treeitem"]')
            ?.focus({ preventScroll: true })
        }}
        onClick={() => props.onToggle(node, !open)}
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
  loadingMessage,
  error,
  onRetry,
}: {
  itemKey: string
  box: ChartBox | undefined
  level: number
  setSize: number
  posInSet: number
  loadingMessage: string
  error?: unknown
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
        label: failed
          ? 'These people could not be loaded. Press Enter to try again.'
          : loadingMessage,
        busy: !failed,
        onActivate: failed ? onRetry : undefined,
      }}
    >
      <div className="org-chart__state">
        {failed ? (
          <StateView
            state="failed"
            message={`These people could not be loaded. ${humanError(error)}`}
            action={
              <Button variant="secondary" size="small" tabIndex={-1} onClick={onRetry}>
                Try again
              </Button>
            }
          />
        ) : (
          <StateView state="loading" message={loadingMessage} />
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
  missing,
  level,
  parts,
}: {
  node: LinesNode
  shown: number
  missing: number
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
        loadingMessage={`Loading who is under ${linesName(node)}`}
        error={props.failed.has(node.id) ? props.failed.get(node.id) : undefined}
        onRetry={() => props.onLoadAll(node)}
      />
    )
  const word = node.kind === 'agent' ? 'agent' : 'direct report'
  const title =
    shown > 0
      ? `Show ${formatNumber(missing)} more`
      : `Show ${pluralize(missing, word, `${word}s`)}`
  return (
    <MoreItem
      itemKey={key}
      box={box}
      level={level}
      setSize={shown + 1}
      posInSet={shown + 1}
      title={title}
      onClick={() => props.onLoadAll(node)}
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
  const open = node.children_count > 0 && props.isOpen(id)
  const kept = props.stubs?.get(id)
  const stubbed = open && kept !== undefined
  const loaded = props.tree.children.get(id) ?? []
  const shown = stubbed ? (props.tree.nodes.has(kept) ? [kept] : []) : loaded
  const missing = stubbed ? 0 : linesMissing(node, props.tree)
  const extra = stubbed || missing > 0 ? 1 : 0
  return (
    <BranchItem
      current={props.path.has(id)}
      tree={{
        key: id,
        level,
        setSize,
        posInSet,
        expanded: node.children_count > 0 ? open : undefined,
      }}
    >
      <div
        className="org-chart__node"
        style={boxStyle(box)}
        data-kind={node.kind}
        data-lead={id === props.lead || undefined}
        data-you={id === props.you || undefined}
      >
        <Card node={node} open={open} parts={parts} />
        {node.children_count > 0 && <Toggle node={node} open={open} props={props} />}
      </div>
      {open && (
        <BranchList label={`Under ${linesName(node)}`} tree="group">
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
              title={`+ ${formatNumber(stubCount(node))} more here`}
              onClick={() => props.onStub(node)}
            />
          )}
          {missing > 0 && (
            <Rest
              node={node}
              shown={shown.length}
              missing={missing}
              level={level + 1}
              parts={parts}
            />
          )}
        </BranchList>
      )}
    </BranchItem>
  )
}

function Frame({ frame, tree }: { frame: ChartFrame; tree: LinesTreeProps['tree'] }) {
  const node = tree.nodes.get(frame.id)
  const unit = node?.agent?.leads_unit
  const owner = node ? accountable(node) : null
  const lead = `led by ${node ? linesName(node) : 'an agent'}${owner ? ` · accountable ${personName(owner)}` : ''}`
  return (
    <div
      className="org-chart__frame"
      aria-hidden
      style={{ left: frame.x, top: frame.y, width: frame.w, height: frame.h }}
    >
      <div
        className="org-chart__frame-head"
        style={{ height: frame.head, '--org-chart-head-lines': FRAME_HEAD_LINES } as CSSProperties}
        title={`${unit?.name ?? 'Unit'} · agent-led unit · ${lead}`}
      >
        <span>
          <b>{unit?.name ?? 'Unit'}</b> · agent-led unit
        </span>
        <span>{lead}</span>
      </div>
    </div>
  )
}

export function OrgChart(props: OrgChartProps) {
  const { tree, rootsMissing, rootsLoading, rootsError, active, resetKey } = props
  const more = Math.min(rootsMissing, 50)
  const extra = rootsLoading || rootsError !== undefined || more > 0
  const layout = layoutOrgChart({
    tree,
    isOpen: props.isOpen,
    hasMoreAtTop: extra,
    stubs: props.stubs,
  })
  const parts: Parts = { props, layout }
  const size = tree.roots.length + (extra ? 1 : 0)
  const scroller = useRef<HTMLDivElement>(null)
  const centred = useRef<string | undefined>(undefined)
  const goal = props.lead && layout.byId.has(props.lead) ? props.lead : active
  const centre = goal !== undefined && goal === props.lead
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
  const topBox = layout.byId.get(TOP_MORE_ID)
  const label = `Show ${formatNumber(more)} more at the top`
  return (
    <div className="org-chart">
      <div ref={scroller} className="org-chart__scroll" tabIndex={-1}>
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
            <Frame key={frame.id} frame={frame} tree={tree} />
          ))}
          <BranchList
            tree="root"
            label="Reporting lines"
            className="org-chart__tree"
            active={active}
            onExpand={(key, open) => {
              const node = tree.nodes.get(key)
              if (node) props.onToggle(node, open)
            }}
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
            {rootsLoading || rootsError !== undefined ? (
              <StateItem
                itemKey={TOP_MORE_ID}
                box={topBox}
                level={1}
                setSize={size}
                posInSet={size}
                loadingMessage="Loading more people at the top"
                error={rootsLoading ? undefined : rootsError}
                onRetry={props.onMoreRoots}
              />
            ) : more > 0 ? (
              <MoreItem
                itemKey={TOP_MORE_ID}
                box={topBox}
                level={1}
                setSize={size}
                posInSet={size}
                title={label}
                onClick={props.onMoreRoots}
              />
            ) : null}
          </BranchList>
        </div>
      </div>
    </div>
  )
}

export function OrgChartChip({
  startLabel,
  fromTop,
  onTop,
}: {
  startLabel: string
  fromTop: boolean
  onTop: () => void
}) {
  return (
    <span className="org-chart__chip">
      <span>From: {startLabel}</span>
      {fromTop && (
        <IconButton variant="invisible" size="icon-sm" label="Back to the top" onClick={onTop}>
          <X aria-hidden size={14} />
        </IconButton>
      )}
    </span>
  )
}

export function OrgChartControls({
  startLabel,
  fromTop,
  show,
  levels,
  onTop,
  onExpandAll,
  onCollapseAll,
  onShow,
  onLevels,
}: {
  startLabel: string
  fromTop: boolean
  show: 'people' | 'agents'
  levels: number
  onTop: () => void
  onExpandAll: () => void
  onCollapseAll: () => void
  onShow: (show: 'people' | 'agents') => void
  onLevels: (levels: number) => void
}) {
  const choices = Array.from({ length: MAX_LEVELS - MIN_LEVELS + 1 }, (_, index) => {
    const value = MIN_LEVELS + index
    return { value: String(value), label: `${value} levels` }
  })
  return (
    <div className="org-chart__controls">
      <OrgChartChip startLabel={startLabel} fromTop={fromTop} onTop={onTop} />
      <Button variant="secondary" size="small" onClick={onExpandAll}>
        Expand all
      </Button>
      <Button variant="secondary" size="small" onClick={onCollapseAll}>
        Collapse all
      </Button>
      <DisplayMenu
        fields={{
          label: 'Show',
          items: [{ key: 'agents', label: 'Agents' }],
          shown: show === 'agents' ? ['agents'] : [],
          onChange: (shown) => onShow(shown.includes('agents') ? 'agents' : 'people'),
        }}
        grouping={{
          label: 'Levels shown',
          items: choices,
          value: String(levels),
          onChange: (value) => onLevels(Number(value)),
        }}
        changed={show === 'agents' || levels !== DEFAULT_LEVELS}
        onReset={() => {
          onShow('people')
          onLevels(DEFAULT_LEVELS)
        }}
      />
    </div>
  )
}

const LEGEND: readonly { kind: string; label: string }[] = [
  { kind: 'person', label: 'Person' },
  { kind: 'agent', label: 'Agent' },
  { kind: 'unit', label: 'Agent-led unit' },
  { kind: 'lead', label: 'Start of this line' },
  { kind: 'path', label: 'Your line' },
]

export function OrgChartLegend() {
  return (
    <ul className="org-chart__legend" aria-label="Legend">
      {LEGEND.map((item) => (
        <li key={item.kind}>
          <span className="org-chart__swatch" data-kind={item.kind} aria-hidden />
          {item.label}
        </li>
      ))}
    </ul>
  )
}
