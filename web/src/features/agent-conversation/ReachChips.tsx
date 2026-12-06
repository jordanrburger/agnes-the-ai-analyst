import { OverflowMenu } from '../../patterns/OverflowMenu'
import { ResourceChip } from '../../patterns/ResourceChip'
import { pluralize } from '../../patterns/pluralize'
import { hiddenKind, reachChip, type reachGroups } from '../agents-list/AgentDetail'
import { itemTrouble } from './reachTrouble'

const CHIPS = 8

export interface RemovalTarget {
  id: string
  name: string
  deleted: boolean
}

export function ReachChips({
  groups,
  missing,
  recipient,
  owner,
  connectionMarks = false,
  lead,
  note,
  onConnect,
  onRemove,
}: {
  lead?: string
  note?: string
  onConnect?: (sourceId: string, fixHref: string) => void
  onRemove?: (target: RemovalTarget) => void
  groups: ReturnType<typeof reachGroups>
  missing: number
  recipient: boolean
  owner: string
  connectionMarks?: boolean
}) {
  const actsAs = recipient ? owner : null
  return (
    <div className="agent-panel-about__stack">
      {lead ? <span className="agent-panel-about__state">{lead}</span> : null}
      {groups.length > 0 ? (
        <ul className="agent-detail__chips">
          {groups.flatMap((g) => {
            const removeFrom = g.key === 'connections' && !g.areaOpen ? onRemove : undefined
            return [
              ...(removeFrom ? g.items : g.items.slice(0, CHIPS)).map((item) => {
                const trouble = itemTrouble(item, actsAs)
                const chip = reachChip(item, actsAs, connectionMarks)
                const sourceId = item.type === 'connection' ? item.id : null
                const fixHref = chip.fixHref
                const remove =
                  removeFrom && sourceId
                    ? () =>
                        removeFrom({
                          id: sourceId,
                          name: chip.name,
                          deleted: Boolean(item.deleted),
                        })
                    : undefined
                return (
                  <li
                    key={`${item.type}:${item.id ?? item.name}`}
                    className={
                      remove
                        ? 'agent-panel-about__line agent-panel-about__line--removable'
                        : 'agent-panel-about__line'
                    }
                  >
                    <ResourceChip
                      size="sm"
                      neutral
                      {...chip}
                      onFix={
                        onConnect && sourceId && fixHref
                          ? () => onConnect(sourceId, fixHref)
                          : undefined
                      }
                    />
                    {trouble ? (
                      <span className="agent-panel-about__trouble">· {trouble}</span>
                    ) : null}
                    {remove ? (
                      <OverflowMenu
                        label={`More for ${chip.name}`}
                        variant="invisible"
                        items={[{ label: 'Remove…', danger: true, onSelect: remove }]}
                      />
                    ) : null}
                  </li>
                )
              }),
              ...g.hidden.map((h) => (
                <li key={`hidden:${g.key}:${h.type}`}>
                  <ResourceChip
                    size="sm"
                    kind={hiddenKind(h.type, g.key)}
                    name={h.label}
                    state="pending"
                    stateLabel={
                      recipient
                        ? `Shared with ${owner}, not with you. Ask ${owner} or an admin for access.`
                        : 'Not shared with you. Ask an admin for access.'
                    }
                  />
                </li>
              )),
            ]
          })}
        </ul>
      ) : null}
      {missing > 0 ? (
        <span
          className="agent-panel-about__state"
          title={
            recipient
              ? 'They were deleted, so the agent can’t use them.'
              : 'They were deleted. Add other data with Add above.'
          }
        >
          {`${pluralize(missing, 'attached item')} no longer available`}
        </span>
      ) : null}
      {note ? (
        <span className="agent-panel-about__state agent-panel-about__state--note">{note}</span>
      ) : null}
    </div>
  )
}
