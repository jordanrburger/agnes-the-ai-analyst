import { Button } from '@keboola/design'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink } from '../../patterns/AppLink'
import { SidePanel } from '../../patterns/SidePanel'
import { ListRow } from '../../patterns/ListRow'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { TEXT_LINK } from '../../patterns/textLink'
import { FlagAgentMark } from '../notifications/panels/FlagAgentMark'
import { FlagTag } from '../notifications/panels/FlagTag'
import {
  firstSentence,
  flagAction,
  flagSeverity,
  reportName,
  type AgentFlag,
} from '../notifications/panels/agentFlagModel'
import type { DayItem } from './dayModel'
import { companyCount, type AgentFlagsGroup, type FlagGroup } from './flagGroups'
import { FlagsTip } from './FlagsTip'
import { TellSomeone } from './TellSomeone'
import {
  chaseMessage,
  ownerOf,
  useAppProgress,
  type AppProgress,
  type AppProgressOwner,
} from './useAppProgress'

type InboxDay = Extract<DayItem, { kind: 'inbox' }>
type Progress = AppProgress

/** Company rows a close card shows before "N more". */
export const GROUP_ROWS = 4

const STATES = ['done', 'ready', 'open', 'blocked'] as const
const STATE_WORD: Record<(typeof STATES)[number], string> = {
  done: 'Done',
  ready: 'Ready',
  open: 'To decide',
  blocked: 'Blocked',
}

function segments(progress: Progress, total: number) {
  let x = 0
  return STATES.filter((state) => progress.counts[state] > 0).map((state) => {
    const width = (progress.counts[state] / total) * 100
    const segment = { state, x, width }
    x += width
    return segment
  })
}

function ProgressBar({ progress }: { progress: Progress }) {
  const total = Math.max(progress.total, 1)
  return (
    <div className="flag-card__progress">
      <svg
        className="flag-card__bar"
        role="img"
        aria-label={progressSummary(progress)}
        viewBox="0 0 100 4"
        preserveAspectRatio="none"
      >
        {segments(progress, total).map(({ state, x, width }) => (
          <rect key={state} data-state={state} x={x} y={0} width={width} height={4} />
        ))}
      </svg>
      <ul className="flag-card__legend" aria-hidden>
        {STATES.filter((state) => progress.counts[state] > 0).map((state) => (
          <li key={state} data-state={state}>
            {progress.labels[state] ?? STATE_WORD[state]} {formatNumber(progress.counts[state])}
          </li>
        ))}
      </ul>
    </div>
  )
}

const progressSummary = (progress: Progress) =>
  `${progress.total} ${progress.unit || 'in all'}: ` +
  STATES.map(
    (state) => `${progress.labels[state] ?? STATE_WORD[state]} ${progress.counts[state]}`,
  ).join(', ')

function CloseRow({
  day,
  flag,
  owner,
  onOpen,
  onChase,
}: {
  day: InboxDay
  flag: AgentFlag
  owner: AppProgressOwner | null
  onOpen: (day: InboxDay) => void
  onChase: (flag: AgentFlag, owner: AppProgressOwner) => void
}) {
  const action = flagAction(flag)
  const company = flag.entity_label ?? flag.entity ?? ''
  // A close flag that's neither a blocker nor a decision (rule 7) carries no tag.
  const severity = flagSeverity(flag)
  // The line under the title says what state it's in and who answers for it; the reason is one click away.
  const note = owner ? `Owner: ${owner.name}` : firstSentence(flag.body)
  return (
    <li className="flag-card__row">
      <ListRow
        size="large"
        aria-haspopup="dialog"
        onClick={() => onOpen(day)}
        title={
          company ? (
            <>
              <strong>{company}</strong>
              {` · ${flag.title}`}
            </>
          ) : (
            flag.title
          )
        }
        sub={
          <>
            {severity ? (
              <>
                <FlagTag severity={severity} />
                <span className="tw:sr-only">. </span>
              </>
            ) : null}
            {note}
          </>
        }
        action={
          <span className="flag-card__actions">
            {owner && severity === 'blocks' ? (
              <Button variant="secondary" size="small" onClick={() => onChase(flag, owner)}>
                {`Chase ${owner.name.split(' ')[0] ?? owner.name}`}
              </Button>
            ) : null}
            {action && (
              <Button variant="secondary" size="small" asChild>
                <AppLink href={action.href} aria-label={`${action.label}: ${company}`}>
                  {action.label}
                </AppLink>
              </Button>
            )}
          </span>
        }
      />
    </li>
  )
}

export function CloseCard({
  api,
  group,
  onOpen,
}: {
  api: ApiClient
  group: FlagGroup
  onOpen: (day: InboxDay) => void
}) {
  const progress = useAppProgress(api, group.app, group.report, group.period).data ?? null
  const [chasing, setChasing] = useState<{ flag: AgentFlag; owner: AppProgressOwner } | null>(null)
  const flagOf = (day: InboxDay) => group.flags.find((flag) => flag.id === day.item.target_id)
  // Every count on the card is in companies; how many findings a company has goes on its row.
  const blocked = progress ? progress.counts.blocked : group.blockers
  // One source per card: the app's numbers when it reports them, otherwise the flags'.
  const toDecide = progress
    ? progress.counts.open
    : companyCount(group.flags.filter((flag) => flagSeverity(flag) === 'decide'))
  const shown = group.items.slice(0, GROUP_ROWS)
  const more = group.items.length - shown.length
  return (
    <section className="flag-card" aria-label={group.heading}>
      <div className="flag-card__head">
        <div className="flag-card__heading">
          <h3 className="flag-card__title">{group.heading}</h3>
          {progress && (
            <span className="flag-card__meta">
              {`${formatNumber(progress.counts.done)} of ${formatNumber(progress.total)} ${progress.unit || 'in all'} ${(progress.labels.done ?? 'done').toLowerCase()}`}
            </span>
          )}
          {/* With the app's progress the legend under the bar carries these counts. */}
          {!progress && blocked > 0 && (
            <span className="flag-card__pill" data-tone="danger">
              {`${formatNumber(blocked)} blocked`}
            </span>
          )}
          {!progress && toDecide > 0 && (
            <span className="flag-card__meta">{`${formatNumber(toDecide)} to decide`}</span>
          )}
        </div>
        {group.href && (
          <AppLink href={group.href} className={TEXT_LINK}>
            {group.hrefLabel}
          </AppLink>
        )}
      </div>
      {progress && <ProgressBar progress={progress} />}
      <ul className="flag-card__rows" aria-label={`${group.heading}: what needs you`}>
        {shown.map((day) => {
          const flag = flagOf(day)
          return flag ? (
            <CloseRow
              key={day.id}
              day={day}
              flag={flag}
              owner={ownerOf(progress, flag.entity)}
              onOpen={onOpen}
              onChase={(f, owner) => setChasing({ flag: f, owner })}
            />
          ) : null
        })}
      </ul>
      {more > 0 && (
        <div className="flag-card__foot">
          <span>{`${formatNumber(more)} more in the Inbox`}</span>
          <Button variant="secondary" size="small" asChild>
            <AppLink href="/inbox">Open Inbox</AppLink>
          </Button>
        </div>
      )}
      <SidePanel
        open={!!chasing}
        onOpenChange={(next) => !next && setChasing(null)}
        title={chasing ? `Chase ${chasing.owner.name}` : ''}
        subtitle={
          chasing ? `${chasing.flag.entity_label ?? ''} · ${chasing.flag.title}` : undefined
        }
      >
        {chasing && (
          <div className="tw:pt-4">
            <TellSomeone
              key={chasing.flag.id}
              name={chasing.flag.title}
              to={chasing.owner.email ?? chasing.owner.name}
              whoHint="Their email or Slack name"
              message={chaseMessage(
                chasing.owner,
                chasing.flag.entity_label ?? chasing.flag.entity ?? 'This company',
                chasing.flag.title,
                firstSentence(chasing.flag.body, 400),
              )}
              about={`agent flag ${chasing.flag.id}`}
              onCancel={() => setChasing(null)}
            />
          </div>
        )}
      </SidePanel>
    </section>
  )
}

function agentFlagWhere(flag: AgentFlag): string {
  const report = reportName(flag)
  const place = report && flag.line ? `${report} › ${flag.line}` : (report ?? flag.line ?? '')
  return [place, flag.entity_label ?? flag.entity, flag.agent.name].filter(Boolean).join(' · ')
}

export function AgentFlagsCard({
  agents,
  onOpen,
}: {
  agents: AgentFlagsGroup
  onOpen: (day: InboxDay) => void
}) {
  return (
    <section className="flag-card" aria-label="From your agents">
      <div className="flag-card__head">
        <div className="flag-card__heading">
          <h3 className="flag-card__title">From your agents</h3>
          <span className="flag-card__meta">{pluralize(agents.items.length, 'flag')}</span>
        </div>
      </div>
      <FlagsTip />
      <ul className="flag-card__rows" aria-label="Flags from your agents">
        {agents.items.slice(0, GROUP_ROWS).map((day, index) => {
          const flag = agents.flags[index]
          if (!flag) return null
          const action = flagAction(flag)
          return (
            <li key={day.id} className="flag-card__row">
              <ListRow
                size="large"
                aria-haspopup="dialog"
                onClick={() => onOpen(day)}
                mark={<FlagAgentMark agent={flag.agent} />}
                title={flag.title}
                sub={agentFlagWhere(flag)}
                action={
                  action ? (
                    <Button variant="secondary" size="small" asChild>
                      <AppLink href={action.href} aria-label={`Show: ${flag.title}`}>
                        Show
                      </AppLink>
                    </Button>
                  ) : undefined
                }
              />
            </li>
          )
        })}
      </ul>
      {agents.items.length > GROUP_ROWS && (
        <div className="flag-card__foot">
          <span>{`${formatNumber(agents.items.length - GROUP_ROWS)} more in the Inbox`}</span>
          <Button variant="secondary" size="small" asChild>
            <AppLink href="/inbox">Open Inbox</AppLink>
          </Button>
        </div>
      )}
    </section>
  )
}
