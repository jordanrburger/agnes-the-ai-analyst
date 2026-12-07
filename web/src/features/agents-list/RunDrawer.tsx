import { Button, ButtonInline, Collapsible } from '@keboola/design'
import { ChevronDownIcon, ChevronLeftIcon, ChevronUpIcon } from '@keboola/design/icons'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useEffect, type ReactNode } from 'react'
import {
  ActivityList,
  dateTime,
  FacetChips,
  FacetFilter,
  FactList,
  Note,
  relativeAgo,
  RowActions,
  SidePanel,
  StateView,
  useFacetMenu,
  type ActivityRowItem,
  type RowAction,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { runStatus, STATUS_WORDS, type ReportKind } from '../../patterns/statusWords'
import { STUCK_AFTER_MS } from '../agent-schedules/attention'
import { applyFacets, type Facet, type FacetSelection } from '../../patterns/facets'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentRun, AgentsListApi } from './api'
import { fixesConnection, plainError } from './errors'
import { agentDisplayName, answerHref, type AgentIndexRow } from './model'
import { Transcript } from './Transcript'
import { elapsed } from './when'
import { formatUsd } from '../../patterns/numberFormat'
import { reviewFacts, reviewNote } from './review'

export const runLabel = (
  status: string,
  reportKind?: ReportKind | null,
  endReason?: string | null,
) => runStatus(status, reportKind, endReason).label
export const isFailed = (status: string) => status === 'failed' || status === 'error'

export function runStuck(r: Pick<AgentRun, 'status' | 'started_at'>, now = Date.now()): boolean {
  if (r.status !== 'running' && r.status !== 'queued') return false
  const started = r.started_at ? Date.parse(r.started_at) : NaN
  return !Number.isNaN(started) && now - started > STUCK_AFTER_MS
}

export function runLink(agent: Pick<AgentIndexRow, 'id'>, scheduleId?: string | null): string {
  const path = `/agents?open=${encodeURIComponent(agent.id)}${
    scheduleId ? `&schedule=${encodeURIComponent(scheduleId)}` : ''
  }`
  return typeof location === 'undefined' ? path : `${location.origin}${path}`
}

const possessive = (name: string) => `${name}’${name.endsWith('s') ? '' : 's'}`

export function duration(ms: number | null | undefined): string | null {
  if (!ms) return null
  const s = Math.round(ms / 1000)
  if (s < 1) return null
  return s < 60 ? `${s}s` : `${Math.round(s / 60)}\u00a0min`
}

export function runRow(
  r: AgentRun,
  source: string | undefined,
  onOpen: () => void,
  title?: string,
): ActivityRowItem {
  const stuck = runStuck(r)
  return {
    id: r.id,
    tone: stuck ? 'stuck' : runStatus(r.status, r.report_kind, r.end_reason).tone,
    title: title ?? (stuck ? STATUS_WORDS.stuck : runLabel(r.status, r.report_kind, r.end_reason)),
    context:
      [source, r.review ? reviewNote(r.review) : null].filter(Boolean).join(' · ') || undefined,
    detail: r.content_withheld
      ? 'Details are private to whoever ran it'
      : isFailed(r.status)
        ? (plainError(r.error_message, r.error_code)?.text ?? undefined)
        : r.status === 'needs_input'
          ? (r.attention_reason ?? undefined)
          : (r.summary ?? undefined),
    when: !r.started_at
      ? undefined
      : stuck
        ? elapsed(r.started_at)
        : r.status === 'running'
          ? `For ${elapsed(r.started_at)}`
          : relativeAgo(r.started_at),
    onOpen,
  }
}

export type RunDrawerView =
  | { mode: 'history'; filter: FacetSelection }
  | { mode: 'run'; run: AgentRun; siblings: AgentRun[]; total?: number; back?: FacetSelection }

export function RunDrawer({
  view,
  onView,
  agent,
  brand,
  slug,
  client,
  schedules,
  canEdit,
  isAdmin,
  recipient,
  ownerName,
  escapeLocked,
  onDialogHost,
  onRetry,
  onStop,
  onClose,
}: {
  view: RunDrawerView | null
  onView: (next: RunDrawerView | null) => void
  agent: AgentIndexRow
  brand: string
  slug: string
  client: AgentsListApi
  schedules: ScheduleRow[]
  canEdit: boolean
  isAdmin: boolean
  recipient: boolean
  ownerName: string
  escapeLocked: boolean
  onDialogHost: (host: HTMLElement | null) => void
  onRetry: (schedule: ScheduleRow) => void
  onStop: (runId: string) => void
  onClose: () => void
}) {
  const menu = useFacetMenu()
  const scheduleOf = (r: AgentRun) => schedules.find((s) => s.id === r.trigger_ref)
  const asked = `Asked ${ownerName} something`
  const labelOf = (r: AgentRun) =>
    recipient && r.status === 'needs_input'
      ? asked
      : runStuck(r)
        ? STATUS_WORDS.stuck
        : runLabel(r.status, r.report_kind, r.end_reason)
  const sourceOf = (r: AgentRun) =>
    scheduleOf(r)?.name ??
    (r.trigger_kind === 'chat'
      ? 'From a chat'
      : recipient && r.trigger_kind === 'schedule'
        ? `Scheduled by ${ownerName}`
        : 'Other')
  const facets: Facet<AgentRun>[] = [
    { key: 'source', label: 'Started by', values: (r) => [sourceOf(r)] },
    {
      key: 'result',
      label: 'Result',
      values: (r) => [labelOf(r)],
      order: [
        STATUS_WORDS.stuck,
        'Running',
        'Queued',
        recipient ? asked : STATUS_WORDS['needs-you'],
        STATUS_WORDS.failed,
        STATUS_WORDS.waiting,
        STATUS_WORDS.found,
        STATUS_WORDS['nothing-new'],
        STATUS_WORDS.stopped,
      ],
    },
  ]
  const filter = view?.mode === 'history' ? view.filter : (view?.back ?? {})
  const oneSchedule =
    (filter.source ?? []).length === 1
      ? schedules.find((s) => s.name === filter.source![0])
      : undefined
  const history = useInfiniteQuery({
    queryKey: ['agent-runs', slug, 'history', recipient ? 'mine' : (oneSchedule?.id ?? 'all')],
    queryFn: ({ pageParam }) =>
      client.runs(
        slug,
        pageParam,
        recipient ? { mine: true, limit: 25 } : { triggerRef: oneSchedule?.id, limit: 25 },
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
    enabled: view !== null && Boolean(slug),
    retry: false,
  })
  const loaded = history.data?.pages.flatMap((p) => p.data) ?? []
  const shown = applyFacets(loaded, facets, filter)

  const run = view?.mode === 'run' ? view.run : null
  const siblings = view?.mode === 'run' ? view.siblings : []
  const at = run ? siblings.findIndex((r) => r.id === run.id) : -1
  const step = (delta: number) => {
    const next = siblings[at + delta]
    if (next && view?.mode === 'run') onView({ ...view, run: next })
  }
  const back = view?.mode === 'run' ? view.back : undefined
  useEffect(() => {
    if (!back || escapeLocked || menu.open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      onView({ mode: 'history', filter: back })
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })
  const lockEscape = escapeLocked || menu.open || Boolean(back)
  useEffect(() => {
    if (!run) return
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input, textarea, [contenteditable]')) return
      if (e.key === 'ArrowDown' || e.key === 'j') step(1)
      if (e.key === 'ArrowUp' || e.key === 'k') step(-1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (view?.mode === 'run' && run) {
    const schedule = scheduleOf(run)
    const chat = run.session_id ? `/chat?session=${encodeURIComponent(run.session_id)}` : null
    const answer = recipient
      ? null
      : run.status === 'needs_input'
        ? answerHref(agent, run.attention_reason, {
            schedule: schedule?.name,
            runUrl: runLink(agent, run.trigger_ref),
          })
        : run.status === 'needs_attention'
          ? (run.fix?.href ?? chat)
          : null
    const took = duration(run.duration_ms)
    const reviewTook = run.review ? duration(run.review.duration_ms) : null
    const total = view.total && view.total >= siblings.length ? view.total : undefined
    const cost =
      run.cost_usd == null || (run.cost_usd === 0 && run.cost_accounting == null)
        ? null
        : formatUsd(Number(run.cost_usd), run.cost_accounting === 'partial' ? 4 : 2)
    const costLine =
      run.cost_accounting === 'unavailable'
        ? 'Cost unavailable'
        : cost && run.cost_accounting === 'partial'
          ? `${cost} recorded so far (partial)`
          : cost
    const statusLine = [
      labelOf(run),
      siblings.length > 1 && at >= 0
        ? total
          ? `Run ${at + 1} of ${total}`
          : `Run ${at + 1}`
        : null,
      run.started_at ? dateTime(run.started_at) : 'Not started yet',
      run.status === 'running' && run.started_at
        ? `Running for ${elapsed(run.started_at)}`
        : took
          ? `Took ${took}`
          : null,
      costLine,
    ]
      .filter(Boolean)
      .join(' · ')
    const error = isFailed(run.status) ? plainError(run.error_message, run.error_code) : null
    const issue = fixesConnection(error) ? schedule?.connection_issues[0] : undefined
    const aiSetup = error?.cause === 'ai_setup'
    const ended: Record<string, string> = {
      timed_out: 'It ran too long and was stopped.',
      budget_exhausted: 'It hit a spending limit and was stopped.',
      max_turns: 'It reached the most steps one run may take.',
      context_exhausted: 'The conversation got too long to continue.',
      cancelled: 'It was stopped before it finished.',
    }
    const outcome: ReactNode = isFailed(run.status) ? (
      <Note
        tone="danger"
        heading="It stopped before finishing"
        actions={[
          ...(issue
            ? [
                {
                  label: `${issue.kind === 'expired' ? 'Reconnect' : 'Connect'} ${issue.name}`,
                  href: issue.href,
                },
              ]
            : []),
          ...(run.fix?.href && run.fix.kind !== 'conversation' && !aiSetup
            ? [{ label: run.fix.label, href: run.fix.href }]
            : []),
          ...(schedule && canEdit && !aiSetup && !(run.fix?.kind === 'section' && run.fix.href)
            ? [{ label: 'Run again', onClick: () => onRetry(schedule) }]
            : []),
        ]}
      >
        {error?.text ?? 'The conversation below shows where it stopped.'}
        {aiSetup
          ? isAdmin
            ? ' It has to be set up on the server before agents can run.'
            : ' An admin needs to set it up before agents can run.'
          : null}
        {error && error.raw !== error.text ? (
          <Collapsible className="run-drawer__details">
            <Collapsible.Trigger className="run-drawer__details-trigger">
              Details
            </Collapsible.Trigger>
            <Collapsible.Content>
              <code>{error.raw}</code>
            </Collapsible.Content>
          </Collapsible>
        ) : null}
      </Note>
    ) : run.status === 'needs_input' || run.status === 'needs_attention' ? (
      <Note
        tone="warn"
        heading={
          run.status === 'needs_input'
            ? recipient
              ? `It asked ${ownerName} something`
              : 'It asked you something'
            : `It couldn't use ${run.denied_tool ?? 'a tool'}`
        }
        actions={
          answer
            ? [
                {
                  label:
                    run.status === 'needs_attention'
                      ? (run.fix?.label ?? 'Allow the tool')
                      : 'Answer',
                  href: answer,
                },
              ]
            : undefined
        }
      >
        {run.status === 'needs_attention'
          ? `It needed ${recipient ? possessive(ownerName) : 'your'} approval and nobody was there.`
          : (run.attention_reason ?? 'Its question is at the end of the conversation below.')}
        {run.status === 'needs_input' ? ' Its next scheduled run goes ahead anyway.' : ''}
      </Note>
    ) : run.status === 'running' && run.can_cancel ? (
      <Note
        tone="neutral"
        heading="Still running"
        actions={[{ label: 'Stop', onClick: () => onStop(run.id) }]}
      >
        {run.started_at ? `Started ${relativeAgo(run.started_at)}.` : 'It started a moment ago.'}{' '}
        The conversation fills in as it goes.
      </Note>
    ) : run.status === 'cancelled' || (run.end_reason && ended[run.end_reason]) ? (
      <p className="run-drawer__summary">
        {ended[run.end_reason ?? 'cancelled'] ?? ended.cancelled}
      </p>
    ) : run.summary ? (
      <p className="run-drawer__summary">{run.summary}</p>
    ) : null
    const footer: RowAction[] =
      chat && answer !== chat ? [{ label: 'Continue in chat', href: chat }] : []
    const hasNav = Boolean(view.back) || siblings.length > 1
    return (
      <SidePanel
        open
        size="wide"
        lockEscape={lockEscape}
        onOpenChange={(open) => !open && onClose()}
        title={schedule?.name ?? (run.trigger_kind === 'chat' ? 'Run from a chat' : 'Run')}
        subtitle={statusLine}
        lead={
          <AgentAvatar seed={agent.id} kind={agent.is_default ? 'default' : 'named'} size={32} />
        }
        leadEnd={
          hasNav ? (
            <span className="run-drawer__nav">
              {view.back ? (
                <Button
                  variant="invisible"
                  size="small"
                  onClick={() => onView({ mode: 'history', filter: view.back! })}
                >
                  <ChevronLeftIcon aria-hidden size={16} />
                  All runs
                </Button>
              ) : null}
              {siblings.length > 1 ? (
                <>
                  <Button
                    variant="invisible"
                    size="icon-sm"
                    aria-label="Newer run"
                    disabledReason={at <= 0 ? 'This is the newest run.' : undefined}
                    onClick={() => step(-1)}
                  >
                    <ChevronUpIcon aria-hidden size={16} />
                  </Button>
                  <Button
                    variant="invisible"
                    size="icon-sm"
                    aria-label="Older run"
                    disabledReason={
                      at < 0 || at >= siblings.length - 1 ? 'This is the oldest run.' : undefined
                    }
                    onClick={() => step(1)}
                  >
                    <ChevronDownIcon aria-hidden size={16} />
                  </Button>
                </>
              ) : null}
            </span>
          ) : undefined
        }
        footer={footer.length ? <RowActions actions={footer} /> : undefined}
      >
        <div className="run-drawer" ref={onDialogHost}>
          {outcome}
          {run.review ? (
            <FactList
              layout="columns"
              label="Review of its answer"
              facts={reviewFacts(run.review, reviewTook)}
            />
          ) : null}
          <h3 className="run-drawer__heading">Conversation</h3>
          {run.content_withheld ? (
            <p className="run-transcript__notice">Its conversation is private to whoever ran it.</p>
          ) : (
            <Transcript
              key={run.id}
              client={client}
              slug={slug}
              runId={run.id}
              kept={Boolean(run.session_id)}
            />
          )}
        </div>
      </SidePanel>
    )
  }

  const complete = !history.hasNextPage
  const oneScheduleOnly =
    oneSchedule && Object.entries(filter).every(([k, v]) => k === 'source' || v.length === 0)
  const historyTotal = complete ? shown.length : oneScheduleOnly ? oneSchedule.run_count : undefined
  const items = shown.map((r) =>
    runRow(
      r,
      (filter.source ?? []).length === 1 ? undefined : sourceOf(r),
      () => onView({ mode: 'run', run: r, siblings: shown, total: historyTotal, back: filter }),
      labelOf(r),
    ),
  )
  return (
    <SidePanel
      open={view !== null}
      size="wide"
      lockEscape={lockEscape}
      onOpenChange={(open) => !open && onClose()}
      title="Run history"
      subtitle={agentDisplayName(agent, brand)}
      lead={<AgentAvatar seed={agent.id} kind={agent.is_default ? 'default' : 'named'} size={32} />}
      leadEnd={
        <FacetFilter
          label="Filter runs"
          facets={facets}
          rows={loaded}
          selection={filter}
          onChange={(next) => onView({ mode: 'history', filter: next })}
          menu={menu}
          counts
          trigger="icon"
        />
      }
    >
      <div className="run-drawer" ref={onDialogHost}>
        {recipient ? (
          <p className="run-transcript__notice">Only your own runs are listed.</p>
        ) : null}
        {Object.values(filter).some((v) => v.length) ? (
          <FacetChips
            facets={facets}
            selection={filter}
            onChange={(next) => onView({ mode: 'history', filter: next })}
            onEdit={menu.openAt}
          />
        ) : null}
        {history.isPending ? (
          <StateView state="loading" message="Loading runs…" />
        ) : history.isError ? (
          <p className="run-transcript__notice">Runs could not be loaded.</p>
        ) : items.length === 0 ? (
          <p className="run-transcript__notice">
            {recipient && !Object.values(filter).some((v) => v.length)
              ? 'You haven’t run it yet.'
              : 'No runs match.'}
          </p>
        ) : (
          <ActivityList
            search={{
              debt: 'Run history loads by page and its endpoint has no text search; the Filter menu narrows it on the server.',
            }}
            label="Run history"
            items={items}
          />
        )}
        {history.hasNextPage ? (
          <div className="agent-detail__more">
            <ButtonInline variant="link-reverse" onClick={() => void history.fetchNextPage()}>
              {history.isFetchingNextPage ? 'Getting older runs…' : 'Show older runs'}
            </ButtonInline>
            {items.length ? <span>{items.length} shown</span> : null}
          </div>
        ) : null}
      </div>
    </SidePanel>
  )
}
