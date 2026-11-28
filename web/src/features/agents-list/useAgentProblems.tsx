import { ButtonInline } from '@keboola/design'
import { useMutation, useQueries } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from '../../patterns/toast'
import {
  dateTime,
  relativeAgo,
  type NoteAction,
  type NoteItem,
  type RowAction,
} from '../../patterns'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import { fixActions, isStuck, needsAnAdmin, needsAttention } from '../agent-schedules/attention'
import type { ScheduleRow } from '../agent-schedules/types'
import { humanError } from '../../api/errorMessages'
import type { AgentRunsPage, AgentsListApi } from './api'
import { fixesConnection, plainError } from './errors'
import { answerHref, isRecipient, type AgentIndexRow } from './model'
import { isFailed, runLink } from './RunDrawer'
import type { RunStopping } from './runStop'
import { elapsed, sinceDate } from './when'
import { isLive } from './agentParts'

const WINDOW = 50

const never = () => false

export function failedOfLast(
  firstAt: string | null | undefined,
  page: AgentRunsPage | undefined,
): string | null {
  if (!page || !firstAt) return null
  const from = Date.parse(firstAt)
  const since = page.data.filter((r) => r.started_at && Date.parse(r.started_at) >= from)
  const reachesStart = since.length < page.data.length || !page.has_more
  const finished = since.filter((r) => !isLive(r.status))
  const failed = finished.filter((r) => isFailed(r.status)).length
  if (!reachesStart || failed < 2) return null
  return failed === finished.length
    ? `The last ${failed} runs failed`
    : `${failed} of the last ${finished.length} runs failed`
}

export const runKey = (s: ScheduleRow) => `run:${s.last_run?.id ?? s.id}`

export interface AgentProblemsInput {
  agent: AgentIndexRow
  schedules: readonly ScheduleRow[]
  isAdmin: boolean
  client: AgentsListApi
  scheduleClient: AgentSchedulesApi
  runStop: RunStopping
  runNow: (schedule: ScheduleRow) => void
  isHandled?: (schedule: ScheduleRow) => boolean
  onMarkHandled: (schedule: ScheduleRow) => void
  onSchedulesChanged: () => void
  onSeeRun: (runId: string | undefined, scheduleId?: string) => void
  onStop: (runId: string) => void
  onDismissed?: () => void
}

export function noteRunIds(
  agent: AgentIndexRow | null,
  schedules: readonly ScheduleRow[],
): ReadonlySet<string> {
  const ids = new Set<string>()
  if (!agent || isRecipient(agent)) return ids
  for (const s of schedules) {
    const failedUnseen =
      isFailed(s.last_run?.status ?? '') && !needsAttention(s) && !s.last_run?.acknowledged_at
    if (needsAttention(s)) for (const id of s.attention_run_ids ?? []) ids.add(id)
    if ((needsAttention(s) || failedUnseen || isStuck(s)) && s.last_run?.id) ids.add(s.last_run.id)
  }
  return ids
}

export function useAgentProblems({
  agent,
  schedules,
  isAdmin,
  client,
  scheduleClient,
  runStop,
  runNow,
  isHandled = never,
  onMarkHandled,
  onSchedulesChanged,
  onSeeRun,
  onStop,
  onDismissed,
}: AgentProblemsInput) {
  const slug = agent.slug ?? ''
  const recipient = isRecipient(agent)
  const canEdit = agent.editable && !recipient
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(() => new Set())
  const hide = (keys: string[], hidden: boolean) =>
    setDismissed((prev) => {
      const next = new Set(prev)
      for (const key of keys) {
        if (hidden) next.add(key)
        else next.delete(key)
      }
      return next
    })
  const [hiddenStuck, setHiddenStuck] = useState<ReadonlySet<string>>(() => new Set())
  const dismissStuck = useMutation({
    mutationFn: (runId: string) => scheduleClient.acknowledgeRun(slug, runId),
    meta: { success: { inPlace: true } },
    onSuccess: () => onSchedulesChanged(),
    onError: (e: Error, runId) => {
      setHiddenStuck((prev) => {
        const next = new Set(prev)
        next.delete(runId)
        return next
      })
      toast('Could not dismiss the run: ' + humanError(e), 'error')
    },
  })
  const hideStuck = (runId: string) => {
    onDismissed?.()
    setHiddenStuck((prev) => new Set(prev).add(runId))
    dismissStuck.mutate(runId)
  }
  const markHandled = (s: ScheduleRow) => {
    if (isHandled(s)) return
    onDismissed?.()
    onMarkHandled(s)
  }

  const problems = schedules
    .filter(needsAttention)
    .filter((s) => !isHandled(s))
    .sort((x, y) => {
      const fx = x.attention_summary!.all_failed ? 0 : 1
      const fy = y.attention_summary!.all_failed ? 0 : 1
      return (
        fx - fy ||
        (y.attention_summary!.last_at ?? '').localeCompare(x.attention_summary!.last_at ?? '')
      )
    })

  const repeated = problems.filter(
    (s) => s.attention_summary!.all_failed && s.attention_summary!.count > 1,
  )
  const windows = useQueries({
    queries: repeated.map((s) => ({
      queryKey: ['agent-runs', slug, 'window', s.id],
      queryFn: () => client.runs(slug, undefined, { triggerRef: s.id, limit: WINDOW }),
      enabled: Boolean(slug),
      retry: false,
    })),
  })
  const windowOf = (s: ScheduleRow) => windows[repeated.indexOf(s)]?.data

  const handled = {
    dismissLabel: (s: ScheduleRow) => `Mark “${s.name}” as handled`,
    dismissHint: 'Mark as handled',
  }

  const problemItem = (s: ScheduleRow): NoteItem => {
    const a = s.attention_summary!
    const failed = a.all_failed || a.last_status === 'failed'
    const when = a.last_at ? relativeAgo(a.last_at) : null
    const error = plainError(a.last_message, a.last_error_code)
    const issue = failed && fixesConnection(error) ? s.connection_issues[0] : undefined
    const aiSetup = error?.cause === 'ai_setup'
    const dismissIt = () => markHandled(s)
    const toFix = (f: RowAction | undefined): NoteAction | undefined =>
      !f
        ? undefined
        : f.href
          ? { label: f.label, href: f.href }
          : { label: f.label, onClick: f.onClick! }
    if (a.last_status === 'needs_input') {
      const href = answerHref(agent, a.last_message, {
        schedule: s.name,
        runUrl: runLink(agent, s.id),
      })
      return {
        id: s.id,
        tone: 'warn',
        title: (
          <>
            <b>{s.name}</b> asked: “{a.last_message ?? 'a question'}”
          </>
        ),
        detail: `${when ? `${when[0]!.toUpperCase()}${when.slice(1)}. ` : ''}Its next run goes ahead anyway.`,
        action: href ? { label: 'Answer', href } : undefined,
        onDismiss: dismissIt,
        dismissLabel: handled.dismissLabel(s),
        dismissHint: handled.dismissHint,
      }
    }
    const fixes = fixActions(
      s,
      isAdmin,
      (row) => runNow(row),
      () => onSeeRun(s.attention_run_ids?.[0], s.id),
    )
    const retry: RowAction | undefined =
      failed && canEdit && slug && !aiSetup
        ? { label: 'Run again', onClick: () => runNow(s) }
        : undefined
    const action: NoteAction | undefined = issue
      ? {
          label: issue.kind === 'expired' ? `Reconnect ${issue.name}` : `Connect ${issue.name}`,
          href: issue.href,
        }
      : aiSetup
        ? { label: 'See run', onClick: () => onSeeRun(s.attention_run_ids?.[0], s.id) }
        : toFix(fixes.find((f) => f.label !== 'See runs') ?? retry ?? fixes[0])
    const what = issue
      ? issue.kind === 'expired'
        ? `its ${issue.name} connection expired`
        : `couldn't reach ${issue.name}`
      : a.last_status === 'needs_attention'
        ? 'needs your OK to use a tool'
        : 'failed'
    const since = sinceDate(a.first_at)
    const count =
      a.count > 1 && a.all_failed && since
        ? (failedOfLast(a.first_at, windowOf(s)) ?? `Failed ${a.count}× ${since}`)
        : when
          ? `Failed ${when}`
          : null
    const admin = aiSetup
      ? isAdmin
        ? 'It has to be set up on the server.'
        : 'An admin needs to set it up.'
      : needsAnAdmin(s, isAdmin)
        ? `An admin has to fix this: ${a.fix?.label}.`
        : null
    return {
      id: s.id,
      tone: failed ? 'danger' : 'warn',
      title: (
        <>
          <b>{s.name}</b> {what}
        </>
      ),
      detail: [count, issue ? null : error?.text, admin].filter(Boolean).join(' · ') || undefined,
      action,
      onDismiss: dismissIt,
      dismissLabel: handled.dismissLabel(s),
      dismissHint: handled.dismissHint,
    }
  }

  const isFailure = (s: ScheduleRow) =>
    s.attention_summary!.all_failed || s.attention_summary!.last_status === 'failed'
  const stuckSchedules = schedules.filter((s) => isStuck(s))
  const stuckItems: NoteItem[] = stuckSchedules
    .filter(
      (s) =>
        !s.last_run?.stuck_dismissed_at && (!s.last_run?.id || !hiddenStuck.has(s.last_run.id)),
    )
    .map((s) => {
      const run = s.last_run!
      return {
        id: `stuck:${s.id}`,
        tone: 'warn',
        title: (
          <>
            <b>{s.name}</b> has been running for {elapsed(run.started_at!)}
          </>
        ),
        detail: [
          `Started ${dateTime(run.started_at!)} · it may be stuck`,
          canEdit && !runStop.enabled ? runStop.offText : null,
        ]
          .filter(Boolean)
          .join(' · '),
        action:
          canEdit && run.id && runStop.enabled
            ? { label: 'Stop', onClick: () => onStop(run.id) }
            : undefined,
        onDismiss: run.id ? () => hideStuck(run.id) : undefined,
        dismissLabel: `Dismiss “${s.name}”. A later stuck run asks again`,
        dismissHint: 'Dismiss',
      } satisfies NoteItem
    })
  const ownFailures = recipient
    ? []
    : schedules.filter(
        (s) =>
          isFailed(s.last_run?.status ?? '') &&
          !needsAttention(s) &&
          !s.last_run?.acknowledged_at &&
          !dismissed.has(runKey(s)),
      )
  const ownFailureItems: NoteItem[] = ownFailures.map((s) => {
    const run = s.last_run!
    const error = plainError(run.error_message, run.error_code)
    const aiSetup = error?.cause === 'ai_setup'
    const seeRun = () => onSeeRun(run.id, s.id)
    return {
      id: `own:${s.id}`,
      tone: 'danger',
      title: (
        <>
          Your run of <b>{s.name}</b> failed
        </>
      ),
      detail: (
        <>
          {[run.started_at ? relativeAgo(run.started_at) : null, error?.text]
            .filter(Boolean)
            .join(' · ')}
          {canEdit && slug && !aiSetup ? (
            <>
              {' '}
              <ButtonInline onClick={seeRun}>See run</ButtonInline>
            </>
          ) : null}
        </>
      ),
      action:
        canEdit && slug && !aiSetup
          ? { label: 'Run again', onClick: () => runNow(s) }
          : { label: 'See run', onClick: seeRun },
      onDismiss: () => {
        onDismissed?.()
        hide([runKey(s)], true)
      },
      dismissLabel: `Hide “${s.name}”`,
      dismissHint: 'Hide',
    } satisfies NoteItem
  })
  const items: NoteItem[] = [
    ...problems.filter(isFailure).map(problemItem),
    ...ownFailureItems,
    ...stuckItems,
    ...problems.filter((s) => !isFailure(s)).map(problemItem),
  ]

  return { items, hide, dismissed }
}

export function useRunNow(scheduleClient: AgentSchedulesApi, slug: string, onChanged: () => void) {
  return useMutation({
    mutationFn: (s: ScheduleRow) => scheduleClient.runNow(slug, s.id),
    onSuccess: (_, s) => {
      toast(`Started “${s.name}”. It shows up under Runs as it goes.`, 'success')
      onChanged()
    },
    onError: (e: Error) => toast('Could not start the run: ' + humanError(e), 'error'),
  })
}
