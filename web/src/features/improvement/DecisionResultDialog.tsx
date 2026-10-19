import { Button } from '@keboola/design'
import { DialogShell } from '../../patterns/DialogShell'
import { failed, succeeded, type DecisionOutcome } from './decide'
import { failureReason, type Verdict } from './decisionResult'
import { proposalTitle } from './proposal-columns'

export interface DecisionReport {
  verdict: Verdict
  outcomes: DecisionOutcome[]
}

export interface DecisionResultDialogProps {
  report: DecisionReport | null
  onClose: () => void
}

export function DecisionResultDialog({ report, onClose }: DecisionResultDialogProps) {
  const done = report ? succeeded(report.outcomes).length : 0
  const past = report?.verdict === 'approve' ? 'Approved' : 'Rejected'
  return (
    <DialogShell
      open={report !== null}
      title={`${done} of ${report?.outcomes.length ?? 0} proposals ${past.toLowerCase()}`}
      body={
        done > 0
          ? `${past} ${done}. The ones below were not, and stay selected so you can open them.`
          : 'None of them was changed. They stay selected so you can open them.'
      }
      onDismiss={onClose}
      actions={
        <Button type="button" variant="secondary" onClick={onClose}>
          Close
        </Button>
      }
    >
      <ul className="tw:flex tw:flex-col tw:gap-2 tw:text-sm" aria-label="Proposals that failed">
        {report &&
          failed(report.outcomes).map(({ proposal, error }) => (
            <li key={proposal.id}>
              <strong>{proposalTitle(proposal)}</strong>
              <span>{`: ${failureReason(error ?? '')}`}</span>
            </li>
          ))}
      </ul>
    </DialogShell>
  )
}
