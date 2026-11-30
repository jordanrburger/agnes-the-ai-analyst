import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { Note, StatusMark, Timestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi, type CodeReview } from './api'
import { mayRerun, reviewHeadline } from './data'

export interface CodeReviewPanelProps {
  client: ArtifactDetailApi
  artifactId: string
  review: CodeReview
  pageAdmin: boolean
}

const REASON_MAX = 1000

const findingText = (finding: Record<string, unknown>) =>
  ['severity', 'where', 'why']
    .map((key) => finding[key])
    .filter((value): value is string => typeof value === 'string' && value !== '')
    .map((value, index) => (index === 0 ? `[${value}]` : value))
    .join(' ')

export function CodeReviewPanel({ client, artifactId, review, pageAdmin }: CodeReviewPanelProps) {
  const queryClient = useQueryClient()
  const reasonId = useId()
  const [reason, setReason] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const headline = reviewHeadline(review)
  const settle = (next: CodeReview) => queryClient.setQueryData(KEYS.codeReview(artifactId), next)
  const rerun = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () => client.rerunCodeReview(artifactId),
    onSuccess: settle,
    onError: (error) => setProblem(`Could not re-run the check: ${error.message}`),
  })
  const decide = useMutation({
    mutationFn: (decision: 'approve' | 'revoke') =>
      client.decideCodeReview(artifactId, { decision, reason: reason.trim() }),
    onSuccess: (next, decision) => {
      settle(next)
      setReason('')
      toast.success(decision === 'approve' ? 'Approved for readers’ data' : 'Approval revoked')
    },
    onError: (error) => setProblem(`Could not save the decision: ${error.message}`),
  })
  const submit = (decision: 'approve' | 'revoke') => {
    setProblem(null)
    if (!reason.trim()) return setProblem('Write the reason first — it is stored on the version.')
    decide.mutate(decision)
  }
  const version = review.version ? `v${review.version}` : 'this version'
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:font-semibold">Security check for per-reader data</p>
      <p className="tw:m-0 tw:text-muted-foreground">
        Each reader's own rows reach this artifact's script, so their data appears only for a
        version whose author an Admin approved for per-reader data and whose code passed an
        automatic security check (or that an Admin approved).
      </p>
      <span className="tw:flex tw:items-center tw:gap-2">
        {headline.failed && <StatusMark tone="needs-you" compact />}
        {headline.text}
      </span>
      {review.readers_message && (
        <span className="tw:text-muted-foreground">{review.readers_message}</span>
      )}
      <span className="tw:text-muted-foreground">
        {review.author.approved
          ? `Author of ${version}: approved for per-reader data.`
          : `Held: the author of ${version} is not approved for per-reader data — an Admin adds them to the “${review.author.group}” group in Admin → Access.`}
      </span>
      {review.reviewed_at && (
        <span className="tw:text-muted-foreground">
          Checked by {review.reviewer_display || review.reviewer || 'the automatic check'} at{' '}
          <Timestamp value={review.reviewed_at} />
          {review.note && ` — ${review.note}`}
        </span>
      )}
      {review.findings.length > 0 && (
        <ul className="tw:m-0 tw:pl-5">
          {review.findings.map((finding, index) => (
            <li key={index}>{findingText(finding)}</li>
          ))}
        </ul>
      )}
      {mayRerun(review, pageAdmin) && (
        <div>
          <Button
            variant="secondary"
            size="small"
            disabled={rerun.isPending}
            onClick={() => {
              setProblem(null)
              rerun.mutate()
            }}
          >
            {rerun.isPending ? 'Requesting…' : 'Re-run check'}
          </Button>
        </div>
      )}
      {pageAdmin && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <FormGroup>
            <Label htmlFor={reasonId}>
              Admin decision for this version — reason (required, stored on the version)
            </Label>
            <Textarea
              id={reasonId}
              value={reason}
              maxLength={REASON_MAX}
              onValueChange={setReason}
            />
          </FormGroup>
          <div className="tw:flex tw:gap-2">
            <Button size="small" disabled={decide.isPending} onClick={() => submit('approve')}>
              Approve anyway
            </Button>
            <Button
              variant="danger"
              size="small"
              disabled={decide.isPending}
              onClick={() => submit('revoke')}
            >
              Revoke approval
            </Button>
          </div>
        </div>
      )}
      {problem && (
        <Note tone="danger" role="alert">
          {problem}
        </Note>
      )}
    </div>
  )
}
