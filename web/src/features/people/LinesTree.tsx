import { Card } from '@keboola/design'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import { useRef, type KeyboardEvent } from 'react'
import { BranchItem, BranchList, IconButton, ListRow, StateView, StatusMark } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import {
  agentHref,
  linesMissing,
  linesVisible,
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
  manager_not_listed: 'Their manager is not listed in People',
  manager_cycle: 'Their manager reports to them, directly or further up',
  accountable_not_listed: 'The person who answers for it is not listed in People',
}

export interface LinesTreeProps {
  tree: LinesTree
  isOpen: (id: string) => boolean
  onToggle: (node: LinesNode, open: boolean) => void
  onLoadAll: (node: LinesNode) => void
  loading: ReadonlySet<string>
  failed: ReadonlySet<string>
  highlighted: ReadonlySet<string>
  you?: string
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

function counts(node: LinesNode): string | null {
  if (node.children_count === 0) return null
  const direct = pluralize(
    node.children_count,
    node.kind === 'agent' ? 'agent under it' : 'direct report',
    node.kind === 'agent' ? 'agents under it' : 'direct reports',
  )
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
  return <PersonFace person={{ name: node.name, email: node.email }} />
}

function Title({ node }: { node: LinesNode }) {
  if (node.kind !== 'agent') return <>{node.name}</>
  const word = needsWord(node.agent?.needs ?? null, accountable(node))
  return (
    <>
      {node.name} <AgentBadge />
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

function Branch({ id, props }: { id: string; props: LinesTreeProps }) {
  const { tree, isOpen, onToggle, onLoadAll, loading, failed, highlighted, you } = props
  const node = tree.nodes.get(id)
  if (!node) return null
  const open = node.children_count > 0 && isOpen(id)
  const shown = tree.children.get(id) ?? []
  const missing = linesMissing(node, tree)
  return (
    <>
      <Card bordered padding="none">
        <ListRow
          size="large"
          href={nodeHref(node)}
          data-lines-id={node.id}
          strong={highlighted.has(node.id)}
          mark={<Mark node={node} />}
          title={<Title node={node} />}
          sub={subLine(node)}
          note={
            node.id === you ? 'You' : node.root_reason ? ROOT_NOTES[node.root_reason] : undefined
          }
          action={
            node.children_count > 0 ? (
              <IconButton
                variant="invisible"
                size="icon"
                label={open ? `Hide who is under ${node.name}` : `Show who is under ${node.name}`}
                aria-expanded={open}
                onClick={() => onToggle(node, !open)}
              >
                {open ? (
                  <ChevronDown aria-hidden size={16} />
                ) : (
                  <ChevronRight aria-hidden size={16} />
                )}
              </IconButton>
            ) : undefined
          }
        />
      </Card>
      {open && (
        <BranchList label={`Under ${node.name}`}>
          {shown.map((child) => (
            <BranchItem key={child}>
              <Branch id={child} props={props} />
            </BranchItem>
          ))}
          {missing > 0 && (
            <BranchItem>
              {loading.has(id) ? (
                <StateView state="loading" message={`Loading who is under ${node.name}`} />
              ) : (
                <ListRow
                  muted
                  title={
                    failed.has(id)
                      ? `The rest of ${node.name}’s branch did not load. Try again`
                      : shown.length > 0
                        ? `Show ${formatNumber(missing)} more under ${node.name}`
                        : `Show the ${formatNumber(missing)} under ${node.name}`
                  }
                  onClick={() => onLoadAll(node)}
                />
              )}
            </BranchItem>
          )}
        </BranchList>
      )}
    </>
  )
}

function rowOf(target: EventTarget | null): HTMLElement | null {
  return target instanceof HTMLElement ? target.closest<HTMLElement>('[data-lines-id]') : null
}

export function LinesTree(props: LinesTreeProps) {
  const box = useRef<HTMLDivElement>(null)
  const { tree, isOpen, onToggle } = props
  const focusRow = (id: string | undefined) => {
    if (!id) return
    box.current?.querySelector<HTMLElement>(`[data-lines-id="${CSS.escape(id)}"]`)?.focus()
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const row = rowOf(event.target)
    const id = row?.dataset.linesId
    const node = id ? tree.nodes.get(id) : undefined
    if (!row || !id || !node || event.altKey || event.ctrlKey || event.metaKey) return
    const visible = linesVisible(tree, (key) => isOpen(key))
    const at = visible.indexOf(id)
    const open = node.children_count > 0 && isOpen(id)
    let handled = true
    if (event.key === 'ArrowDown') focusRow(visible[at + 1])
    else if (event.key === 'ArrowUp') focusRow(visible[at - 1])
    else if (event.key === 'Home') focusRow(visible[0])
    else if (event.key === 'End') focusRow(visible[visible.length - 1])
    else if (event.key === 'ArrowRight') {
      if (node.children_count > 0 && !open) onToggle(node, true)
      else focusRow(tree.children.get(id)?.[0])
    } else if (event.key === 'ArrowLeft') {
      if (open) onToggle(node, false)
      else focusRow(node.parent_id ?? undefined)
    } else handled = false
    if (handled) event.preventDefault()
  }
  return (
    <div ref={box} onKeyDown={onKeyDown}>
      {tree.roots.map((id) => (
        <Branch key={id} id={id} props={props} />
      ))}
    </div>
  )
}
