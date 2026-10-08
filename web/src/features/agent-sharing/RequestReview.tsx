import { Badge, Button, ButtonInline } from '@keboola/design'
import type { UseQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { FactList, Note, SidePanel, StateView } from '../../patterns'
import { History, Section, ShareLine, reachSummary } from '../admin-agents/AgentPanel'
import { firstName, ownerLabel, type PendingActions } from '../admin-agents/PendingBlock'
import type { AgentShareHistory, SharePreview, SharePreviewItem } from '../admin-agents/types'
import { formatDay } from '../admin-agents/format'
import { STALE_CLASS } from './RequestList'
import {
  ageText,
  askerName,
  audienceName,
  isStale,
  ownerIsGone,
  peopleCount,
  peopleIn,
  requestChips,
  waitingMs,
  type ShareRequest,
} from './requests'

export interface RequestReviewProps {
  /** The request under review; the panel is closed when null. */
  item: ShareRequest | null
  /** The agent's other waiting requests. */
  others: ShareRequest[]
  /** What the requested group would get; idle while nothing is open. */
  preview: UseQueryResult<SharePreview>
  history: UseQueryResult<AgentShareHistory>
  actions: PendingActions
  onSwitch: (item: ShareRequest) => void
  onClose: () => void
  /** Decision dialogs: rendered inside the panel so they stack above it. */
  dialogs: ReactNode
}

type Area = SharePreview['everything_areas'][number]
const AREAS: readonly Area[] = ['data', 'skills', 'connections', 'memory']

const TYPE_LABEL: Record<SharePreviewItem['type'], string> = {
  data_package: 'Data package',
  collection: 'Collection',
  table: 'Table',
  memory_domain: 'Memory',
  skill: 'Skill',
  connection: 'Connection',
}

const OWNER_STATE_LABEL: Record<string, string> = {
  active: 'active',
  deactivated: 'deactivated',
  missing: 'account removed',
  system: 'system account',
}

interface Chip {
  label: string
  color: 'red' | 'amber-inverse' | 'gray-inverse' | 'blue-inverse'
}

/** The things to weigh before deciding, as chips. From the preview once it is
    there; until then (or if it fails) from what the inventory already knows. */
function flagChips(item: ShareRequest, preview: SharePreview | undefined): Chip[] {
  const owner = firstName(item.row.owner_name)
  const target = audienceName(item.request)
  if (!preview) {
    const chips = requestChips(item.row, item.request)
    return [
      ...chips.risk.map((label) => ({ label, color: 'red' as const })),
      ...chips.caution.map((label) => ({ label, color: 'amber-inverse' as const })),
    ]
  }
  const labels: Record<string, Chip> = {
    everyone: { label: 'Everyone', color: 'red' },
    all_data: { label: `All of ${owner}’s data`, color: 'red' },
    all_connections: { label: `All of ${owner}’s connections`, color: 'red' },
    acts_as_owner: { label: `Acts as ${owner}`, color: 'red' },
    can_change_data: { label: 'Can change data', color: 'red' },
    draft: { label: 'Draft', color: 'amber-inverse' },
    owner_deactivated: { label: 'Owner deactivated', color: 'red' },
    new_for_group: { label: `New for ${target}`, color: 'blue-inverse' },
  }
  return preview.flags.flatMap((flag) => labels[flag] ?? [])
}

function FlagStrip({ chips }: { chips: Chip[] }) {
  if (chips.length === 0) return null
  return (
    <div className="tw:flex tw:flex-wrap tw:gap-1" data-testid="review-flags">
      {chips.map((c) => (
        <Badge key={c.label} variant="pill" color={c.color}>
          {c.label}
        </Badge>
      ))}
    </div>
  )
}

function ItemRow({
  item,
  target,
  owner,
}: {
  item: SharePreviewItem
  target: string
  owner: string
}) {
  const pills: Chip[] = []
  if (item.group_has === true)
    pills.push({
      label: `${target} ${item.type === 'connection' ? 'can already use' : 'already has'} this`,
      color: 'gray-inverse',
    })
  if (item.group_has === false) pills.push({ label: `New for ${target}`, color: 'blue-inverse' })
  if (item.acts_as_owner) pills.push({ label: `Acts as ${owner}`, color: 'red' })
  if (item.can_change_data) pills.push({ label: 'Can change data', color: 'red' })
  return (
    <li className="tw:flex tw:items-start tw:justify-between tw:gap-3" data-testid="share-item">
      <div className="tw:flex tw:min-w-0 tw:flex-col">
        <small className="tw:uppercase tw:tracking-wide tw:text-muted-foreground">
          {TYPE_LABEL[item.type]}
        </small>
        {item.href ? (
          <a className="tw:font-medium" href={item.href}>
            {item.name}
          </a>
        ) : (
          <span className="tw:font-medium">{item.name}</span>
        )}
        {item.detail && <small className="tw:text-muted-foreground">{item.detail}</small>}
      </div>
      {pills.length > 0 && (
        <div className="tw:flex tw:shrink-0 tw:flex-wrap tw:justify-end tw:gap-1">
          {pills.map((p) => (
            <Badge key={p.label} variant="pill" color={p.color}>
              {p.label}
            </Badge>
          ))}
        </div>
      )}
    </li>
  )
}

function Preview({ item, query }: { item: ShareRequest; query: UseQueryResult<SharePreview> }) {
  const target = audienceName(item.request)
  const owner = item.row.owner_name ? firstName(item.row.owner_name) : 'the owner'
  const title = `What ${item.request.is_everyone ? 'everyone' : target} would get`
  let body: ReactNode
  if (query.isPending) {
    body = <StateView state="loading" message="Loading what it can use…" />
  } else if (query.isError) {
    // Today's name lists: less to go on, but never a blank panel.
    body = (
      <>
        <div>{reachSummary(item.row)}</div>
        <small className="tw:text-muted-foreground">
          The details couldn’t be loaded, so this is the short version.
        </small>
      </>
    )
  } else {
    const preview = query.data
    const open = new Set<string>(preview.everything_areas)
    const unresolved = new Set<string>(preview.unresolved_areas)
    const blocks = AREAS.map((area) => ({
      area,
      rows: preview.items.filter((i) => i.area === area),
    })).filter(({ area, rows }) => rows.length > 0 || open.has(area) || unresolved.has(area))
    const extras = (
      <>
        {preview.owner_only_connections.length > 0 && (
          <small className="tw:text-muted-foreground">
            {preview.owner_only_connections.join(', ')} can only be used by {owner}, so{' '}
            {preview.owner_only_connections.length === 1 ? 'it isn’t' : 'they aren’t'} included.
          </small>
        )}
        {preview.other_access.length > 0 && (
          <small className="tw:text-muted-foreground">
            It can also use {owner === 'the owner' ? 'the owner’s' : `${owner}’s`} access to{' '}
            {preview.other_access.join(', ')}.
          </small>
        )}
      </>
    )
    body =
      blocks.length === 0 ? (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <div>Nothing attached, so it reaches nothing.</div>
          {extras}
        </div>
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-4">
          {blocks.map(({ area, rows }) => (
            <div key={area} className="tw:flex tw:flex-col tw:gap-2" data-testid={`area-${area}`}>
              {open.has(area) && (
                <small className="tw:text-muted-foreground">
                  All of {owner}’s {area}, as of today. This grows whenever {owner} gets more
                  access.
                </small>
              )}
              {unresolved.has(area) && (
                <small className="tw:text-muted-foreground">The {area} couldn’t be listed.</small>
              )}
              {rows.length > 0 && (
                <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-3 tw:p-0">
                  {rows.map((row) => (
                    <ItemRow
                      key={`${row.type}:${row.id}`}
                      item={row}
                      target={target}
                      owner={owner}
                    />
                  ))}
                </ul>
              )}
              {(preview.truncated[area] ?? 0) > 0 && (
                <small className="tw:text-muted-foreground">
                  and {preview.truncated[area]} more
                </small>
              )}
            </div>
          ))}
          {extras}
        </div>
      )
  }
  return (
    <section className="tw:flex tw:flex-col tw:gap-2">
      <div className="tw:flex tw:flex-wrap tw:items-baseline tw:gap-x-2">
        <h3 className="tw:m-0 tw:text-sm tw:font-semibold">{title}</h3>
        <small className="tw:text-muted-foreground">
          through {item.row.owner_name ? `${owner}’s` : 'the owner’s'} access
        </small>
      </div>
      {body}
    </section>
  )
}

/** The most recent decline with a reason, for any group: context before
    approving something an admin already turned down once. */
function PastDeclines({ history }: { history: UseQueryResult<AgentShareHistory> }) {
  const declined = (history.data?.events ?? [])
    .filter((e) => e.kind === 'declined' && e.note)
    .sort((a, b) => (b.at ?? '').localeCompare(a.at ?? ''))
  const [latest, ...rest] = declined
  if (!latest) return null
  const day = formatDay(latest.at)
  return (
    <Note tone="neutral">
      <span className="tw:text-muted-foreground">
        Declined for {latest.is_everyone ? 'everyone' : latest.group}
        {day ? ` on ${day}` : ''}: “{latest.note}”
        {rest.length > 0 ? ` and ${rest.length} more` : ''}
      </span>
    </Note>
  )
}

function Disclosure({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="tw:flex tw:flex-col tw:gap-2">
      <summary className="tw:cursor-pointer tw:text-sm tw:font-semibold">{title}</summary>
      <div className="tw:mt-2">{children}</div>
    </details>
  )
}

/** The review of one share request: what the group would be able to use, then
    the decision in a footer that stays put. */
export function RequestReview({
  item,
  others,
  preview,
  history,
  actions,
  onSwitch,
  onClose,
  dialogs,
}: RequestReviewProps) {
  const now = Date.now()
  const target = item ? audienceName(item.request) : ''
  const owner = item ? firstName(item.row.owner_name) : ''
  const who = item?.row.owner_name ? owner : 'The owner'
  const gone = item ? ownerIsGone(item.row) : false
  return (
    <SidePanel
      open={item !== null}
      onOpenChange={(open) => !open && onClose()}
      title={
        item ? `Let ${item.request.is_everyone ? 'everyone' : target} use “${item.row.name}”?` : ''
      }
      subtitle={
        item
          ? [
              `Asked by ${askerName(item.row, item.request)}`,
              `waiting ${ageText(waitingMs(item.request, now))}`,
              peopleIn(item.request),
            ].join(' · ')
          : undefined
      }
      footer={
        item && (
          <div className="tw:flex tw:w-full tw:flex-wrap tw:items-center tw:justify-between tw:gap-3">
            <small className="tw:text-muted-foreground">
              {gone
                ? 'Decline it, or leave it waiting until someone takes over the agent.'
                : `${who} gets a notification either way.`}
            </small>
            <div className="tw:flex tw:flex-wrap tw:gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={actions.busy}
                onClick={() => actions.onDecline(item.row, item.request)}
              >
                Decline…
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={actions.busy || gone}
                onClick={() => actions.onApprove(item.row, item.request, preview.data)}
              >
                {item.request.is_everyone ? 'Approve for everyone' : `Approve for ${target}`}
              </Button>
            </div>
          </div>
        )
      }
    >
      {item && (
        <div className="tw:flex tw:flex-col tw:gap-6 tw:py-4">
          <FlagStrip chips={flagChips(item, preview.data)} />
          <PastDeclines history={history} />
          {gone && (
            <Note tone="warn">
              {item.row.owner_state === 'missing'
                ? 'The owner’s account no longer exists.'
                : `${ownerLabel(item.row)}’s account is deactivated.`}{' '}
              The agent can’t answer anyone until it has a new owner.
            </Note>
          )}
          <Preview item={item} query={preview} />
          <Section title="About the agent">
            <FactList
              facts={[
                { label: 'Role', value: item.row.role || 'No role yet' },
                { label: 'Status', value: item.row.status === 'ready' ? 'Ready' : 'Draft' },
                {
                  label: 'Owner',
                  value: [ownerLabel(item.row), OWNER_STATE_LABEL[item.row.owner_state]]
                    .filter(Boolean)
                    .join(' · '),
                  tone: gone ? 'warn' : undefined,
                },
              ]}
            />
          </Section>
          {others.length > 0 && (
            <Section title="Also waiting for this agent">
              <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
                {others.map((o) => {
                  const ms = waitingMs(o.request, now)
                  return (
                    <li key={o.request.request_id}>
                      <ButtonInline type="button" onClick={() => onSwitch(o)}>
                        {[audienceName(o.request), peopleCount(o.request)]
                          .filter(Boolean)
                          .join(' · ')}
                      </ButtonInline>{' '}
                      <small className={isStale(ms) ? STALE_CLASS : 'tw:text-muted-foreground'}>
                        waiting {ageText(ms)}
                      </small>
                    </li>
                  )
                })}
              </ul>
            </Section>
          )}
          <Disclosure title="Who can use it now">
            {!item.row.shares_known ? (
              <small>Could not be read.</small>
            ) : item.row.shares.length === 0 ? (
              <small>Only {owner} for now.</small>
            ) : (
              <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
                {item.row.shares.map((s) => (
                  <ShareLine key={`${s.group_id ?? s.group}`} share={s} />
                ))}
              </ul>
            )}
          </Disclosure>
          <Disclosure title="History">
            <History query={history} ownerName={owner} />
          </Disclosure>
        </div>
      )}
      {dialogs}
    </SidePanel>
  )
}
