import { Button, FormGroup, Label, TextInput, Textarea } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Note } from '../../patterns'
import type { certificationApi } from './certificationApi'
import type { EditorMetric } from './types'
import { pluralize } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'

type Client = ReturnType<typeof certificationApi>

export interface RequestCertificationProps {
  client: Client
  metric: EditorMetric
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function RequestCertification({ client, metric, toast }: RequestCertificationProps) {
  const [open, setOpen] = useState(false)
  const [question, setQuestion] = useState(`Please certify the metric ${metric.label}.`)
  const [expected, setExpected] = useState('')
  const [busy, setBusy] = useState(false)
  const suggestions = useQuery({
    queryKey: ['certification-requests', 'suggestions', metric.id],
    queryFn: () => client.suggestions(metric.id),
    enabled: open,
  })
  const existing = suggestions.data?.requests.find((request) => request.metric_id === metric.id)
  const queries = suggestions.data?.certified_queries ?? []

  const submit = async () => {
    setBusy(true)
    try {
      const filed = await client.file({
        question: question.trim(),
        metricId: metric.id,
        expected: expected.trim(),
      })
      toast(
        filed.outcome === 'created'
          ? 'Certification requested.'
          : 'This was already requested. Your vote was added.',
        'success',
      )
      setOpen(false)
    } catch (error) {
      toast(error instanceof Error ? humanError(error) : 'Filing the request failed.', 'error')
    } finally {
      setBusy(false)
    }
  }

  if (!open) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-2">
        <p>This metric has no approval yet. Ask for it to be certified.</p>
        <div>
          <Button type="button" onClick={() => setOpen(true)}>
            Request certification
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {existing && (
        <Note tone="neutral">
          {`Already requested (${pluralize(existing.votes, 'vote')}). Filing adds your vote.`}
        </Note>
      )}
      {queries.length > 0 && (
        <Note tone="neutral">
          {`Related certified queries: ${queries.map((item) => `${item.slug} (${item.state})`).join(', ')}.`}
        </Note>
      )}
      <FormGroup>
        <Label htmlFor="cr-question">What needs a certified answer</Label>
        <Textarea
          id="cr-question"
          value={question}
          onValueChange={setQuestion}
          maxLength={2000}
          disabled={busy}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="cr-expected">The value you expect (optional)</Label>
        <TextInput
          id="cr-expected"
          value={expected}
          onValueChange={setExpected}
          maxLength={500}
          disabled={busy}
        />
      </FormGroup>
      <div className="tw:flex tw:gap-2">
        <Button
          type="button"
          disabled={busy}
          disabledReason={question.trim() === '' ? 'Write the question first.' : undefined}
          onClick={() => void submit()}
        >
          {existing ? 'Add my vote' : 'Send request'}
        </Button>
        <Button type="button" variant="invisible" disabled={busy} onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
    </div>
  )
}
