import { Button } from '@keboola/design'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import {
  BranchItem,
  BranchList,
  IconButton,
  ListRow,
  StateView,
  StatusMark,
  useBranchTabIndex,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'
import {
  agentHref,
  linesMissing,
  linesName,
  needsWord,
  personHref,
  personName,
  type LinesNode,
  type LinesTree,
  type PersonRef,
} from './model'
import { AgentBadge, PersonFace } from './PeopleTable'
import { AgentLedBadge } from './UnitTreePane'

const ROOT_NOTES: Record<string, string> = {
  manager_not_listed: 'Their manager is not listed',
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
  rootsTotal: number
  rootsMissing: number
  rootsLoading: boolean
  rootsError: unknown
  onMoreRoots: () => void
}

function accountable(node: LinesNode): PersonRef | null {
  const ref = node.agent?.accountable
  return ref ? { email: ref.email, user_id: ref.user_id ?? null, name: ref.name ?? null } : null
}

function nodeHref(node: LinesNode): string {
  return node.kind === 'agent'
    ? agentHref(node.id.slice('agent:'.length))
    : personHref(node.email ?? node.id.slice('person:'.length))
}

function under(node: LinesNode): [string, string] {
  return node.kind === 'agent'
    ? ['agent under it', 'agents under it']
    : ['direct report', 'direct reports']
}

function counts(node: LinesNode): string | null {
  if (node.children_count === 0) return null
  const [one, other] = under(node)
  const direct = pluralize(node.children_count, one, other)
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
    counts(node),
  ].filter((part): part is string => Boolean(part))
  return parts.length > 0 ? parts.join(' · ') : undefined
}

function Mark({ node }: { node: LinesNode }) {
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

function Title({ node, you }: { node: LinesNode; you: boolean }) {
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
  const tabIndex = useBranchTabIndex()
  const { isOpen, onToggle, you } = props
  const open = node.children_count > 0 && isOpen(node.id)
  const name = linesName(node)
  return (
    <ListRow
      card
      size="large"
      href={nodeHref(node)}
      tabIndex={tabIndex}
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
            label={`Who is under ${name}`}
            aria-expanded={open}
            onClick={() => onToggle(node, !open)}
          >
            {open ? <ChevronDown aria-hidden size={16} /> : <ChevronRight aria-hidden size={16} />}
          </IconButton>
        ) : undefined
      }
    />
  )
}

function MoreRow({ label, onClick }: { label: string; onClick: () => void }) {
  const tabIndex = useBranchTabIndex()
  return <ListRow muted title={label} tabIndex={tabIndex} onClick={onClick} />
}

function Failed({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <StateView
      state="failed"
      message={`These people could not be loaded. ${humanError(error)}`}
      action={
        <Button variant="secondary" size="small" onClick={onRetry}>
          Try again
        </Button>
      }
    />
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
  if (loading.has(node.id))
    return (
      <BranchItem>
        <StateView state="loading" message={`Loading who is under ${linesName(node)}`} />
      </BranchItem>
    )
  if (failed.has(node.id))
    return (
      <BranchItem>
        <Failed error={failed.get(node.id)} onRetry={() => onLoadAll(node)} />
      </BranchItem>
    )
  const [one, other] = under(node)
  const label =
    shown > 0
      ? `Show ${formatNumber(missing)} more ${pluralWord(missing, one, other)}`
      : `Show ${pluralize(missing, one, other)}`
  return (
    <BranchItem
      tree={{
        key: `more:${node.id}`,
        label,
        level,
        setSize: node.children_count,
        posInSet: shown + 1,
      }}
    >
      <MoreRow label={label} onClick={() => onLoadAll(node)} />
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
  const { tree, isOpen, path, you } = props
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
        label: id === you ? `${name} (you)` : name,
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
              setSize={node.children_count}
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
  const { tree, onToggle, active, rootsTotal, rootsMissing, rootsLoading, rootsError } = props
  const more = Math.min(rootsMissing, 50)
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
        <Branch
          key={id}
          id={id}
          level={1}
          setSize={Math.max(rootsTotal, tree.roots.length)}
          posInSet={index + 1}
          props={props}
        />
      ))}
      {rootsLoading ? (
        <BranchItem>
          <StateView state="loading" message="Loading more people at the top" />
        </BranchItem>
      ) : rootsError ? (
        <BranchItem>
          <Failed error={rootsError} onRetry={props.onMoreRoots} />
        </BranchItem>
      ) : more > 0 ? (
        <BranchItem
          tree={{
            key: 'more:top',
            label: `Show ${formatNumber(more)} more at the top`,
            level: 1,
            setSize: rootsTotal,
            posInSet: tree.roots.length + 1,
          }}
        >
          <MoreRow
            label={`Show ${formatNumber(more)} more at the top`}
            onClick={props.onMoreRoots}
          />
        </BranchItem>
      ) : null}
    </BranchList>
  )
}
