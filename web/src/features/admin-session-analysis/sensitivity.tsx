import { Button } from '@keboola/design'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { errorDetail } from '../../api/errors'
import {
  ConfirmAction,
  IndexBody,
  KpiTiles,
  Note,
  StateView,
  Timestamp,
  formatNumber,
  type Column,
  type DetailSection,
  type KpiTile,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { HeldSession, SensitivityDecision, SensitivityReport, SessionAnalysisApi } from './api'
import { fmtN } from './format'
import type { PageContext } from './sections'

const DECISION_LABELS: Record<string, string> = {
  normal: 'Normal',
  restricted: 'Restricted',
  not_saved: 'Not saved',
}

const OVERRIDE_CHOICES: { decision: SensitivityDecision | null; label: string }[] = [
  { decision: 'normal', label: 'Release' },
  { decision: 'restricted', label: 'Restrict' },
  { decision: 'not_saved', label: 'Do not save' },
  { decision: null, label: 'Use score' },
]

export function sensitivityTiles(report: SensitivityReport): KpiTile[] {
  return [
    {
      label: 'Restricted',
      value: fmtN(report.counts.restricted ?? 0),
      footnote: 'Visible only to the owner and a super admin',
    },
    {
      label: 'Not saved',
      value: fmtN(report.counts.not_saved ?? 0),
      footnote: `${fmtN(report.purged)} already erased`,
    },
    {
      label: 'Overridden',
      value: fmtN(report.overridden),
      footnote: 'A super admin changed the decision',
    },
    {
      label: 'Not classified yet',
      value: fmtN(report.unclassified),
      footnote: 'Waiting for the next analysis run',
    },
  ]
}

export function effectiveDecision(row: HeldSession): string {
  const decided = row.override_decision ?? row.decision
  return row.owner_restricted && decided === 'normal' ? 'restricted' : decided
}

function scoreSummary(row: HeldSession): string {
  const entries = Object.entries(row.scores ?? {})
  if (entries.length === 0) return '—'
  return entries.map(([name, score]) => `${name} ${formatNumber(score, { digits: 2 })}`).join(' · ')
}

function reasonSummary(row: HeldSession): string {
  const entries = Object.entries(row.reasons ?? {}).filter(([, reason]) => reason)
  return entries.map(([name, reason]) => `${name}: ${reason}`).join(' · ') || '—'
}

interface Pending {
  row: HeldSession
  decision: SensitivityDecision | null
}

function heldColumns(
  onPick: (pending: Pending) => void,
  canOverride: boolean,
): Column<HeldSession>[] {
  const columns: Column<HeldSession>[] = [
    {
      id: 'session',
      header: 'Session',
      cell: (row) => (
        <span className="tw:flex tw:flex-col">
          <span>{row.thread_id}</span>
          <small className="tw:text-muted-foreground">{row.user_id ?? 'no owner'}</small>
        </span>
      ),
    },
    {
      id: 'decision',
      header: 'Decision',
      cell: (row) => (
        <span className="tw:flex tw:flex-col">
          <span>{DECISION_LABELS[effectiveDecision(row)] ?? effectiveDecision(row)}</span>
          {row.override_decision && (
            <small className="tw:text-muted-foreground">
              {`overridden from ${DECISION_LABELS[row.decision] ?? row.decision}`}
            </small>
          )}
          {row.owner_restricted && (
            <small className="tw:text-muted-foreground">held back by its owner</small>
          )}
          {row.purged_at && <small className="tw:text-muted-foreground">erased</small>}
        </span>
      ),
    },
    { id: 'scores', header: 'Scores', cell: scoreSummary },
    { id: 'reasons', header: 'Why', cell: reasonSummary },
    {
      id: 'classified',
      header: 'Classified',
      cell: (row) => (row.classified_at ? <Timestamp value={row.classified_at} /> : '—'),
    },
  ]
  if (!canOverride) return columns
  return [
    ...columns,
    {
      id: 'override',
      header: 'Override',
      cell: (row) => (
        <span className="tw:flex tw:flex-wrap tw:gap-1">
          {OVERRIDE_CHOICES.filter(({ decision }) =>
            decision === null
              ? row.override_decision != null
              : decision !== effectiveDecision(row) && !row.purged_at,
          ).map(({ decision, label }) => (
            <Button
              key={label}
              type="button"
              variant="invisible"
              size="small"
              onClick={() => onPick({ row, decision })}
            >
              {label}
            </Button>
          ))}
        </span>
      ),
    },
  ]
}

function describe(pending: Pending): string {
  if (pending.decision === null)
    return 'The stored override is removed and the score decides again.'
  if (pending.decision === 'normal')
    return 'Everyone who can open sessions will see this one again.'
  if (pending.decision === 'restricted')
    return 'Only the owner and a super admin will see this session.'
  return 'The session is erased after the hold period. This cannot be undone once it runs.'
}

function HeldTable({ client, report }: { client: SessionAnalysisApi; report: SensitivityReport }) {
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<Pending | null>(null)
  const override = useMutation({
    mutationFn: ({ row, decision }: Pending) =>
      client.overrideSensitivity(row.source, row.thread_id, decision),
    onSuccess: () => {
      toast.success('Decision saved.')
      setPending(null)
      void queryClient.invalidateQueries({ queryKey: ['admin-session-analysis'] })
    },
    onError: (error) => toast.error(`Could not save the decision: ${errorDetail(error)}`),
  })
  return (
    <>
      <IndexBody<HeldSession>
        columns={heldColumns(setPending, report.can_override)}
        rows={report.held}
        rowKey={(row) => `${row.source}/${row.thread_id}`}
        state={report.held.length === 0 ? 'empty' : 'ready'}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading held sessions…',
          empty: 'No session is held back in this window.',
          failed: 'Failed to load held sessions.',
        }}
      />
      <ConfirmAction
        open={pending !== null}
        title="Change the decision?"
        body={pending ? `${pending.row.thread_id}: ${describe(pending)}` : undefined}
        confirmLabel="Save decision"
        busyLabel="Saving…"
        busy={override.isPending}
        tone={pending?.decision === 'not_saved' ? 'danger' : 'primary'}
        onCancel={() => setPending(null)}
        onConfirm={() => pending && override.mutate(pending)}
      />
    </>
  )
}

export function useSensitivity(client: SessionAnalysisApi, days: number, enabled: boolean) {
  return useQuery({
    queryKey: ['admin-session-analysis', 'sensitivity', days],
    queryFn: () => client.sensitivity(days),
    enabled,
    placeholderData: keepPreviousData,
  })
}

export function sensitivitySections(ctx: PageContext): DetailSection[] {
  const { sensitivity, client } = ctx
  const report = sensitivity.data
  return [
    {
      id: 'sensitivity',
      title: 'Session sensitivity',
      frame: false,
      meta: report
        ? `Last ${report.days} days — analyst sessions held back from the session list and downloads.`
        : undefined,
      body: sensitivity.isPending ? (
        <StateView state="loading" message="Loading session sensitivity…" />
      ) : sensitivity.isError ? (
        <StateView state="failed" message="Failed to load session sensitivity." />
      ) : !report?.enabled ? (
        <Note tone="neutral">
          Session sensitivity scoring is off. Turn on the session_sensitivity switch and the
          session_analysis.sensitivity block to classify sessions.
        </Note>
      ) : (
        <KpiTiles label="Session sensitivity" tiles={sensitivityTiles(report)} columns={4} />
      ),
    },
    {
      id: 'held',
      title: 'Held-back sessions',
      meta: report?.can_override
        ? 'Release, restrict or erase a session on a super admin’s say-so.'
        : 'Only a super admin can change a decision.',
      body: report?.enabled ? <HeldTable client={client} report={report} /> : null,
    },
  ]
}
