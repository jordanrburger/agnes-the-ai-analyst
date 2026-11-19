import { Button } from '@keboola/design'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import { BranchItem, BranchList, IconButton, ListRow, StateView, StatusMark } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'
import {
  agentHref,
  lineCounts,
  linesMissing,
  linesName,
  needsWord,
  personHref,
  personName,
  personStatusLabel,
  type LinesNode,
  type LinesTree,
  type PersonRef,
} from './model'
import { AgentBadge, PersonFace } from './PeopleTable'
import { AgentLedBadge } from './UnitTreePane'

const ROOT_NOTES: Record<string, string> = {
  manager_not_listed: 'Their manager is not in the directory',
  manager_cycle: 'Their reporting line loops back to them',
  accountable_not_listed: 'Who answers for it is not in the directory',
}

export interface LinesTreeProps {
  tree: LinesTree
  isOpen: (id: string) => boolean
  onToggle: (node: LinesNode, open: boolean) => void
  onLoadAll: (node: LinesNode) => void
  loading: ReadonlySet<string>
  failed: ReadonlyMap<string, unknown>
  path: ReadonlySet<string>
  you?: string
  active?: string
  rootsMissing: number
  rootsLoading: boolean
  rootsError: unknown
  onMoreRoots: () => void
}

export function accountable(node: LinesNode): PersonRef | null {
  const ref = node.agent?.accountable
  return ref ? { email: ref.email, user_id: ref.user_id ?? null, name: ref.name ?? null } : null
}

export function nodeHref(node: LinesNode): string {
  return node.kind === 'agent'
    ? agentHref(node.id.slice('agent:'.length))
    : personHref(node.email ?? node.id.slice('person:'.length))
}

function under(node: LinesNode): [string, string] {
  return node.kind === 'agent'
    ? ['agent under it', 'agents under it']
    : ['direct report', 'direct reports']
}

export function counts(node: LinesNode): string | null {
  const { reports, agents } = lineCounts(node)
  if (node.kind === 'person' && agents) {
    return [
      reports > 0 ? pluralize(reports, 'direct report', 'direct reports') : null,
      pluralize(agents, 'agent'),
    ]
      .filter(Boolean)
      .join(' · ')
  }
  if (node.children_count === 0) return null
  const [one, other] = under(node)
  const direct = pluralize(node.kind === 'person' ? reports : node.children_count, one, other)
  return node.descendants_count > node.children_count
    ? `${direct} · ${formatNumber(node.descendants_count)} in all`
    : direct
}

function subLine(node: LinesNode): string | undefined {
  const leads = node.agent?.leads_unit
  const owner = node.kind === 'agent' ? accountable(node) : null
  const parts = [
    leads ? `Leads ${leads.name}` : null,
    owner ? `Accountable: ${personName(owner)}` : node.title,
    personStatusLabel(node),
    counts(node),
  ].filter((part): part is string => Boolean(part))
  return parts.length > 0 ? parts.join(' · ') : undefined
}

export function Mark({ node }: { node: LinesNode }) {
  if (node.kind === 'agent')
    return (
      <AgentAvatar
        seed={node.id.slice('agent:'.length)}
        size={32}
        outline={node.agent?.status === 'draft'}
      />
    )
  return <PersonFace person={{ name: node.name ?? null, email: node.email ?? '' }} />
}

export function Title({ node, you }: { node: LinesNode; you: boolean }) {
  const name = linesName(node)
  if (node.kind !== 'agent') return <>{you ? `${name} (you)` : name}</>
  const word = needsWord(node.agent?.needs ?? null, accountable(node))
  return (
    <>
      {name} <AgentBadge />
      {node.agent?.leads_unit && (
        <>
          {' '}
          <AgentLedBadge />
        </>
      )}
      {word && (
        <>
          {' '}
          <StatusMark quiet tone="needs-you" label={word} />
        </>
      )}
    </>
  )
}

function Card({ node, props }: { node: LinesNode; props: LinesTreeProps }) {
  const { isOpen, onToggle, you } = props
  const open = node.children_count > 0 && isOpen(node.id)
  const name = linesName(node)
  return (
    <ListRow
      card
      size="large"
      href={nodeHref(node)}
      data-lines-id={node.id}
      mark={<Mark node={node} />}
      title={<Title node={node} you={node.id === you} />}
      sub={subLine(node)}
      note={node.root_reason ? ROOT_NOTES[node.root_reason] : undefined}
      action={
        node.children_count > 0 ? (
          <IconButton
            variant="invisible"
            size="icon"
            tabIndex={-1}
            aria-hidden
            label={`Who is under ${name}`}
            onClick={() => onToggle(node, !open)}
          >
            {open ? <ChevronDown aria-hidden size={16} /> : <ChevronRight aria-hidden size={16} />}
          </IconButton>
        ) : undefined
      }
    />
  )
}

function failedMessage(error: unknown): string {
  return `These people could not be loaded. ${humanError(error)}`
}

function Failed({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <StateView
      state="failed"
      message={failedMessage(error)}
      action={
        <Button variant="secondary" size="small" tabIndex={-1} onClick={onRetry}>
          Try again
        </Button>
      }
    />
  )
}

function StateItem({
  itemKey,
  level,
  setSize,
  posInSet,
  loadingMessage,
  error,
  onRetry,
}: {
  itemKey: string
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
      {failed ? (
        <Failed error={error} onRetry={onRetry} />
      ) : (
        <StateView state="loading" message={loadingMessage} />
      )}
    </BranchItem>
  )
}

function Rest({
  node,
  shown,
  missing,
  level,
  props,
}: {
  node: LinesNode
  shown: number
  missing: number
  level: number
  props: LinesTreeProps
}) {
  const { loading, failed, onLoadAll } = props
  const key = `more:${node.id}`
  if (loading.has(node.id) || failed.has(node.id))
    return (
      <StateItem
        itemKey={key}
        level={level}
        setSize={shown + 1}
        posInSet={shown + 1}
        loadingMessage={`Loading who is under ${linesName(node)}`}
        error={failed.has(node.id) ? failed.get(node.id) : undefined}
        onRetry={() => onLoadAll(node)}
      />
    )
  const [one, other] = under(node)
  const label =
    shown > 0
      ? `Show ${formatNumber(missing)} more ${pluralWord(missing, one, other)}`
      : `Show ${pluralize(missing, one, other)}`
  return (
    <BranchItem tree={{ key, level, setSize: shown + 1, posInSet: shown + 1 }}>
      <ListRow muted title={label} onClick={() => onLoadAll(node)} />
    </BranchItem>
  )
}

function Branch({
  id,
  level,
  setSize,
  posInSet,
  props,
}: {
  id: string
  level: number
  setSize: number
  posInSet: number
  props: LinesTreeProps
}) {
  const { tree, isOpen, path } = props
  const node = tree.nodes.get(id)
  if (!node) return null
  const open = node.children_count > 0 && isOpen(id)
  const shown = tree.children.get(id) ?? []
  const missing = linesMissing(node, tree)
  const name = linesName(node)
  return (
    <BranchItem
      current={path.has(id)}
      tree={{
        key: id,
        level,
        setSize,
        posInSet,
        expanded: node.children_count > 0 ? open : undefined,
      }}
    >
      <Card node={node} props={props} />
      {open && (
        <BranchList label={`Under ${name}`} tree="group">
          {shown.map((child, index) => (
            <Branch
              key={child}
              id={child}
              level={level + 1}
              setSize={shown.length + (missing > 0 ? 1 : 0)}
              posInSet={index + 1}
              props={props}
            />
          ))}
          {missing > 0 && (
            <Rest
              node={node}
              shown={shown.length}
              missing={missing}
              level={level + 1}
              props={props}
            />
          )}
        </BranchList>
      )}
    </BranchItem>
  )
}

export function LinesTree(props: LinesTreeProps) {
  const { tree, onToggle, active, rootsMissing, rootsLoading, rootsError } = props
  const more = Math.min(rootsMissing, 50)
  const extra = rootsLoading || rootsError !== undefined || more > 0
  const size = tree.roots.length + (extra ? 1 : 0)
  const label = `Show ${formatNumber(more)} more at the top`
  return (
    <BranchList
      tree="root"
      label="Reporting lines"
      active={active}
      onExpand={(key, open) => {
        const node = tree.nodes.get(key)
        if (node) onToggle(node, open)
      }}
    >
      {tree.roots.map((id, index) => (
        <Branch key={id} id={id} level={1} setSize={size} posInSet={index + 1} props={props} />
      ))}
      {rootsLoading || rootsError !== undefined ? (
        <StateItem
          itemKey="more:top"
          level={1}
          setSize={size}
          posInSet={size}
          loadingMessage="Loading more people at the top"
          error={rootsLoading ? undefined : rootsError}
          onRetry={props.onMoreRoots}
        />
      ) : more > 0 ? (
        <BranchItem tree={{ key: 'more:top', level: 1, setSize: size, posInSet: size }}>
          <ListRow muted title={label} onClick={props.onMoreRoots} />
        </BranchItem>
      ) : null}
    </BranchList>
  )
}
