import { Button, FormGroup, Label, Textarea, ToggleGroup } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { StateView } from '../../patterns'
import { copyText } from '../../patterns/useCopy'
import { pluralize } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'
import type { ImprovementApi } from './api'

const PERIODS = [
  { days: 7, label: 'Last 7 days' },
  { days: 14, label: 'Last 14 days' },
  { days: 30, label: 'Last 30 days' },
] as const

type Days = (typeof PERIODS)[number]['days']

function startOf(days: number): string {
  return new Date(Date.now() - days * 24 * 60 * 60 * 1000).toISOString()
}

export function ImprovementsDialog({
  open,
  client,
  onClose,
}: {
  open: boolean
  client: ImprovementApi
  onClose: () => void
}) {
  const [days, setDays] = useState<Days>(7)
  const since = useMemo(() => (open ? startOf(days) : ''), [open, days])
  const summary = useQuery({
    enabled: open,
    queryKey: ['improvement', 'improvements', days, since.slice(0, 13)],
    queryFn: () => client.improvements(since),
  })
  const data = summary.data
  const counted = data
    ? `${pluralize(data.questions.length + data.questions_not_listed, 'question')} closed, ${pluralize(data.decisions.length, 'decision')} made, ${pluralize(data.items.length, 'item')} approved.`
    : undefined
  return (
    <DialogShell
      open={open}
      title="Improvement summary"
      body="Questions closed, decisions made and knowledge approved in a period, as Markdown to paste into release notes."
      onDismiss={onClose}
      size="large"
      actions={
        <>
          <Button variant="invisible" onClick={onClose}>
            Close
          </Button>
          <Button
            onClick={() => data && void copyText(data.markdown, { copied: 'Markdown copied.' })}
            disabled={!data}
            disabledReason={data ? undefined : 'Wait for the summary to load.'}
          >
            Copy Markdown
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label id="imp-improvements-period">Period</Label>
        <ToggleGroup
          type="single"
          aria-labelledby="imp-improvements-period"
          value={String(days)}
          onValueChange={(value: string) => value && setDays(Number(value) as Days)}
        >
          {PERIODS.map((period) => (
            <ToggleGroup.Item key={period.days} value={String(period.days)}>
              {period.label}
            </ToggleGroup.Item>
          ))}
        </ToggleGroup>
      </FormGroup>
      {summary.isPending ? (
        <StateView state="loading" message="Loading the improvement summary" />
      ) : summary.isError ? (
        <StateView
          state="failed"
          message={`Couldn't load the summary: ${humanError(summary.error)}`}
          action={
            <Button variant="secondary" size="small" onClick={() => void summary.refetch()}>
              Try again
            </Button>
          }
        />
      ) : data ? (
        <FormGroup>
          <Label htmlFor="imp-improvements-markdown">Release notes</Label>
          <Textarea id="imp-improvements-markdown" value={data.markdown} readOnly />
          <FormGroup.Help>{counted}</FormGroup.Help>
        </FormGroup>
      ) : null}
    </DialogShell>
  )
}
