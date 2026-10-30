import { useQuery } from '@tanstack/react-query'
import { Button, ButtonInline } from '@keboola/design'
import { AppLink, ReadMore } from '../../patterns'
import { ResourceChip } from '../../patterns/ResourceChip'
import { SHARING_DECLINED, SHARING_LABEL, SHARING_PENDING } from '../../patterns/sharing'
import type { AgentReach, AgentsListApi } from '../agents-list/api'
import { ADMIN_ADDED_WORDS, agentAccess } from '../agents-list/AgentAccess'
import { hiddenKind, reachChip, reachGroups } from '../agents-list/AgentDetail'
import { Ledger, LedgerRow, SectionHead } from '../agents-list/agentParts'
import { builderHref, isRecipient, type AgentIndexRow } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import { cadenceWords } from '../agent-schedules/cadence'
import { conversationApi } from './api'

const CHIPS = 8
export const PRIVATE_CONVERSATIONS = 'Conversations stay private to each person.'

type ReachItem = ReturnType<typeof reachGroups>[number]['items'][number]

const lower = (words: string) => words.charAt(0).toLowerCase() + words.slice(1)

function itemTrouble(item: ReachItem, owner: string | null): string | null {
  if (item.state === 'expired') return 'sign-in expired'
  if (item.state === 'not_connected') return 'not connected'
  if (
    owner &&
    item.acts_as_owner &&
    (item.owner_state === 'expired' || item.owner_state === 'not_connected')
  )
    return `not connected for ${owner}`
  return null
}

function GroupChip({ name }: { name: string }) {
  return <ResourceChip kind="group" name={name} title={name} size="sm" neutral />
}

function Chips({ label, groups }: { label: string; groups: string[] }) {
  return (
    <ul className="agent-detail__chips" aria-label={label}>
      {groups.map((group) => (
        <li key={group}>
          <GroupChip name={group} />
        </li>
      ))}
    </ul>
  )
}

function Sharing({ agent, adminAdded = [] }: { agent: AgentIndexRow; adminAdded?: string[] }) {
  const { recipient, everyone, groups, pending, declined, declinedWhy } = agentAccess(agent)
  if (recipient)
    return everyone ? (
      <span>Shared with everyone</span>
    ) : (
      <div className="agent-panel-about__line">
        <span>Shared with you via</span>
        {groups.length > 0 ? <Chips label="Groups" groups={groups} /> : <span>a direct share</span>}
      </div>
    )
  const locked = new Set(adminAdded)
  const own = groups.filter((g) => !locked.has(g))
  const added = everyone ? [] : groups.filter((g) => locked.has(g))
  const nothing = !everyone && own.length === 0 && added.length === 0
  return (
    <div className="agent-panel-about__stack">
      {everyone ? (
        <div className="agent-panel-about__line">
          <span>{SHARING_LABEL.everyone}</span>
          {locked.has('Everyone') ? (
            <span className="agent-panel-about__state">· {lower(ADMIN_ADDED_WORDS)}</span>
          ) : null}
        </div>
      ) : own.length > 0 ? (
        <Chips label="Groups" groups={own} />
      ) : nothing && pending.length === 0 && declined.length === 0 ? (
        <span>{SHARING_LABEL.private}</span>
      ) : null}
      {added.length > 0 ? (
        <div className="agent-panel-about__line">
          <Chips label={ADMIN_ADDED_WORDS} groups={added} />
          <span className="agent-panel-about__state">· {lower(ADMIN_ADDED_WORDS)}</span>
        </div>
      ) : null}
      {pending.map((group) => (
        <div key={group} className="agent-panel-about__line" aria-label={SHARING_PENDING}>
          <GroupChip name={group} />
          <span className="agent-panel-about__state">· {lower(SHARING_PENDING)}</span>
        </div>
      ))}
      {declined.map((group) => (
        <div key={group} className="agent-panel-about__declined">
          <div className="agent-panel-about__line" aria-label={SHARING_DECLINED}>
            <GroupChip name={group} />
            <span className="agent-panel-about__state">· {lower(SHARING_DECLINED)}</span>
          </div>
          {declinedWhy[group] ? (
            <p className="agent-panel-about__reason" title={declinedWhy[group]}>
              “{declinedWhy[group]}”
            </p>
          ) : null}
        </div>
      ))}
    </div>
  )
}

export function AboutTab({
  agent,
  client,
  schedules,
  onManageSchedules,
}: {
  agent: AgentIndexRow
  client: AgentsListApi
  schedules: ScheduleRow[]
  onManageSchedules?: () => void
}) {
  const recipient = isRecipient(agent)
  const owner = agent.ownership.owner_name || 'its owner'
  const reach = useQuery<AgentReach>({
    queryKey: ['agent-reach', agent.id],
    queryFn: () => client.reach(agent.id),
    retry: false,
  })
  const instructions = useQuery({
    queryKey: ['agent-instructions', agent.id],
    queryFn: () => conversationApi.instructions(agent.id),
    retry: false,
  })
  const canShare = !recipient && agent.mine && agent.ownership.kind === 'mine' && !agent.is_default
  const shared = (agent.sharing?.groups ?? []).filter(Boolean)
  const adminAdded = useQuery<string[]>({
    queryKey: ['agent-admin-added', agent.id, shared.join('\n')],
    queryFn: () => client.adminAddedGroups(agent.id),
    enabled: canShare && shared.length > 0,
    retry: false,
  })
  const areas = reach.data?.areas ?? []
  const everywhere = areas.length > 0 && areas.every((a) => a.open_ended)
  const groups = reachGroups(areas, everywhere)
  const missing = reach.data?.missing ?? 0
  const canEdit = !recipient && agent.editable && !agent.is_default
  const access = agentAccess(agent)
  const sharedAtAll = recipient || access.everyone || access.groups.length > 0
  const actsAs = recipient ? owner : null
  return (
    <div className="agent-panel-about">
      {agent.role ? <p className="agent-panel-about__lead">{agent.role}</p> : null}
      {instructions.data ? (
        <section aria-label="Instructions">
          <SectionHead label="Instructions" />
          <ReadMore lines={4}>
            <span className="agent-panel-about__instructions">{instructions.data}</span>
          </ReadMore>
        </section>
      ) : null}
      <Ledger>
        <LedgerRow label="Owner" text>
          {recipient ? owner : agent.personal_agent ? 'You · your personal agent' : 'You'}
        </LedgerRow>
        {recipient ? null : (
          <LedgerRow label="Schedules" text>
            {schedules.length > 0 ? (
              <ul className="agent-panel-about__schedules">
                {schedules.map((s) => (
                  <li key={s.id} title={s.name}>
                    {cadenceWords(s.schedule_label, s.schedule, s.next_run_at, s.timezone)}
                    {s.enabled ? null : <span className="agent-panel-about__state"> · paused</span>}
                  </li>
                ))}
              </ul>
            ) : (
              <span className="agent-panel-about__state">None</span>
            )}
            {canEdit && onManageSchedules ? (
              <>
                {schedules.length > 0 ? null : (
                  <span aria-hidden className="agent-panel-about__state">
                    {' · '}
                  </span>
                )}
                <ButtonInline variant="link-reverse" onClick={onManageSchedules}>
                  Manage
                </ButtonInline>
              </>
            ) : null}
          </LedgerRow>
        )}
        {groups.length > 0 || missing > 0 ? (
          <LedgerRow label="Works with" text>
            <div className="agent-panel-about__stack">
              {groups.length > 0 ? (
                <ul className="agent-detail__chips">
                  {groups.flatMap((g) => [
                    ...g.items.slice(0, CHIPS).map((item) => {
                      const trouble = itemTrouble(item, actsAs)
                      return (
                        <li
                          key={`${item.type}:${item.id ?? item.name}`}
                          className="agent-panel-about__line"
                        >
                          <ResourceChip size="sm" neutral {...reachChip(item, actsAs)} />
                          {trouble ? (
                            <span className="agent-panel-about__trouble">· {trouble}</span>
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
                  ])}
                </ul>
              ) : null}
              {missing > 0 ? (
                <span
                  className="agent-panel-about__state"
                  title={
                    recipient
                      ? 'They were deleted, so the agent can’t use them.'
                      : 'They were deleted. Choose other data in Edit agent.'
                  }
                >
                  {missing === 1
                    ? '1 attached item no longer available'
                    : `${missing} attached items no longer available`}
                </span>
              ) : null}
            </div>
          </LedgerRow>
        ) : null}
        {agent.is_default ? null : (
          <LedgerRow label="Sharing" text>
            <Sharing agent={agent} adminAdded={adminAdded.data} />
          </LedgerRow>
        )}
      </Ledger>
      {sharedAtAll || canEdit ? (
        <div className="agent-panel-about__end">
          {sharedAtAll ? <p className="agent-panel__quiet">{PRIVATE_CONVERSATIONS}</p> : null}
          {canEdit ? (
            <Button variant="secondary" size="small" asChild>
              <AppLink href={builderHref(agent)}>Edit agent</AppLink>
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
