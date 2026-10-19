import { ResourceChip } from '../../patterns/ResourceChip'
import { SHARING_DECLINED, SHARING_LABEL, SHARING_PENDING } from '../../patterns/sharing'
import { isRecipient, type AgentIndexRow } from './model'

export const ADMIN_ADDED_WORDS = 'Added by an admin'

export interface AgentAccessFacts {
  recipient: boolean
  everyone: boolean
  groups: string[]
  pending: string[]
  declined: string[]
  declinedWhy: Record<string, string>
}

export function agentAccess(agent: AgentIndexRow): AgentAccessFacts {
  const recipient = isRecipient(agent)
  return {
    recipient,
    everyone: recipient
      ? agent.ownership.via_everyone
      : Boolean(agent.sharing && ['everyone', 'workspace'].includes(agent.sharing.visibility)),
    groups: (recipient ? agent.ownership.via_groups : (agent.sharing?.groups ?? [])).filter(
      Boolean,
    ),
    pending: recipient ? [] : (agent.sharing?.pending ?? []).filter(Boolean),
    declined: recipient ? [] : (agent.sharing?.rejected ?? []).filter(Boolean),
    declinedWhy: recipient ? {} : (agent.sharing?.rejected_notes ?? {}),
  }
}

function GroupChips({ label, groups }: { label: string; groups: string[] }) {
  return (
    <ul className="agent-detail__chips" aria-label={label}>
      {groups.map((group) => (
        <li key={group}>
          <ResourceChip kind="group" name={group} size="sm" neutral />
        </li>
      ))}
    </ul>
  )
}

export function AgentAccess({
  agent,
  adminAdded = [],
}: {
  agent: AgentIndexRow
  adminAdded?: string[]
}) {
  const { recipient, everyone, groups, pending, declined, declinedWhy } = agentAccess(agent)
  if (recipient)
    return (
      <div className="agent-detail__access">
        <span>{everyone ? 'Shared with everyone' : 'Shared with you via'}</span>
        {everyone ? null : groups.length > 0 ? (
          <GroupChips label="Groups" groups={groups} />
        ) : (
          <span>a direct share</span>
        )}
      </div>
    )
  const locked = new Set(adminAdded)
  const own = groups.filter((g) => !locked.has(g))
  const added = everyone ? [] : groups.filter((g) => locked.has(g))
  return (
    <>
      <div className="agent-detail__access">
        {everyone ? (
          <span>{SHARING_LABEL.everyone}</span>
        ) : own.length > 0 ? (
          <GroupChips label="Groups" groups={own} />
        ) : added.length > 0 ? null : (
          <span>{SHARING_LABEL.private}</span>
        )}
        {everyone && locked.has('Everyone') ? (
          <span className="agent-detail__aside">{ADMIN_ADDED_WORDS}</span>
        ) : null}
      </div>
      {added.length > 0 ? (
        <div className="agent-detail__access agent-detail__access--pending">
          <span className="agent-detail__aside">{ADMIN_ADDED_WORDS}</span>
          <GroupChips label={ADMIN_ADDED_WORDS} groups={added} />
        </div>
      ) : null}
      {pending.length > 0 ? (
        <div className="agent-detail__access agent-detail__access--pending">
          <span className="agent-detail__aside">{SHARING_PENDING}</span>
          <ul className="agent-detail__chips" aria-label={SHARING_PENDING}>
            {pending.map((group) => (
              <li key={group}>
                <ResourceChip
                  kind="group"
                  name={group}
                  size="sm"
                  state="pending"
                  stateLabel={SHARING_PENDING}
                />
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {declined.length > 0 ? (
        <div className="agent-detail__access agent-detail__access--pending">
          <span className="agent-detail__aside">{SHARING_DECLINED}</span>
          <ul className="agent-detail__chips" aria-label={SHARING_DECLINED}>
            {declined.map((group) => (
              <li key={group}>
                <ResourceChip
                  kind="group"
                  name={group}
                  size="sm"
                  state="warning"
                  stateLabel={SHARING_DECLINED}
                />
              </li>
            ))}
          </ul>
          {declined
            .filter((group) => declinedWhy[group])
            .map((group) => (
              <span key={group} className="agent-detail__aside">
                {declined.length > 1 ? `${group}: ` : ''}“{declinedWhy[group]}”
              </span>
            ))}
        </div>
      ) : null}
    </>
  )
}
