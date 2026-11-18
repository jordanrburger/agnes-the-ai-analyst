import { Button } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { AppLink } from '../../patterns'
import { FixButton, isOneClick } from '../agent-fixes/FixButton'
import type { AgentFix } from '../agent-fixes/model'
import type { NotificationItem } from './api'
import { inlineKind, type InboxResolve } from './useInboxResolve'

export function NotificationResolve({
  item,
  resolve,
  lead = false,
}: {
  item: NotificationItem
  resolve: InboxResolve
  lead?: boolean
}) {
  const main = lead ? 'primary' : 'secondary'
  const kind = inlineKind(item)
  const busy = resolve.busy.has(item.id)
  if (kind === 'access')
    return (
      <span className="tw:inline-flex tw:gap-1">
        <Button
          type="button"
          variant={main}
          size="small"
          aria-label={`Approve: ${item.title}`}
          aria-keyshortcuts="a"
          onClick={() => resolve.decide(item, 'approve')}
        >
          Approve
        </Button>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label={`Decline: ${item.title}`}
          aria-keyshortcuts="d"
          onClick={() => resolve.decide(item, 'decline')}
        >
          Decline
        </Button>
      </span>
    )
  if (kind === 'confirm')
    return (
      <Button
        type="button"
        variant={main}
        size="small"
        aria-label={`Confirm: ${item.title}`}
        onClick={() => resolve.confirmDecision(item)}
      >
        Confirm
      </Button>
    )
  if (kind === 'answer')
    return (
      <Button
        type="button"
        variant={main}
        size="small"
        aria-expanded={resolve.answering === item.id}
        aria-label={`Answer: ${item.title}`}
        onClick={() => resolve.setAnswering(resolve.answering === item.id ? null : item.id)}
      >
        Answer
      </Button>
    )
  if (kind === 'retry_task')
    return (
      <Button
        type="button"
        variant={main}
        size="small"
        disabled={busy}
        aria-label={`Retry: ${item.title}`}
        onClick={() => resolve.retryTask(item)}
      >
        {busy ? 'Retrying…' : 'Retry'}
      </Button>
    )
  return null
}

export interface LeadResolveProps {
  api: ApiClient
  rowKey: string
  name: string
  fix: AgentFix | null
  link: { label: string; href: string }
  scheduleIds: string[]
  resolve: InboxResolve
  onLeave: (href: string) => void
}

export function LeadResolve({
  api,
  rowKey,
  name,
  fix,
  link,
  scheduleIds,
  resolve,
  onLeave,
}: LeadResolveProps) {
  return (
    <span className="tw:inline-flex tw:gap-1">
      {isOneClick(fix) ? (
        <FixButton
          api={api}
          fix={{ ...fix, agentName: fix.agentName ?? name }}
          onFollow={onLeave}
          onResolved={() => resolve.leave(rowKey)}
        />
      ) : (
        <Button asChild variant="secondary" size="small">
          <AppLink href={link.href} aria-label={`${link.label}: ${name}`}>
            {link.label}
          </AppLink>
        </Button>
      )}
      {scheduleIds.length > 0 ? (
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label={`Mark done: ${name}`}
          onClick={() => resolve.dismissAgent(rowKey, name, scheduleIds)}
        >
          Done
        </Button>
      ) : null}
    </span>
  )
}
