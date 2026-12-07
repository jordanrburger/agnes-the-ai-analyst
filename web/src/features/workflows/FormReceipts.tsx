import { ActivityList, Note, relativeAgo, StateView } from '../../patterns'
import { runMark } from './runs'
import type { FormReceipt } from './types'

export function FormReceipts({
  receipts,
  failed,
}: {
  receipts: FormReceipt[] | undefined
  failed: boolean
}) {
  if (failed) {
    return (
      <Note tone="warn" heading="Your submissions could not be loaded">
        Reload the page to try again. Submitting still works.
      </Note>
    )
  }
  if (receipts === undefined)
    return <StateView state="loading" message="Loading your submissions…" />
  if (receipts.length === 0) {
    return <Note tone="neutral">You have not submitted this form yet.</Note>
  }
  return (
    <ActivityList
      search={{
        debt: 'Loads the newest 50 submissions; the receipts endpoint has no search over older ones.',
      }}
      label="Your submissions"
      items={receipts.map((receipt) => {
        const mark = receipt.state
          ? runMark({ state: receipt.state, cancel_requested_at: null })
          : undefined
        return {
          id: receipt.run_id,
          tone: mark?.tone ?? 'stopped',
          title: 'Submission',
          context: 'From the form',
          contextHint: receipt.run_id,
          when: receipt.submitted_at ? relativeAgo(receipt.submitted_at) : undefined,
          outcome: mark?.label,
          outcomeTone: mark?.tone,
        }
      })}
    />
  )
}
