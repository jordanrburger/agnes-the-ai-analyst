import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  ConfirmAction,
  ListRow,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  StateView,
  Timestamp,
} from '../../patterns'
import type { metricsApi } from './api'
import type { MetricWaiting } from './types'
import { findingPath } from './url'

type Report = MetricWaiting['reports'][number]
type Item =
  | { kind: 'finding'; finding: MetricWaiting['findings'][number] }
  | { kind: 'report'; report: Report }

export function WaitingSection({
  waiting,
  client,
  toast,
}: {
  waiting: MetricWaiting
  client: ReturnType<typeof metricsApi>
  toast: (message: string, kind?: 'success' | 'error') => void
}) {
  const queryClient = useQueryClient()
  const [resolving, setResolving] = useState<Report | null>(null)
  const [note, setNote] = useState('')
  const resolve = useMutation({
    mutationFn: (report: Report) => client.resolveReport(report.id, note.trim() || null),
    onSuccess: (_, report) => {
      toast('Report resolved.', 'success')
      setResolving(null)
      setNote('')
      const key = ['metrics', 'waiting', waiting.metric_id]
      queryClient.setQueryData<MetricWaiting | null>(key, (current) =>
        current
          ? { ...current, reports: current.reports.filter((r) => r.id !== report.id) }
          : current,
      )
      void queryClient.invalidateQueries({ queryKey: key })
    },
    onError: () => toast('Could not resolve this report. Reload the page and try again.', 'error'),
  })

  const items: Item[] = [
    ...waiting.findings.map((finding) => ({ kind: 'finding' as const, finding })),
    ...waiting.reports.map((report) => ({ kind: 'report' as const, report })),
  ]

  return (
    <>
      <LongList
        rows={items}
        noun={{ one: 'item', other: 'items' }}
        searchFrom={QUICK_FILTER_THRESHOLD}
        matches={(item, term) =>
          matchesAllTerms(
            item.kind === 'finding'
              ? [item.finding.title, item.finding.address ?? '']
              : [item.report.question, item.report.comment ?? ''],
            term,
          )
        }
      >
        {(visible, state) =>
          state === 'nothing_found' ? (
            <StateView state="nothing_found" message="Nothing matches your search." />
          ) : (
            <div className="tw:flex tw:flex-col tw:gap-2">
              {visible.map((item) =>
                item.kind === 'finding' ? (
                  <ListRow
                    key={`finding-${item.finding.id}`}
                    href={findingPath(item.finding.id)}
                    title={item.finding.title}
                    sub="Proposed change"
                    meta={<Timestamp value={item.finding.created_at ?? null} />}
                  />
                ) : (
                  <ListRow
                    key={`report-${item.report.id}`}
                    interactive={false}
                    title={item.report.question}
                    sub={
                      item.report.comment
                        ? `Answer looked wrong · ${item.report.comment}`
                        : 'Answer looked wrong'
                    }
                    meta={<Timestamp value={item.report.created_at ?? null} />}
                    action={
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => setResolving(item.report)}
                      >
                        Resolve
                      </Button>
                    }
                  />
                ),
              )}
            </div>
          )
        }
      </LongList>
      <ConfirmAction
        open={resolving !== null}
        title="Resolve this report?"
        body="The report closes with your name and note on it."
        confirmLabel="Resolve"
        busyLabel="Resolving…"
        busy={resolve.isPending}
        tone="primary"
        onCancel={() => {
          setResolving(null)
          setNote('')
        }}
        onConfirm={() => resolving && resolve.mutate(resolving)}
      >
        <FormGroup>
          <Label htmlFor="metric-report-note">What did you do about it? (optional)</Label>
          <Textarea
            id="metric-report-note"
            value={note}
            onValueChange={setNote}
            maxLength={4000}
            disabled={resolve.isPending}
          />
        </FormGroup>
      </ConfirmAction>
    </>
  )
}
