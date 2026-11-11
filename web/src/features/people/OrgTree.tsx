import { AgentAvatar } from '../../patterns/AgentAvatar'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import { useMemo, useState } from 'react'
import { BranchItem, BranchList, IconButton, ListRow, StatusMark } from '../../patterns'
import {
  buildOrgTree,
  isExpanded,
  needsWord,
  orgName,
  personName,
  toggleExpanded,
  unitHref,
  type ExpandState,
  type OrgNode,
  type OrgUnitNode,
  type PeopleSearchRow,
  type UnitNode,
} from './model'
import { AgentBadge, rowHref } from './PeopleTable'
import { AgentLedBadge } from './UnitTreePane'

export function ledByLine(unit: Pick<UnitNode, 'lead' | 'accountable'>): string | undefined {
  const parts = [
    unit.lead ? `Led by ${unit.lead.name}` : null,
    unit.accountable ? `answers for it: ${personName(unit.accountable)}` : null,
  ].filter((part): part is string => part !== null)
  return parts.length > 0 ? parts.join(' · ') : undefined
}

function nodeSub(node: OrgNode): string | undefined {
  if (node.kind === 'agent_led') return ledByLine(node.unit)
  if (node.kind === 'person') return node.row.title ?? undefined
  return node.row.accountable ? `Accountable: ${personName(node.row.accountable)}` : undefined
}

function NodeMark({ node }: { node: OrgNode }) {
  if (node.kind !== 'agent') return null
  const word = needsWord(node.row.agent?.needs ?? null, node.row.accountable)
  return word ? <StatusMark quiet tone="needs-you" label={word} /> : null
}

function UnitMark({ node }: { node: OrgUnitNode }) {
  const lead = node.unit.lead
  return lead ? <AgentAvatar seed={lead.id} size={32} /> : null
}

function Branch({
  node,
  state,
  onToggle,
}: {
  node: OrgNode
  state: ExpandState
  onToggle: (node: OrgNode) => void
}) {
  const name = orgName(node)
  const open = isExpanded(state, node)
  const hasChildren = node.children.length > 0
  return (
    <>
      <ListRow
        size="large"
        href={node.kind === 'agent_led' ? unitHref(node.unit.unit_path) : rowHref(node.row)}
        mark={
          node.kind === 'agent_led' ? (
            <UnitMark node={node} />
          ) : node.kind === 'agent' ? (
            <AgentAvatar
              seed={node.row.key}
              size={32}
              outline={node.row.agent?.status === 'draft'}
            />
          ) : undefined
        }
        title={
          node.kind === 'agent_led' ? (
            <>
              {name} <AgentLedBadge />
            </>
          ) : node.kind === 'agent' ? (
            <>
              {name} <AgentBadge /> <NodeMark node={node} />
            </>
          ) : (
            name
          )
        }
        sub={nodeSub(node)}
        action={
          hasChildren ? (
            <IconButton
              variant="invisible"
              size="icon"
              label={open ? `Hide who is under ${name}` : `Show who is under ${name}`}
              aria-expanded={open}
              onClick={() => onToggle(node)}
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
      {hasChildren && open && (
        <BranchList label={`Under ${name}`}>
          {node.children.map((child) => (
            <BranchItem key={child.key}>
              <Branch node={child} state={state} onToggle={onToggle} />
            </BranchItem>
          ))}
        </BranchList>
      )}
    </>
  )
}

export function OrgTree({
  rows,
  agentLed,
}: {
  rows: readonly PeopleSearchRow[]
  agentLed?: readonly UnitNode[]
}) {
  const roots = useMemo(() => buildOrgTree(rows, agentLed), [rows, agentLed])
  const [state, setState] = useState<ExpandState>({})
  const toggle = (node: OrgNode) => setState((prev) => toggleExpanded(prev, node))
  return (
    <>
      {roots.map((node) => (
        <Branch key={node.key} node={node} state={state} onToggle={toggle} />
      ))}
    </>
  )
}
