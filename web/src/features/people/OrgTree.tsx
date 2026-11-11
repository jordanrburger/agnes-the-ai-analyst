import { AgentAvatar } from '../../patterns/AgentAvatar'
import { Card } from '@keboola/design'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import { useMemo, useState, type MouseEvent } from 'react'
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
import { AgentBadge, PersonFace, rowHref } from './PeopleTable'
import { AgentLedBadge } from './UnitTreePane'

export function ledByLine(
  unit: Pick<UnitNode, 'kind' | 'lead' | 'accountable'>,
): string | undefined {
  const parts = [
    unit.lead
      ? `Led by ${unit.lead.name}`
      : unit.kind === 'agent_led'
        ? 'Led by an agent you cannot see'
        : null,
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

export interface OrgTreeOpen {
  selected?: string
  href: (email: string) => string
  onPerson: (email: string) => void
}

function plainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return !(event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0)
}

function personEmail(node: OrgNode): string | undefined {
  return node.kind === 'person' ? (node.row.email ?? node.row.key) : undefined
}

function Branch({
  node,
  state,
  onToggle,
  opener,
  cards = false,
}: {
  node: OrgNode
  state: ExpandState
  onToggle: (node: OrgNode) => void
  opener?: OrgTreeOpen
  cards?: boolean
}) {
  const email = personEmail(node)
  const name = orgName(node)
  const open = isExpanded(state, node)
  const hasChildren = node.children.length > 0
  const row = (
    <ListRow
      size="large"
      href={
        node.kind === 'agent_led'
          ? unitHref(node.unit.unit_path)
          : email && opener
            ? opener.href(email)
            : rowHref(node.row)
      }
      onClick={
        email && opener
          ? (event: MouseEvent<HTMLAnchorElement>) => {
              if (!plainClick(event)) return
              event.preventDefault()
              opener.onPerson(email)
            }
          : undefined
      }
      selected={email !== undefined && opener?.selected === email}
      mark={
        node.kind === 'agent_led' ? (
          <UnitMark node={node} />
        ) : node.kind === 'agent' ? (
          <AgentAvatar seed={node.row.key} size={32} outline={node.row.agent?.status === 'draft'} />
        ) : (
          <PersonFace person={{ name: node.row.name, email: node.row.email ?? node.row.key }} />
        )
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
            {open ? <ChevronDown aria-hidden size={16} /> : <ChevronRight aria-hidden size={16} />}
          </IconButton>
        ) : undefined
      }
    />
  )
  return (
    <>
      {cards ? (
        <Card bordered padding="none">
          {row}
        </Card>
      ) : (
        row
      )}
      {hasChildren && open && (
        <BranchList label={`Under ${name}`}>
          {node.children.map((child) => (
            <BranchItem key={child.key}>
              <Branch
                node={child}
                state={state}
                onToggle={onToggle}
                opener={opener}
                cards={cards}
              />
            </BranchItem>
          ))}
        </BranchList>
      )}
    </>
  )
}

export function OrgChart({
  roots,
  state,
  onToggle,
}: {
  roots: readonly OrgNode[]
  state: ExpandState
  onToggle: (node: OrgNode) => void
}) {
  return (
    <>
      {roots.map((node) => (
        <Branch key={node.key} node={node} state={state} onToggle={onToggle} cards />
      ))}
    </>
  )
}

export function OrgTree({
  rows,
  agentLed,
  opener,
}: {
  rows: readonly PeopleSearchRow[]
  agentLed?: readonly UnitNode[]
  opener?: OrgTreeOpen
}) {
  const roots = useMemo(() => buildOrgTree(rows, agentLed), [rows, agentLed])
  const [state, setState] = useState<ExpandState>({})
  const toggle = (node: OrgNode) => setState((prev) => toggleExpanded(prev, node))
  return (
    <>
      {roots.map((node) => (
        <Branch key={node.key} node={node} state={state} onToggle={toggle} opener={opener} />
      ))}
    </>
  )
}
