import { retryWhileServerIsAway } from '../../api/queryClient'
import { useQuery } from '@tanstack/react-query'
import { Button, ButtonInline } from '@keboola/design'
import { AppLink, ReadMore } from '../../patterns'
import { ResourceChip } from '../../patterns/ResourceChip'
import { ReachChips } from './ReachChips'
import { SHARING_DECLINED, SHARING_LABEL, SHARING_PENDING } from '../../patterns/sharing'
import type { AgentReach, AgentsListApi } from '../agents-list/api'
import { ADMIN_ADDED_WORDS, agentAccess } from '../agents-list/AgentAccess'
import { reachGroups } from '../agents-list/AgentDetail'
import { Ledger, LedgerRow, SectionHead } from '../agents-list/agentParts'
import { builderHref, isRecipient, type AgentIndexRow } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import { cadenceWords } from '../agent-schedules/cadence'
import { conversationApi } from './api'
import { agentReachQuery } from '../agents-list/agentQueries'
import { PlaceAbout, peopleAvailable } from '../agent-panel/PlaceAbout'

export const PRIVATE_CONVERSATIONS = 'Conversations stay private to each person.'

const lower = (words: string) => words.charAt(0).toLowerCase() + words.slice(1)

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
  connectionMarks = false,
}: {
  agent: AgentIndexRow
  client: AgentsListApi
  schedules: ScheduleRow[]
  onManageSchedules?: () => void
  connectionMarks?: boolean
}) {
  const recipient = isRecipient(agent)
  const owner = agent.ownership.owner_name || 'its owner'
  const reach = useQuery<AgentReach>({
    ...agentReachQuery(agent.id, () => client.reach(agent.id)),
    retry: retryWhileServerIsAway,
  })
  const instructions = useQuery({
    queryKey: ['agent-instructions', agent.id],
    queryFn: () => conversationApi.instructions(agent.id),
    retry: retryWhileServerIsAway,
  })
  const canShare = !recipient && agent.mine && agent.ownership.kind === 'mine' && !agent.is_default
  const shared = (agent.sharing?.groups ?? []).filter(Boolean)
  const adminAdded = useQuery<string[]>({
    queryKey: ['agent-admin-added', agent.id, shared.join('\n')],
    queryFn: () => client.adminAddedGroups(agent.id),
    enabled: canShare && shared.length > 0,
    retry: retryWhileServerIsAway,
  })
  const areas = reach.data?.areas ?? []
  const everywhere = areas.length > 0 && areas.every((a) => a.open_ended)
  const groups = reachGroups(areas, everywhere)
  const missing = reach.data?.missing ?? 0
  const canEdit = !recipient && agent.editable && !agent.is_default
  const access = agentAccess(agent)
  const sharedAtAll = recipient || access.everyone || access.groups.length > 0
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
            <ReachChips
              groups={groups}
              missing={missing}
              recipient={recipient}
              owner={owner}
              connectionMarks={connectionMarks}
            />
          </LedgerRow>
        ) : null}
        {agent.is_default ? null : (
          <LedgerRow label="Sharing" text>
            <Sharing agent={agent} adminAdded={adminAdded.data} />
          </LedgerRow>
        )}
      </Ledger>
      {peopleAvailable() && !agent.is_default ? (
        <PlaceAbout
          agentId={agent.id}
          canEdit={!recipient && agent.mine && agent.ownership.kind === 'mine'}
        />
      ) : null}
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
